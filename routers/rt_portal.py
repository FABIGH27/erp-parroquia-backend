import hashlib
import math
import random
import re
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
import models
import security
from database import get_db
from routers.rt_catequizandos import MAX_SUBIDAS_FOTO_APP, _construir_ficha_completa
from routers.rt_deps import obtener_anio_activo
from utils_r2 import (
    MAX_ARCHIVO_BYTES,
    construir_key_archivo,
    descargar_objeto_r2,
    eliminar_objeto_r2,
    procesar_foto_perfil,
    subir_objeto_r2,
    verificar_cuota_r2,
)

router = APIRouter(tags=["Portal del Catequizando"])
_bearer_portal = HTTPBearer(auto_error=False)

_PORTAL_SCOPE = "portal_catequizando"
_PORTAL_ACT_SCOPE = "portal_activacion"
_ACT_TOKEN_SEG = 600  # 10 minutos para crear y confirmar el PIN tras validar al apoderado

# Rate limiting persistente en TiDB (tabla portal_rate_limits)
_MAX_INTENTOS_PIN_IP = 5
_MAX_INTENTOS_PIN_DNI = 10
_VENTANA_PIN_SEG = 900      # 15 minutos
_MAX_CONSULTAS_ESTADO = 25
_VENTANA_ESTADO_SEG = 60    # 1 minuto
_PROB_LIMPIEZA_RL = 0.02    # Limpieza oportunista liviana (~2% de las llamadas)


def _ahora_utc_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _ip_cliente(request: Request) -> str:
    fwd = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if fwd:
        return fwd
    return request.client.host if request.client else "desconocida"


def _hash_ip(ip: str) -> str:
    return hashlib.sha256((ip or "desconocida").encode("utf-8")).hexdigest()[:16]


def _clave_rl_ip_dni(ip: str, dni: str) -> str:
    return f"pin_ip:{dni}:{_hash_ip(ip)}"


def _clave_rl_dni(dni: str) -> str:
    return f"pin_dni:{dni}"


def _clave_rl_estado_ip(ip: str) -> str:
    return f"estado_ip:{_hash_ip(ip)}"


def _lanzar_429(bloqueado_hasta: datetime, ahora: datetime, msg_base: str):
    restante_seg = max(1, int(math.ceil((bloqueado_hasta - ahora).total_seconds())))
    if restante_seg >= 60:
        minutos = max(1, int(math.ceil(restante_seg / 60)))
        sufijo = f"Intenta nuevamente en aproximadamente {minutos} minuto(s)."
    else:
        sufijo = f"Intenta nuevamente en aproximadamente {restante_seg} segundo(s)."
    raise HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=f"{msg_base} {sufijo}",
        headers={"Retry-After": str(restante_seg)},
    )


def _limpiar_expirados_rl_oportunista(db: Session, ahora: datetime):
    if random.random() >= _PROB_LIMPIEZA_RL:
        return
    try:
        corte = ahora - timedelta(hours=24)
        (
            db.query(models.PortalRateLimit)
            .filter(
                models.PortalRateLimit.actualizado_en < corte,
                or_(
                    models.PortalRateLimit.bloqueado_hasta.is_(None),
                    models.PortalRateLimit.bloqueado_hasta < ahora,
                ),
            )
            .delete(synchronize_session=False)
        )
        db.commit()
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass


def _verificar_rate_limit_db(
    db: Session,
    clave: str,
    limite: int,
    ventana_seg: int,
    msg_base: str,
):
    ahora = _ahora_utc_naive()
    reg = (
        db.query(models.PortalRateLimit)
        .filter(models.PortalRateLimit.clave == clave)
        .first()
    )
    if not reg:
        return

    if reg.bloqueado_hasta is not None:
        if reg.bloqueado_hasta > ahora:
            _lanzar_429(reg.bloqueado_hasta, ahora, msg_base)
        return

    if (ahora - reg.ventana_inicio).total_seconds() >= ventana_seg:
        return

    if int(reg.intentos or 0) >= limite:
        exp_estimado = reg.ventana_inicio + timedelta(seconds=ventana_seg)
        _lanzar_429(max(exp_estimado, ahora + timedelta(seconds=1)), ahora, msg_base)


def _verificar_bloqueo_pin(db: Session, ip: str, dni: str):
    msg_base = "Demasiados intentos fallidos."
    _verificar_rate_limit_db(
        db, _clave_rl_ip_dni(ip, dni), _MAX_INTENTOS_PIN_IP, _VENTANA_PIN_SEG, msg_base
    )
    _verificar_rate_limit_db(
        db, _clave_rl_dni(dni), _MAX_INTENTOS_PIN_DNI, _VENTANA_PIN_SEG, msg_base
    )


def _incrementar_rl_db(
    db: Session,
    clave: str,
    limite: int,
    ventana_seg: int,
    *,
    commit: bool = True,
):
    ahora = _ahora_utc_naive()
    for intento_tx in range(2):
        reg = (
            db.query(models.PortalRateLimit)
            .filter(models.PortalRateLimit.clave == clave)
            .with_for_update()
            .first()
        )
        if not reg:
            nuevo = models.PortalRateLimit(
                clave=clave,
                intentos=1,
                ventana_inicio=ahora,
                bloqueado_hasta=(
                    ahora + timedelta(seconds=ventana_seg) if 1 >= limite else None
                ),
                actualizado_en=ahora,
            )
            db.add(nuevo)
            try:
                if commit:
                    db.commit()
                else:
                    db.flush()
                return
            except IntegrityError:
                db.rollback()
                if intento_tx == 0:
                    continue
                raise

        ventana_expirada = (ahora - reg.ventana_inicio).total_seconds() >= ventana_seg
        bloqueo_expirado = reg.bloqueado_hasta is not None and reg.bloqueado_hasta <= ahora

        if ventana_expirada or bloqueo_expirado:
            reg.intentos = 1
            reg.ventana_inicio = ahora
            reg.bloqueado_hasta = (
                ahora + timedelta(seconds=ventana_seg) if 1 >= limite else None
            )
        else:
            reg.intentos = int(reg.intentos or 0) + 1
            if reg.intentos >= limite:
                reg.bloqueado_hasta = ahora + timedelta(seconds=ventana_seg)
        reg.actualizado_en = ahora

        if commit:
            db.commit()
        else:
            db.flush()
        return


def _registrar_fallo_pin(db: Session, ip: str, dni: str, *, incluir_dni: bool = True):
    _incrementar_rl_db(
        db, _clave_rl_ip_dni(ip, dni), _MAX_INTENTOS_PIN_IP, _VENTANA_PIN_SEG, commit=True
    )
    if incluir_dni:
        _incrementar_rl_db(
            db, _clave_rl_dni(dni), _MAX_INTENTOS_PIN_DNI, _VENTANA_PIN_SEG, commit=True
        )
    _limpiar_expirados_rl_oportunista(db, _ahora_utc_naive())


def _limpiar_rl_pin_en_sesion(db: Session, ip: str, dni: str):
    claves = [_clave_rl_ip_dni(ip, dni), _clave_rl_dni(dni)]
    (
        db.query(models.PortalRateLimit)
        .filter(models.PortalRateLimit.clave.in_(claves))
        .delete(synchronize_session=False)
    )


def _verificar_y_registrar_estado_ip(db: Session, ip: str):
    clave = _clave_rl_estado_ip(ip)
    msg_base = "Demasiadas consultas seguidas."
    _verificar_rate_limit_db(db, clave, _MAX_CONSULTAS_ESTADO, _VENTANA_ESTADO_SEG, msg_base)
    _incrementar_rl_db(db, clave, _MAX_CONSULTAS_ESTADO + 1, _VENTANA_ESTADO_SEG, commit=True)
    _limpiar_expirados_rl_oportunista(db, _ahora_utc_naive())


def _solo_digitos(valor: str | None) -> str:
    return re.sub(r"\D+", "", valor or "")


def _ultimos4_apoderados(alumno: models.Catequizando) -> set[str]:
    candidatos: set[str] = set()
    for cel in (alumno.celular_apoderado_1, alumno.celular_apoderado_2):
        digitos = _solo_digitos(cel)
        if len(digitos) >= 4:
            candidatos.add(digitos[-4:])
    return candidatos


def _huella_pin(pin_hash: str) -> str:
    return hashlib.sha256(pin_hash.encode("utf-8")).hexdigest()[:12]


def _huella_apoderados(alumno: models.Catequizando) -> str:
    codigos = sorted(_ultimos4_apoderados(alumno))
    return hashlib.sha256("|".join(codigos).encode("utf-8")).hexdigest()[:12]


def _primer_nombre(alumno: models.Catequizando) -> str:
    return (alumno.nombres or "").strip().split()[0] if alumno.nombres else "Catequizando"


def _buscar_catequizando_portal(db: Session, dni: str) -> models.Catequizando | None:
    anio_obj = obtener_anio_activo(db)
    alumno = db.query(models.Catequizando).filter(
        models.Catequizando.dni == dni,
        models.Catequizando.anio_ciclo == anio_obj,
    ).first()
    if not alumno:
        alumno = (
            db.query(models.Catequizando)
            .filter(models.Catequizando.dni == dni)
            .order_by(models.Catequizando.anio_ciclo.desc())
            .first()
        )
    return alumno


def _crear_token_portal(alumno: models.Catequizando) -> str:
    # sub usa prefijo PORTAL: para evitar colisiones con DNI de usuarios staff
    return security.crear_token_acceso({
        "sub": f"PORTAL:{alumno.id_cateq}",
        "scope": _PORTAL_SCOPE,
        "id_cateq": alumno.id_cateq,
        "dni": alumno.dni,
        "anio_ciclo": alumno.anio_ciclo,
        "pin_v": _huella_pin(alumno.pin_hash or ""),
    })


def _crear_token_activacion(alumno: models.Catequizando) -> str:
    expira = datetime.now(timezone.utc) + timedelta(seconds=_ACT_TOKEN_SEG)
    payload = {
        "sub": f"PORTAL_ACT:{alumno.id_cateq}",
        "scope": _PORTAL_ACT_SCOPE,
        "id_cateq": alumno.id_cateq,
        "dni": alumno.dni,
        "anio_ciclo": alumno.anio_ciclo,
        "ap_v": _huella_apoderados(alumno),
        "exp": int(expira.timestamp()),
    }
    return jwt.encode(payload, security.SECRET_KEY, algorithm=security.ALGORITHM)


def _validar_token_activacion(token: str, alumno: models.Catequizando):
    error_exp = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=(
            "Tu verificación de identidad expiró o ya no es válida. "
            "Vuelve a ingresar los últimos 4 dígitos del celular de tu apoderado."
        ),
    )
    try:
        payload = jwt.decode(
            token,
            security.SECRET_KEY,
            algorithms=[security.ALGORITHM],
        )
    except JWTError:
        raise error_exp

    if payload.get("scope") != _PORTAL_ACT_SCOPE:
        raise error_exp
    if str(payload.get("id_cateq")) != str(alumno.id_cateq):
        raise error_exp
    if str(payload.get("dni")) != str(alumno.dni):
        raise error_exp
    if payload.get("ap_v") != _huella_apoderados(alumno):
        raise error_exp


def _construir_ficha_portal(alumno: models.Catequizando, db: Session) -> dict:
    ficha = _construir_ficha_completa(alumno, db, incluir_pagos=True, incluir_documentos=True)
    for campo_privado in ("Celular Joven", "Apoderado 1", "Apoderado 2"):
        ficha["datos"].pop(campo_privado, None)
    usados = int(alumno.foto_cambios_app or 0)
    ficha["datos"]["tiene_foto"] = bool(alumno.foto_key)
    ficha["datos"]["foto_bloqueada"] = bool(alumno.foto_bloqueada)
    ficha["datos"]["foto_tamano"] = int(alumno.foto_tamano or 0) if alumno.foto_key else None
    ficha["datos"]["foto_cambios_app"] = usados
    ficha["datos"]["foto_cambios_max"] = MAX_SUBIDAS_FOTO_APP
    ficha["datos"]["foto_cambios_restantes"] = max(0, MAX_SUBIDAS_FOTO_APP - usados)
    for a in ficha.get("asistencias", []):
        a.pop("registrado_por", None)
    for p in ficha.get("pagos", {}).get("historial", []):
        for k in ("Registrado por", "tiene_archivo", "archivo_nombre", "archivo_mime", "archivo_tamano"):
            p.pop(k, None)
    for d in ficha.get("documentos", []):
        for k in ("id_exp", "Registrado por", "tiene_archivo", "archivo_nombre", "archivo_mime", "archivo_tamano"):
            d.pop(k, None)
    ficha["anio_ciclo"] = alumno.anio_ciclo
    return ficha


def obtener_catequizando_portal(
    credenciales: HTTPAuthorizationCredentials | None = Depends(_bearer_portal),
    db: Session = Depends(get_db),
) -> models.Catequizando:
    error_auth = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Tu sesión del portal expiró. Ingresa nuevamente con tu PIN.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credenciales is None or not credenciales.credentials:
        raise error_auth
    try:
        payload = jwt.decode(
            credenciales.credentials,
            security.SECRET_KEY,
            algorithms=[security.ALGORITHM],
        )
    except JWTError:
        raise error_auth

    if payload.get("scope") != _PORTAL_SCOPE:
        raise error_auth
    id_cateq = payload.get("id_cateq")
    dni_tok = payload.get("dni")
    pin_v = payload.get("pin_v")
    if not id_cateq or not dni_tok or not pin_v:
        raise error_auth

    alumno = db.query(models.Catequizando).filter(
        models.Catequizando.id_cateq == int(id_cateq),
        models.Catequizando.dni == str(dni_tok),
    ).first()
    if not alumno or not alumno.pin_hash:
        raise error_auth
    if pin_v != _huella_pin(alumno.pin_hash):
        raise error_auth
    return alumno


class PortalValidarApoderadoRequest(BaseModel):
    dni: str = Field(..., max_length=12)
    ultimos4_apoderado: str = Field(..., max_length=8)


class PortalActivarRequest(BaseModel):
    dni: str = Field(..., max_length=12)
    ultimos4_apoderado: str | None = Field(default=None, max_length=8)
    activacion_token: str | None = Field(default=None, max_length=1024)
    pin: str = Field(..., max_length=8)


class PortalLoginRequest(BaseModel):
    dni: str = Field(..., max_length=12)
    pin: str = Field(..., max_length=8)


class PortalCambiarPinRequest(BaseModel):
    pin_actual: str = Field(..., max_length=8)
    pin_nuevo: str = Field(..., max_length=8)


def _validar_dni_8(dni: str) -> str:
    limpio = (dni or "").strip()
    if len(limpio) != 8 or not limpio.isdigit():
        raise HTTPException(status_code=400, detail="Ingresa un DNI válido de 8 dígitos.")
    return limpio


def _validar_pin_4(pin: str, etiqueta: str = "PIN") -> str:
    limpio = (pin or "").strip()
    if len(limpio) != 4 or not limpio.isdigit():
        raise HTTPException(status_code=400, detail=f"El {etiqueta} debe tener exactamente 4 dígitos numéricos.")
    return limpio


def _validar_ultimos4_apoderado(ultimos4: str | None) -> str:
    limpio = (ultimos4 or "").strip()
    if len(limpio) != 4 or not limpio.isdigit():
        raise HTTPException(
            status_code=400,
            detail="Ingresa los últimos 4 dígitos del celular de tu apoderado.",
        )
    return limpio


@router.get("/api/v1/portal/estado/{dni}")
def consultar_estado_portal(
    dni: str,
    request: Request,
    db: Session = Depends(get_db),
):
    ip = _ip_cliente(request)
    _verificar_y_registrar_estado_ip(db, ip)

    dni_limpio = _validar_dni_8(dni)
    alumno = _buscar_catequizando_portal(db, dni_limpio)
    if not alumno:
        raise HTTPException(
            status_code=404,
            detail="No encontramos un catequizando registrado con ese DNI.",
        )

    return {
        "existe": True,
        "primer_nombre": _primer_nombre(alumno),
        "anio_ciclo": alumno.anio_ciclo,
        "tiene_pin": bool(alumno.pin_hash),
        "tiene_apoderado": bool(_ultimos4_apoderados(alumno)),
    }


@router.post("/api/v1/portal/validar-apoderado")
def validar_apoderado_portal(
    datos: PortalValidarApoderadoRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    dni_limpio = _validar_dni_8(datos.dni)
    ultimos4 = _validar_ultimos4_apoderado(datos.ultimos4_apoderado)
    ip = _ip_cliente(request)

    _verificar_bloqueo_pin(db, ip, dni_limpio)

    alumno = _buscar_catequizando_portal(db, dni_limpio)
    if not alumno:
        _registrar_fallo_pin(db, ip, dni_limpio, incluir_dni=False)
        raise HTTPException(status_code=404, detail="No encontramos un catequizando con ese DNI.")

    if alumno.pin_hash:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Este DNI ya tiene un PIN activado. Ingresa con tu PIN o pide un reseteo en Secretaría.",
        )

    codigos_validos = _ultimos4_apoderados(alumno)
    if not codigos_validos:
        raise HTTPException(
            status_code=400,
            detail=(
                "Aún no tienes registrado el celular de tu apoderado. "
                "Acércate a Secretaría para registrarlo y poder activar tu PIN."
            ),
        )

    if ultimos4 not in codigos_validos:
        _registrar_fallo_pin(db, ip, dni_limpio, incluir_dni=True)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Los últimos 4 dígitos no coinciden con el celular de tu apoderado registrado.",
        )

    _limpiar_rl_pin_en_sesion(db, ip, dni_limpio)
    db.commit()
    return {
        "valido": True,
        "mensaje": "Identidad verificada. Ahora crea tu PIN de 4 dígitos.",
        "activacion_token": _crear_token_activacion(alumno),
        "expira_en_seg": _ACT_TOKEN_SEG,
        "primer_nombre": _primer_nombre(alumno),
    }


@router.post("/api/v1/portal/activar")
def activar_pin_portal(
    datos: PortalActivarRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    dni_limpio = _validar_dni_8(datos.dni)
    pin_limpio = _validar_pin_4(datos.pin, "PIN")
    token_act = (datos.activacion_token or "").strip()
    ip = _ip_cliente(request)

    _verificar_bloqueo_pin(db, ip, dni_limpio)

    alumno = _buscar_catequizando_portal(db, dni_limpio)
    if not alumno:
        _registrar_fallo_pin(db, ip, dni_limpio, incluir_dni=False)
        raise HTTPException(status_code=404, detail="No encontramos un catequizando con ese DNI.")

    if alumno.pin_hash:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Este DNI ya tiene un PIN activado. Ingresa con tu PIN o pide un reseteo en Secretaría.",
        )

    if token_act:
        try:
            _validar_token_activacion(token_act, alumno)
        except HTTPException:
            _registrar_fallo_pin(db, ip, dni_limpio, incluir_dni=False)
            raise
    else:
        # Compatibilidad temporal con APKs anteriores que aún envían ultimos4_apoderado directo
        if not datos.ultimos4_apoderado:
            raise HTTPException(
                status_code=400,
                detail="Primero valida los últimos 4 dígitos del celular de tu apoderado.",
            )
        ultimos4 = _validar_ultimos4_apoderado(datos.ultimos4_apoderado)
        codigos_validos = _ultimos4_apoderados(alumno)
        if not codigos_validos:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Aún no tienes registrado el celular de tu apoderado. "
                    "Acércate a Secretaría para registrarlo y poder activar tu PIN."
                ),
            )
        if ultimos4 not in codigos_validos:
            _registrar_fallo_pin(db, ip, dni_limpio, incluir_dni=True)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Los últimos 4 dígitos no coinciden con el celular de tu apoderado registrado.",
            )

    alumno.pin_hash = security.obtener_hash_password(pin_limpio)
    _limpiar_rl_pin_en_sesion(db, ip, dni_limpio)
    db.commit()
    db.refresh(alumno)

    return {
        "mensaje": "PIN creado y activado correctamente.",
        "access_token": _crear_token_portal(alumno),
        "token_type": "bearer",
        "ficha": _construir_ficha_portal(alumno, db),
    }


@router.post("/api/v1/portal/login")
def login_portal_pin(
    datos: PortalLoginRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    dni_limpio = _validar_dni_8(datos.dni)
    pin_limpio = _validar_pin_4(datos.pin, "PIN")
    ip = _ip_cliente(request)

    _verificar_bloqueo_pin(db, ip, dni_limpio)

    alumno = _buscar_catequizando_portal(db, dni_limpio)
    if not alumno or not alumno.pin_hash:
        _registrar_fallo_pin(db, ip, dni_limpio, incluir_dni=False)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="DNI o PIN incorrectos.",
        )

    if not security.verificar_password(pin_limpio, alumno.pin_hash):
        _registrar_fallo_pin(db, ip, dni_limpio, incluir_dni=True)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="PIN incorrecto. Verifica e intenta nuevamente.",
        )

    _limpiar_rl_pin_en_sesion(db, ip, dni_limpio)
    db.commit()
    return {
        "access_token": _crear_token_portal(alumno),
        "token_type": "bearer",
        "ficha": _construir_ficha_portal(alumno, db),
    }


@router.get("/api/v1/portal/mi-ficha")
def obtener_mi_ficha_portal(
    alumno: models.Catequizando = Depends(obtener_catequizando_portal),
    db: Session = Depends(get_db),
):
    return _construir_ficha_portal(alumno, db)


@router.put("/api/v1/portal/cambiar-pin")
def cambiar_pin_portal(
    datos: PortalCambiarPinRequest,
    request: Request,
    alumno: models.Catequizando = Depends(obtener_catequizando_portal),
    db: Session = Depends(get_db),
):
    pin_actual = _validar_pin_4(datos.pin_actual, "PIN actual")
    pin_nuevo = _validar_pin_4(datos.pin_nuevo, "nuevo PIN")
    ip = _ip_cliente(request)

    _verificar_bloqueo_pin(db, ip, alumno.dni)

    if not security.verificar_password(pin_actual, alumno.pin_hash or ""):
        _registrar_fallo_pin(db, ip, alumno.dni, incluir_dni=True)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Tu PIN actual es incorrecto.")

    if pin_actual == pin_nuevo:
        raise HTTPException(status_code=400, detail="El nuevo PIN debe ser distinto al PIN actual.")

    alumno.pin_hash = security.obtener_hash_password(pin_nuevo)
    _limpiar_rl_pin_en_sesion(db, ip, alumno.dni)
    db.commit()
    db.refresh(alumno)

    return {
        "mensaje": "PIN actualizado correctamente.",
        "access_token": _crear_token_portal(alumno),
        "token_type": "bearer",
    }


@router.post("/api/v1/portal/mi-foto")
def subir_mi_foto_portal(
    archivo: UploadFile = File(...),
    alumno: models.Catequizando = Depends(obtener_catequizando_portal),
    db: Session = Depends(get_db),
):
    if alumno.foto_bloqueada:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="La actualización de tu foto fue restringida por Secretaría. Acércate a la oficina.",
        )

    usados_actual = int(alumno.foto_cambios_app or 0)
    if usados_actual >= MAX_SUBIDAS_FOTO_APP:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Ya usaste tus 2 subidas permitidas desde la app (tu foto inicial y 1 cambio). "
                "Para cambiarla por tercera vez, acércate a la oficina de Secretaría para que te autoricen."
            ),
        )

    anio_actual = obtener_anio_activo(db)
    if alumno.anio_ciclo != anio_actual:
        raise HTTPException(
            status_code=400,
            detail="Tu ficha corresponde a una promoción histórica (solo lectura).",
        )

    contenido_raw = archivo.file.read(MAX_ARCHIVO_BYTES + 1)
    contenido, mime_real, ext_real, nombre_limpio = procesar_foto_perfil(
        contenido_raw,
        archivo.filename or "perfil.jpg",
    )
    verificar_cuota_r2(db, len(contenido), bytes_reemplazados=alumno.foto_tamano or 0)

    nueva_key = construir_key_archivo("perfiles", alumno.anio_ciclo, alumno.dni, alumno.id_cateq, ext_real)
    key_anterior = alumno.foto_key

    subir_objeto_r2(nueva_key, contenido, mime_real)
    try:
        filas = (
            db.query(models.Catequizando)
            .filter(
                models.Catequizando.id_cateq == alumno.id_cateq,
                models.Catequizando.foto_bloqueada == False,
                models.Catequizando.foto_cambios_app < MAX_SUBIDAS_FOTO_APP,
            )
            .update(
                {
                    models.Catequizando.foto_key: nueva_key,
                    models.Catequizando.foto_nombre: nombre_limpio,
                    models.Catequizando.foto_mime: mime_real,
                    models.Catequizando.foto_tamano: len(contenido),
                    models.Catequizando.foto_cambios_app: models.Catequizando.foto_cambios_app + 1,
                },
                synchronize_session=False,
            )
        )
        if filas == 0:
            db.rollback()
            eliminar_objeto_r2(nueva_key)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "No se pudo actualizar tu foto porque ya alcanzaste el límite permitido "
                    "o fue restringida por Secretaría. Acércate a la oficina."
                ),
            )
        db.commit()
        db.refresh(alumno)
    except HTTPException:
        raise
    except Exception:
        db.rollback()
        eliminar_objeto_r2(nueva_key)
        raise

    if key_anterior and key_anterior != nueva_key:
        eliminar_objeto_r2(key_anterior)

    usados_nuevo = int(alumno.foto_cambios_app or 0)
    restantes = max(0, MAX_SUBIDAS_FOTO_APP - usados_nuevo)
    if restantes > 0:
        msg = (
            f"Foto guardada correctamente. Ya puedes descargar tu carnet. "
            f"Te queda {restantes} cambio disponible desde la app."
        )
    else:
        msg = (
            "Foto actualizada correctamente. Ya usaste tu único cambio permitido; "
            "si necesitas cambiarla otra vez, acércate a la oficina de Secretaría."
        )

    return {
        "mensaje": msg,
        "tiene_foto": True,
        "foto_tamano": alumno.foto_tamano,
        "foto_cambios_app": usados_nuevo,
        "foto_cambios_max": MAX_SUBIDAS_FOTO_APP,
        "foto_cambios_restantes": restantes,
    }


@router.get("/api/v1/portal/mi-foto")
def ver_mi_foto_portal(
    alumno: models.Catequizando = Depends(obtener_catequizando_portal),
):
    if not alumno.foto_key:
        raise HTTPException(status_code=404, detail="Aún no tienes una foto de perfil.")
    contenido, mime_r2 = descargar_objeto_r2(alumno.foto_key)
    return Response(
        content=contenido,
        media_type=alumno.foto_mime or mime_r2 or "image/jpeg",
        headers={"Cache-Control": "private, no-store"},
    )


@router.delete("/api/v1/portal/mi-foto")
def eliminar_mi_foto_portal(
    _: models.Catequizando = Depends(obtener_catequizando_portal),
):
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=(
            "No es posible eliminar tu foto desde la app. "
            "Si necesitas cambiarla o retirarla, acércate a la oficina de Secretaría."
        ),
    )