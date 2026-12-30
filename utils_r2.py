import logging
import os
import re
import secrets
import unicodedata
import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException, status

logger = logging.getLogger(__name__)

MAX_ARCHIVO_BYTES = 5 * 1024 * 1024  # 5 MB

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
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Cloudflare R2 aún no está configurado en el servidor. "
                f"Faltan variables de entorno: {', '.join(faltantes)}."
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
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )
        _config_fingerprint = fingerprint

    return _cliente_r2, cfg["bucket"]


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


def construir_key_expediente(anio_ciclo: int, dni: str, id_exp: int, ext: str) -> str:
    dni_limpio = re.sub(r"[^0-9A-Za-z]", "", dni or "sin_dni")
    return f"expedientes/{int(anio_ciclo)}/{dni_limpio}/exp_{int(id_exp)}_{secrets.token_hex(6)}.{ext}"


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
            detail=f"No se pudo subir el archivo a R2 ({codigo}). Revisa variables R2_* en Render.",
        ) from e
    except BotoCoreError as e:
        logger.exception("Error de conexión con R2 (%s)", key)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="No se pudo conectar con Cloudflare R2. Verifica R2_ACCOUNT_ID en Render.",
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
    nombre_seguro = re.sub(r'[^A-Za-z0-9._-]', "_", nombre_archivo or "documento")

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
    except (ClientError, BotoCoreError) as e:
        logger.exception("Error generando URL firmada R2 (%s)", key)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="No se pudo generar el enlace temporal de lectura.",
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