import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException
import models
from database import engine
from routers import (
    rt_asistencias,
    rt_auth,
    rt_catequizandos,
    rt_dashboard,
    rt_portal,
    rt_secretaria,
    rt_tesoreria,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("erp_parroquia")

# Sincroniza y crea las tablas en MySQL/TiDB si no existen
models.Base.metadata.create_all(bind=engine)

with engine.connect() as conn:
    nuevas_cols = [
        "ALTER TABLE asistencias ADD COLUMN metodo_registro VARCHAR(20) DEFAULT 'QR'",
        "ALTER TABLE pagos ADD COLUMN codigo_boleta VARCHAR(50) NULL",
        "ALTER TABLE catequizandos ADD COLUMN colegio VARCHAR(60) NULL",
        "ALTER TABLE catequizandos ADD COLUMN estado_bautismo VARCHAR(30) DEFAULT 'Bautizado'",
        "ALTER TABLE catequizandos ADD COLUMN celular_joven VARCHAR(20) NULL",
        "ALTER TABLE catequizandos ADD COLUMN celular_apoderado_1 VARCHAR(20) NULL",
        "ALTER TABLE catequizandos ADD COLUMN parentesco_apoderado_1 VARCHAR(40) NULL",
        "ALTER TABLE catequizandos ADD COLUMN celular_apoderado_2 VARCHAR(20) NULL",
        "ALTER TABLE catequizandos ADD COLUMN parentesco_apoderado_2 VARCHAR(40) NULL",
        "ALTER TABLE codigos_servicio ADD COLUMN colegio_permitido VARCHAR(60) DEFAULT 'Todos'",
        "ALTER TABLE catequizandos ADD COLUMN grupo VARCHAR(20) NULL",
        "ALTER TABLE catequizandos ADD COLUMN salon VARCHAR(20) NULL",
        "ALTER TABLE catequizandos ADD COLUMN anio_ciclo INT NOT NULL DEFAULT 2026",
        "ALTER TABLE catequizandos ADD COLUMN pin_hash VARCHAR(255) NULL",
        "ALTER TABLE catequizandos ADD COLUMN foto_key VARCHAR(255) NULL",
        "ALTER TABLE catequizandos ADD COLUMN foto_nombre VARCHAR(150) NULL",
        "ALTER TABLE catequizandos ADD COLUMN foto_mime VARCHAR(80) NULL",
        "ALTER TABLE catequizandos ADD COLUMN foto_tamano INT NULL",
        "ALTER TABLE catequizandos ADD COLUMN foto_bloqueada TINYINT(1) NOT NULL DEFAULT 0",
        "ALTER TABLE catequizandos ADD COLUMN foto_cambios_app INT NOT NULL DEFAULT 0",
        "ALTER TABLE asistencias ADD COLUMN anio_ciclo INT NOT NULL DEFAULT 2026",
        "ALTER TABLE conceptos_pago ADD COLUMN anio_ciclo INT NOT NULL DEFAULT 2026",
        "ALTER TABLE pagos ADD COLUMN anio_ciclo INT NOT NULL DEFAULT 2026",
        "ALTER TABLE expedientes ADD COLUMN anio_ciclo INT NOT NULL DEFAULT 2026",
        "ALTER TABLE expedientes ADD COLUMN observacion VARCHAR(255) NULL",
        "ALTER TABLE codigos_servicio ADD COLUMN anio_ciclo INT NOT NULL DEFAULT 2026",
        "ALTER TABLE historial_escaneos ADD COLUMN anio_ciclo INT NOT NULL DEFAULT 2026",
    ]
    for sql in nuevas_cols:
        try:
            conn.execute(text(sql))
            conn.commit()
            if "ADD COLUMN foto_cambios_app " in sql:
                # Si ya había fotos subidas antes de esta migración, cuenta como su subida inicial (1 de 2)
                conn.execute(
                    text(
                        "UPDATE catequizandos SET foto_cambios_app = 1 "
                        "WHERE foto_key IS NOT NULL AND foto_cambios_app = 0"
                    )
                )
                conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass

    # Limpieza inicial de registros antiguos expirados de rate limiting (más de 24 h)
    try:
        ahora_utc = datetime.now(timezone.utc).replace(tzinfo=None)
        corte_rl = ahora_utc - timedelta(hours=24)
        conn.execute(
            text(
                "DELETE FROM portal_rate_limits "
                "WHERE actualizado_en < :corte "
                "AND (bloqueado_hasta IS NULL OR bloqueado_hasta < :ahora)"
            ),
            {"corte": corte_rl, "ahora": ahora_utc},
        )
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass

app = FastAPI(
    title="API ERP Parroquia - Confirmación",
    description="Backend centralizado para gestión logística y financiera",
    version="1.0.0",
)

# Permitir peticiones desde la app Flutter Web (Safari iPhone / navegadores)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Luego puedes restringirlo al dominio exacto donde subas build/web
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# --- Traducción y control global de errores ---
_MENSAJES_HTTP_DEFAULT = {
    400: "Los datos enviados no son válidos. Revisa la información e intenta nuevamente.",
    401: "Tu sesión no es válida o ya expiró. Vuelve a iniciar sesión.",
    403: "Tu rol no tiene permiso para realizar esta acción.",
    404: "No se encontró el registro o recurso solicitado.",
    405: "Operación no permitida para esta dirección.",
    408: "El servidor tardó demasiado en responder. Intenta nuevamente.",
    409: "Conflicto de datos: el registro ya existe o ya fue procesado.",
    413: "El archivo enviado supera el límite permitido (máximo 5 MB).",
    422: "Revisa los campos obligatorios y el formato de los datos enviados.",
    429: "Demasiados intentos seguidos. Espera unos minutos e intenta nuevamente.",
    500: "Ocurrió un error interno en el servidor. Intenta nuevamente en unos segundos.",
    502: "El servidor no respondió correctamente. Espera unos segundos e intenta nuevamente.",
    503: "El servicio no está disponible temporalmente. Espera unos segundos e intenta nuevamente.",
    504: "El servidor tardó demasiado en responder. Espera unos segundos e intenta nuevamente.",
}

_TRADUCCIONES_DETALLE_EN = {
    "not found": "No se encontró el registro o la ruta solicitada.",
    "method not allowed": "Método no permitido para esta operación.",
    "not authenticated": "Debes iniciar sesión para continuar.",
    "could not validate credentials": "Tu sesión no es válida o ya expiró. Vuelve a iniciar sesión.",
    "unauthorized": "Tu sesión no es válida o ya expiró. Vuelve a iniciar sesión.",
    "forbidden": "Tu rol no tiene permiso para realizar esta acción.",
    "bad request": "La solicitud tiene datos inválidos. Revisa e intenta nuevamente.",
    "internal server error": "Ocurrió un error interno en el servidor. Intenta nuevamente en unos segundos.",
    "service unavailable": "El servicio no está disponible temporalmente. Intenta nuevamente en unos segundos.",
}

_NOMBRES_CAMPOS_VISIBLES = {
    "dni": "DNI",
    "dni_catequizando": "DNI del catequizando",
    "nombres": "Nombres",
    "apellidos": "Apellidos",
    "nombre": "Nombre",
    "password": "Contraseña",
    "pin": "PIN de 4 dígitos",
    "pin_actual": "PIN actual",
    "pin_nuevo": "Nuevo PIN",
    "ultimos4_apoderado": "Últimos 4 dígitos del celular del apoderado",
    "activacion_token": "Token de activación",
    "codigo": "Código",
    "codigo_servicio": "Código de servicio",
    "codigo_boleta": "Código de boleta física",
    "id_concepto": "Concepto de pago",
    "nombre_conc": "Nombre del concepto",
    "monto_base": "Monto base",
    "metodo_pago": "Método de pago",
    "id_doc": "Documento requisito",
    "nombre_doc": "Nombre del documento",
    "es_obligatorio": "Obligatoriedad",
    "estado": "Estado",
    "observacion": "Motivo de observación",
    "tipo_asistencia": "Tipo de asistencia",
    "detalle_evento": "Tema, misa o actividad",
    "colegio_permitido": "Colegio permitido",
    "duracion_horas": "Duración (horas)",
    "hora_limite_tardanza": "Hora límite de tardanza",
    "rol": "Rol",
    "activo": "Estado activo",
    "duracion": "Duración",
    "modulos_permitidos": "Módulos permitidos",
    "archivo": "Archivo adjunto",
    "anio": "Año de promoción",
    "qr_token": "Código QR",
    "fecha_hora_cliente": "Fecha y hora del dispositivo",
}

_RESTRICCIONES_UNIQUE_ES = {
    "uq_pago_concepto_promocion": (
        "Este catequizando ya tiene registrado un pago para ese concepto en esta promoción."
    ),
    "uq_asistencia_evento": (
        "Este catequizando ya tiene registrada su asistencia para ese evento en esta promoción."
    ),
    "dni": "Ya existe un registro con ese DNI.",
    "qr_token": "Ya existe un catequizando con ese código QR.",
    "codigo": "Ese código ya existe. Intenta generarlo nuevamente.",
}


def _nuevo_codigo_error() -> str:
    return f"ERR-{uuid.uuid4().hex[:8].upper()}"


def _traducir_error_pydantic(err: dict) -> str:
    loc = [str(p) for p in err.get("loc", []) if str(p) not in {"body", "query", "path", "form"}]
    campo_raw = loc[-1] if loc else ""
    campo_lbl = _NOMBRES_CAMPOS_VISIBLES.get(campo_raw, campo_raw.replace("_", " ").capitalize())
    tipo = str(err.get("type", ""))
    ctx = err.get("ctx") or {}
    msg_en = str(err.get("msg", ""))

    if tipo == "missing":
        return f"Falta completar el campo obligatorio '{campo_lbl}'." if campo_lbl else "Faltan campos obligatorios."
    if tipo == "json_invalid":
        return "El formato de los datos enviados es inválido (JSON incorrecto)."
    if tipo in {"int_parsing", "int_type"}:
        return f"El campo '{campo_lbl}' debe ser un número entero válido."
    if tipo in {"float_parsing", "float_type", "decimal_parsing", "decimal_type"}:
        return f"El campo '{campo_lbl}' debe ser un número válido."
    if tipo in {"bool_parsing", "bool_type"}:
        return f"El campo '{campo_lbl}' debe ser verdadero o falso."
    if tipo == "string_type":
        return f"El campo '{campo_lbl}' debe ser texto válido."
    if tipo == "string_too_short":
        min_l = ctx.get("min_length", "")
        return f"El campo '{campo_lbl}' debe tener al menos {min_l} caracteres."
    if tipo == "string_too_long":
        max_l = ctx.get("max_length", "")
        return f"El campo '{campo_lbl}' no puede superar los {max_l} caracteres."
    if tipo in {"greater_than", "greater_than_equal"}:
        lim = ctx.get("gt", ctx.get("ge", ""))
        op = "mayor a" if tipo == "greater_than" else "mayor o igual a"
        return f"El campo '{campo_lbl}' debe ser {op} {lim}."
    if tipo in {"less_than", "less_than_equal"}:
        lim = ctx.get("lt", ctx.get("le", ""))
        op = "menor a" if tipo == "less_than" else "menor o igual a"
        return f"El campo '{campo_lbl}' debe ser {op} {lim}."
    if tipo == "list_type":
        return f"El campo '{campo_lbl}' debe enviarse como una lista válida."
    if tipo == "value_error":
        limpio = msg_en.replace("Value error, ", "").strip()
        if limpio and re.search(r"[áéíóúñÁÉÍÓÚÑ]", limpio):
            return limpio
        return f"El valor ingresado en '{campo_lbl}' no es válido."
    return f"Revisa el valor del campo '{campo_lbl}'." if campo_lbl else "Revisa los datos enviados."


@app.exception_handler(StarletteHTTPException)
async def manejar_http_exception(_request: Request, exc: StarletteHTTPException):
    raw_detail = exc.detail
    if isinstance(raw_detail, str):
        texto = raw_detail.strip()
        traducido = _TRADUCCIONES_DETALLE_EN.get(texto.lower())
        detail_final = traducido or texto or _MENSAJES_HTTP_DEFAULT.get(exc.status_code, "Error en la solicitud.")
    elif raw_detail is None:
        detail_final = _MENSAJES_HTTP_DEFAULT.get(exc.status_code, "Error en la solicitud.")
    else:
        detail_final = str(raw_detail)

    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": detail_final},
        headers=dict(exc.headers) if exc.headers else None,
    )


@app.exception_handler(RequestValidationError)
async def manejar_validacion(_request: Request, exc: RequestValidationError):
    mensajes = []
    for err in exc.errors():
        m = _traducir_error_pydantic(err)
        if m not in mensajes:
            mensajes.append(m)
    resumen = " ".join(mensajes[:3]) if mensajes else _MENSAJES_HTTP_DEFAULT[422]
    if len(mensajes) > 3:
        resumen += f" (y {len(mensajes) - 3} observación(es) más)."
    return JSONResponse(
        status_code=422,
        content={"detail": resumen, "errores": mensajes},
    )


@app.exception_handler(IntegrityError)
async def manejar_integrity_error(request: Request, exc: IntegrityError):
    codigo = _nuevo_codigo_error()
    logger.warning("[%s] IntegrityError en %s %s: %s", codigo, request.method, request.url.path, exc.orig)

    errno = None
    orig_msg = ""
    if getattr(exc, "orig", None) is not None:
        args = getattr(exc.orig, "args", ())
        if args and isinstance(args[0], int):
            errno = args[0]
        orig_msg = str(exc.orig)

    orig_lower = orig_msg.lower()
    if errno == 1062 or "duplicate entry" in orig_lower:
        mensaje = "Ese registro ya existe en el sistema (dato duplicado)."
        for clave, texto_es in _RESTRICCIONES_UNIQUE_ES.items():
            if clave in orig_lower:
                mensaje = texto_es
                break
        return JSONResponse(
            status_code=409,
            content={"detail": mensaje, "codigo_error": codigo},
        )
    if errno == 1451 or "foreign key constraint fails" in orig_lower:
        return JSONResponse(
            status_code=409,
            content={
                "detail": (
                    "No se puede eliminar o modificar este registro porque está vinculado "
                    "a otros datos (asistencias, pagos o expedientes)."
                ),
                "codigo_error": codigo,
            },
        )
    if errno == 1452:
        return JSONResponse(
            status_code=400,
            content={
                "detail": "Uno de los datos relacionados no existe en el sistema. Actualiza la pantalla e intenta de nuevo.",
                "codigo_error": codigo,
            },
        )
    if errno == 1048:
        return JSONResponse(
            status_code=400,
            content={
                "detail": "Falta un dato obligatorio para guardar este registro.",
                "codigo_error": codigo,
            },
        )
    if errno == 1406:
        return JSONResponse(
            status_code=400,
            content={
                "detail": "Uno de los textos ingresados es demasiado largo. Acórtalo e intenta nuevamente.",
                "codigo_error": codigo,
            },
        )

    return JSONResponse(
        status_code=409,
        content={
            "detail": f"Conflicto al guardar los datos en la base de datos. Revisa si el registro ya existe (código: {codigo}).",
            "codigo_error": codigo,
        },
    )


@app.exception_handler(OperationalError)
@app.exception_handler(DBAPIError)
async def manejar_error_bd(request: Request, _exc: Exception):
    codigo = _nuevo_codigo_error()
    logger.exception("[%s] Error de BD en %s %s", codigo, request.method, request.url.path)
    return JSONResponse(
        status_code=503,
        content={
            "detail": (
                "La base de datos no respondió en este momento (puede estar reconectando). "
                f"Espera unos segundos e intenta nuevamente (código: {codigo})."
            ),
            "codigo_error": codigo,
        },
    )


@app.exception_handler(Exception)
async def manejar_error_inesperado(request: Request, _exc: Exception):
    codigo = _nuevo_codigo_error()
    logger.exception("[%s] Error inesperado en %s %s", codigo, request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={
            "detail": (
                "Ocurrió un error interno inesperado en el servidor. Intenta nuevamente en unos segundos. "
                f"Si vuelve a ocurrir, comparte el código {codigo} con el administrador."
            ),
            "codigo_error": codigo,
        },
        headers={"Access-Control-Allow-Origin": "*"},
    )


app.include_router(rt_auth.router)
app.include_router(rt_catequizandos.router)
app.include_router(rt_portal.router)
app.include_router(rt_asistencias.router)
app.include_router(rt_tesoreria.router)
app.include_router(rt_secretaria.router)
app.include_router(rt_dashboard.router)