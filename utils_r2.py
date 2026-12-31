import io
import logging
import os
import re
import secrets
import unicodedata
import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException, status
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import func
from sqlalchemy.orm import Session
import models

logger = logging.getLogger(__name__)

# Protección contra decompression bombs en Render Free (512 MB RAM)
Image.MAX_IMAGE_PIXELS = 25_000_000

MAX_ARCHIVO_BYTES = 5 * 1024 * 1024  # 5 MB de entrada
BYTES_POR_GB_DECIMAL = 1_000_000_000  # Base decimal conservadora (8 GB = ~7.45 GiB)

MAX_LADO_PX = 2000
JPEG_QUALITY_DOC = 85
PERFIL_SIZE_PX = 512
JPEG_QUALITY_PERFIL = 82
UMBRAL_SIN_RECOMPRIMIR_BYTES = 250 * 1024  # Fotos ya livianas (ej. WhatsApp)
UMBRAL_PNG_A_JPEG_BYTES = 600 * 1024

EXT_POR_MIME = {
    "application/pdf": "pdf",
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}

EXTENSIONES_COMPATIBLES = {
    "application/pdf": {".pdf"},
    "image/jpeg": {".jpg", ".jpeg"},
    "image/png": {".png"},
    "image/webp": {".webp"},
}

_cliente_r2 = None
_config_fingerprint = None


def _leer_config_r2() -> dict:
    account_id = (os.getenv("R2_ACCOUNT_ID") or "").strip()
    access_key = (os.getenv("R2_ACCESS_KEY_ID") or "").strip()
    secret_key = (os.getenv("R2_SECRET_ACCESS_KEY") or "").strip()
    bucket = (os.getenv("R2_BUCKET_NAME") or "").strip()
    endpoint = (os.getenv("R2_ENDPOINT_URL") or "").strip()
    if not endpoint and account_id:
        endpoint = f"https://{account_id}.r2.cloudflarestorage.com"
    return {
        "account_id": account_id,
        "access_key": access_key,
        "secret_key": secret_key,
        "bucket": bucket,
        "endpoint": endpoint,
    }


def _leer_float_env(nombre: str, default: float) -> float:
    raw = (os.getenv(nombre) or str(default)).strip()
    try:
        val = float(raw)
        return val if val > 0 else default
    except ValueError:
        return default


def obtener_limites_gb() -> tuple[float, float]:
    limite_gb = _leer_float_env("R2_MAX_TOTAL_GB", 8.0)
    aviso_gb = _leer_float_env("R2_WARN_TOTAL_GB", min(7.0, limite_gb * 0.875))
    return limite_gb, min(aviso_gb, limite_gb)


def r2_esta_configurado() -> bool:
    cfg = _leer_config_r2()
    return all([cfg["endpoint"], cfg["access_key"], cfg["secret_key"], cfg["bucket"]])


def obtener_expiracion_seg() -> int:
    raw = (os.getenv("R2_PRESIGNED_EXPIRES") or "600").strip()
    try:
        valor = int(raw)
    except ValueError:
        valor = 600
    return max(60, min(valor, 3600))


def _obtener_cliente_y_bucket():
    global _cliente_r2, _config_fingerprint
    cfg = _leer_config_r2()
    faltantes = []
    if not cfg["endpoint"]:
        faltantes.append("R2_ACCOUNT_ID")
    if not cfg["access_key"]:
        faltantes.append("R2_ACCESS_KEY_ID")
    if not cfg["secret_key"]:
        faltantes.append("R2_SECRET_ACCESS_KEY")
    if not cfg["bucket"]:
        faltantes.append("R2_BUCKET_NAME")
    if faltantes:
        logger.error("Variables R2 faltantes en el entorno: %s", ", ".join(faltantes))
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "El almacenamiento privado (Cloudflare R2) no está configurado en el servidor. "
                "Avisa al administrador para revisar las variables de entorno."
            ),
        )

    fingerprint = (cfg["endpoint"], cfg["access_key"], cfg["secret_key"], cfg["bucket"])
    if _cliente_r2 is None or _config_fingerprint != fingerprint:
        _cliente_r2 = boto3.client(
            service_name="s3",
            endpoint_url=cfg["endpoint"],
            aws_access_key_id=cfg["access_key"],
            aws_secret_access_key=cfg["secret_key"],
            region_name="auto",
            config=Config(
                signature_version="s3v4",
                connect_timeout=10,
                read_timeout=30,
                retries={"max_attempts": 2},
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )
        _config_fingerprint = fingerprint

    return _cliente_r2, cfg["bucket"]


def obtener_uso_r2_bytes(db: Session) -> int:
    bytes_exp = (
        db.query(func.coalesce(func.sum(models.Expediente.archivo_tamano), 0))
        .filter(models.Expediente.archivo_key.isnot(None))
        .scalar()
        or 0
    )
    bytes_pag = (
        db.query(func.coalesce(func.sum(models.Pago.archivo_tamano), 0))
        .filter(models.Pago.archivo_key.isnot(None))
        .scalar()
        or 0
    )
    bytes_perf = (
        db.query(func.coalesce(func.sum(models.Catequizando.foto_tamano), 0))
        .filter(models.Catequizando.foto_key.isnot(None))
        .scalar()
        or 0
    )
    return int(bytes_exp) + int(bytes_pag) + int(bytes_perf)


def resumen_estado_r2(db: Session) -> dict:
    limite_gb, aviso_gb = obtener_limites_gb()
    usado_bytes = obtener_uso_r2_bytes(db)
    usado_gb = usado_bytes / BYTES_POR_GB_DECIMAL
    pct = min(100.0, (usado_gb / limite_gb) * 100.0) if limite_gb > 0 else 100.0
    return {
        "configurado": r2_esta_configurado(),
        "max_mb": MAX_ARCHIVO_BYTES // (1024 * 1024),
        "formatos": ["pdf", "jpg", "jpeg", "png", "webp"],
        "compresion_activa": True,
        "usado_bytes": usado_bytes,
        "usado_gb": round(usado_gb, 3),
        "limite_gb": round(limite_gb, 2),
        "aviso_gb": round(aviso_gb, 2),
        "porcentaje": round(pct, 1),
        "en_aviso": usado_gb >= aviso_gb,
        "bloqueado": usado_gb >= limite_gb,
    }


def verificar_cuota_r2(db: Session, bytes_nuevos: int, bytes_reemplazados: int = 0):
    limite_gb, _ = obtener_limites_gb()
    limite_bytes = int(limite_gb * BYTES_POR_GB_DECIMAL)
    usado_actual = obtener_uso_r2_bytes(db)
    proyectado = max(0, usado_actual - int(bytes_reemplazados or 0)) + int(bytes_nuevos)
    if proyectado > limite_bytes:
        usado_gb = usado_actual / BYTES_POR_GB_DECIMAL
        raise HTTPException(
            status_code=status.HTTP_507_INSUFFICIENT_STORAGE,
            detail=(
                f"Se alcanzó el límite de seguridad configurado ({limite_gb:.1f} GB; "
                f"uso actual: {usado_gb:.2f} GB). Archiva o depura documentos antiguos antes de subir más."
            ),
        )


def _detectar_mime_por_bytes(contenido: bytes) -> str | None:
    if contenido.startswith(b"%PDF-"):
        return "application/pdf"
    if contenido.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if contenido.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(contenido) >= 12 and contenido[:4] == b"RIFF" and contenido[8:12] == b"WEBP":
        return "image/webp"
    return None


def _sanitizar_nombre_archivo(nombre_original: str, ext_real: str) -> str:
    solo_nombre = os.path.basename((nombre_original or "").replace("\\", "/"))
    base = os.path.splitext(solo_nombre)[0]
    base_ascii = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode("ascii")
    base_limpia = re.sub(r"[^A-Za-z0-9._-]+", "_", base_ascii).strip("._-")
    if not base_limpia:
        base_limpia = "documento"
    base_limpia = base_limpia[:110]
    return f"{base_limpia}.{ext_real}"


def _a_rgb_fondo_blanco(im: Image.Image) -> Image.Image:
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        im_rgba = im.convert("RGBA")
        fondo = Image.new("RGB", im_rgba.size, (255, 255, 255))
        fondo.paste(im_rgba, mask=im_rgba.split()[-1])
        return fondo
    if im.mode != "RGB":
        return im.convert("RGB")
    return im


def _comprimir_imagen_documento(contenido: bytes, mime_real: str, ext_real: str) -> tuple[bytes, str, str]:
    try:
        with Image.open(io.BytesIO(contenido)) as img:
            orient = img.getexif().get(274, 1) if hasattr(img, "getexif") else 1
            w, h = img.size
            necesita_resize = max(w, h) > MAX_LADO_PX
            necesita_rotar = orient not in (1, None)

            # Evita doble compresión en fotos ya livianas (ej. WhatsApp)
            if mime_real in ("image/jpeg", "image/webp") and not necesita_resize and not necesita_rotar:
                if len(contenido) <= UMBRAL_SIN_RECOMPRIMIR_BYTES:
                    return contenido, mime_real, ext_real

            img_proc = ImageOps.exif_transpose(img)
            if necesita_resize:
                img_proc.thumbnail((MAX_LADO_PX, MAX_LADO_PX), Image.Resampling.LANCZOS)

            if mime_real == "image/png":
                buf_png = io.BytesIO()
                img_png = img_proc
                if img_png.mode not in ("RGB", "RGBA", "L", "LA", "P"):
                    img_png = img_png.convert("RGBA")
                img_png.save(buf_png, format="PNG", optimize=True)
                out_png = buf_png.getvalue()

                if len(out_png) > UMBRAL_PNG_A_JPEG_BYTES:
                    buf_jpg = io.BytesIO()
                    _a_rgb_fondo_blanco(img_proc).save(
                        buf_jpg,
                        format="JPEG",
                        quality=JPEG_QUALITY_DOC,
                        subsampling=0,
                        optimize=True,
                    )
                    out_jpg = buf_jpg.getvalue()
                    if len(out_jpg) < len(out_png) * 0.75:
                        return out_jpg, "image/jpeg", "jpg"

                if not necesita_rotar and len(out_png) >= len(contenido):
                    return contenido, mime_real, ext_real
                return out_png, "image/png", "png"

            buf_jpg = io.BytesIO()
            _a_rgb_fondo_blanco(img_proc).save(
                buf_jpg,
                format="JPEG",
                quality=JPEG_QUALITY_DOC,
                subsampling=0,
                optimize=True,
            )
            out_jpg = buf_jpg.getvalue()
            if not necesita_rotar and len(out_jpg) >= len(contenido):
                return contenido, mime_real, ext_real
            return out_jpg, "image/jpeg", "jpg"

    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as e:
        raise HTTPException(
            status_code=400,
            detail="La imagen está dañada o excede la resolución segura permitida.",
        ) from e


def validar_archivo_expediente(contenido: bytes, nombre_original: str) -> tuple[str, str, str]:
    if not contenido:
        raise HTTPException(status_code=400, detail="El archivo está vacío.")
    if len(contenido) > MAX_ARCHIVO_BYTES:
        raise HTTPException(
            status_code=413,
            detail="El archivo supera el límite máximo permitido de 5 MB.",
        )

    mime_real = _detectar_mime_por_bytes(contenido)
    if not mime_real:
        raise HTTPException(
            status_code=400,
            detail="Formato no permitido. Solo se aceptan PDF, JPG, PNG o WEBP válidos.",
        )

    ext_usuario = os.path.splitext((nombre_original or "").strip().lower())[1]
    if ext_usuario and ext_usuario not in EXTENSIONES_COMPATIBLES[mime_real]:
        raise HTTPException(
            status_code=400,
            detail="La extensión del archivo no coincide con su contenido real.",
        )

    ext_real = EXT_POR_MIME[mime_real]
    nombre_limpio = _sanitizar_nombre_archivo(nombre_original, ext_real)
    return mime_real, ext_real, nombre_limpio


def procesar_archivo_adjunto(contenido: bytes, nombre_original: str) -> tuple[bytes, str, str, str]:
    mime_real, ext_real, _ = validar_archivo_expediente(contenido, nombre_original)
    if mime_real == "application/pdf":
        nombre_final = _sanitizar_nombre_archivo(nombre_original, ext_real)
        return contenido, mime_real, ext_real, nombre_final

    contenido_final, mime_final, ext_final = _comprimir_imagen_documento(contenido, mime_real, ext_real)
    nombre_final = _sanitizar_nombre_archivo(nombre_original, ext_final)
    return contenido_final, mime_final, ext_final, nombre_final


def procesar_foto_perfil(contenido: bytes, nombre_original: str = "perfil.jpg") -> tuple[bytes, str, str, str]:
    if not contenido:
        raise HTTPException(status_code=400, detail="La imagen está vacía.")
    if len(contenido) > MAX_ARCHIVO_BYTES:
        raise HTTPException(
            status_code=413,
            detail="La foto supera el límite máximo permitido de 5 MB.",
        )

    mime_real = _detectar_mime_por_bytes(contenido)
    if mime_real not in ("image/jpeg", "image/png", "image/webp"):
        raise HTTPException(
            status_code=400,
            detail="Formato de foto no permitido. Usa una imagen JPG, PNG o WEBP.",
        )

    try:
        with Image.open(io.BytesIO(contenido)) as img:
            img_proc = ImageOps.exif_transpose(img)
            lado = min(img_proc.size[0], img_proc.size[1], PERFIL_SIZE_PX)
            lado = max(lado, 1)
            img_cuadrada = ImageOps.fit(
                _a_rgb_fondo_blanco(img_proc),
                (lado, lado),
                method=Image.Resampling.LANCZOS,
            )
            buf = io.BytesIO()
            img_cuadrada.save(buf, format="JPEG", quality=JPEG_QUALITY_PERFIL, optimize=True)
            out_bytes = buf.getvalue()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as e:
        raise HTTPException(
            status_code=400,
            detail="No se pudo procesar la foto. Intenta tomar o elegir otra imagen.",
        ) from e

    nombre_final = _sanitizar_nombre_archivo(nombre_original or "perfil.jpg", "jpg")
    return out_bytes, "image/jpeg", "jpg", nombre_final


def construir_key_archivo(prefijo: str, anio_ciclo: int, dni: str, id_registro: int, ext: str) -> str:
    pref_limpio = re.sub(r"[^a-z0-9_]", "", (prefijo or "archivos").lower())
    mapa_etiq = {"expedientes": "exp", "pagos": "pago", "perfiles": "perfil"}
    etiq = mapa_etiq.get(pref_limpio, "doc")
    dni_limpio = re.sub(r"[^0-9A-Za-z]", "", dni or "sin_dni")
    return f"{pref_limpio}/{int(anio_ciclo)}/{dni_limpio}/{etiq}_{int(id_registro)}_{secrets.token_hex(6)}.{ext}"


def construir_key_expediente(anio_ciclo: int, dni: str, id_exp: int, ext: str) -> str:
    return construir_key_archivo("expedientes", anio_ciclo, dni, id_exp, ext)


def subir_objeto_r2(key: str, contenido: bytes, content_type: str):
    cliente, bucket = _obtener_cliente_y_bucket()
    try:
        cliente.put_object(
            Bucket=bucket,
            Key=key,
            Body=contenido,
            ContentType=content_type,
        )
    except ClientError as e:
        codigo = e.response.get("Error", {}).get("Code", "ClientError")
        logger.exception("Error subiendo archivo a R2 (%s): %s", key, codigo)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="No se pudo guardar el archivo en el almacenamiento privado. Intenta nuevamente en unos segundos o avisa al administrador.",
        ) from e
    except BotoCoreError as e:
        logger.exception("Error de conexión con R2 (%s)", key)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="No se pudo conectar con el almacenamiento privado. Intenta nuevamente en unos segundos.",
        ) from e


def descargar_objeto_r2(key: str) -> tuple[bytes, str]:
    cliente, bucket = _obtener_cliente_y_bucket()
    try:
        resp = cliente.get_object(Bucket=bucket, Key=key)
        cuerpo = resp["Body"]
        try:
            contenido = cuerpo.read()
        finally:
            cuerpo.close()
        content_type = resp.get("ContentType") or "application/octet-stream"
        return contenido, content_type
    except ClientError as e:
        codigo = e.response.get("Error", {}).get("Code", "ClientError")
        if codigo in ("NoSuchKey", "404", "NotFound"):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="El archivo no existe en el almacenamiento privado (puede haber sido eliminado).",
            ) from e
        logger.exception("Error leyendo archivo desde R2 (%s): %s", key, codigo)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="No se pudo recuperar el archivo desde el almacenamiento privado. Intenta nuevamente en unos segundos.",
        ) from e
    except BotoCoreError as e:
        logger.exception("Error de conexión leyendo archivo desde R2 (%s)", key)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="No se pudo conectar con el almacenamiento privado para leer el archivo.",
        ) from e


def generar_url_firmada_lectura(
    key: str,
    nombre_archivo: str | None = None,
    content_type: str | None = None,
    descargar: bool = False,
    expira_seg: int | None = None,
) -> tuple[str, int]:
    cliente, bucket = _obtener_cliente_y_bucket()
    ttl = expira_seg or obtener_expiracion_seg()
    disposicion = "attachment" if descargar else "inline"
    nombre_seguro = re.sub(r"[^A-Za-z0-9._-]", "_", nombre_archivo or "documento")

    params = {
        "Bucket": bucket,
        "Key": key,
        "ResponseContentDisposition": f'{disposicion}; filename="{nombre_seguro}"',
    }
    if content_type:
        params["ResponseContentType"] = content_type

    try:
        url = cliente.generate_presigned_url(
            "get_object",
            Params=params,
            ExpiresIn=ttl,
        )
    except ClientError as e:
        codigo = e.response.get("Error", {}).get("Code", "ClientError")
        logger.exception("Error generando URL firmada R2 (%s): %s", key, codigo)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="No se pudo generar el enlace temporal para ver el archivo. Intenta nuevamente o avisa al administrador.",
        ) from e
    except BotoCoreError as e:
        logger.exception("Error de conexión generando URL firmada R2 (%s)", key)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="No se pudo conectar con el almacenamiento privado para generar el enlace.",
        ) from e

    return url, ttl


def eliminar_objeto_r2(key: str | None):
    if not key or not r2_esta_configurado():
        return
    try:
        cliente, bucket = _obtener_cliente_y_bucket()
        cliente.delete_object(Bucket=bucket, Key=key)
    except Exception:
        logger.warning("No se pudo eliminar el objeto R2 (%s)", key, exc_info=True)