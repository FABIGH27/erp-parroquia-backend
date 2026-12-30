from datetime import timedelta, timezone
from typing import List
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import jwt, JWTError
from sqlalchemy.orm import Session
import models
import security
from database import get_db

PERU_TZ = timezone(timedelta(hours=-5))
ANIO_DEFAULT = 2026

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="login")

ROLES_ADMIN = {"administrador", "admin", "coordinador"}


def _a_hora_peru(dt) -> str:
    if not dt:
        return "-"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(PERU_TZ).strftime("%Y-%m-%d %H:%M:%S")


def obtener_usuario_actual(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)):
    excepcion_credenciales = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Sesión inválida o expirada. Vuelve a iniciar sesión.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, security.SECRET_KEY, algorithms=[security.ALGORITHM])
        dni: str = payload.get("sub")
        if dni is None:
            raise excepcion_credenciales
    except JWTError:
        raise excepcion_credenciales

    usuario = db.query(models.Usuario).filter(
        models.Usuario.dni == dni,
        models.Usuario.estado == True
    ).first()
    if usuario is None:
        raise excepcion_credenciales
    return usuario


def requerir_admin(usuario: models.Usuario = Depends(obtener_usuario_actual)):
    rol = (usuario.rol.nombre_rol if usuario.rol else "").strip().lower()
    if rol not in ROLES_ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Operación denegada: solo Administradores o Coordinadores."
        )
    return usuario


def requerir_roles(roles_permitidos: List[str]):
    permitidos = {r.strip().lower() for r in roles_permitidos} | ROLES_ADMIN

    def _validador(usuario: models.Usuario = Depends(obtener_usuario_actual)):
        rol = (usuario.rol.nombre_rol if usuario.rol else "").strip().lower()
        if rol not in permitidos:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Operación denegada: privilegios insuficientes."
            )
        return usuario

    return _validador


def requerir_rol_tesoreria(usuario: models.Usuario = Depends(requerir_roles(["tesorero", "tesorera"]))):
    return usuario


def obtener_anio_activo(db: Session) -> int:
    cfg = db.query(models.ConfiguracionSistema).filter(
        models.ConfiguracionSistema.clave == "anio_activo"
    ).first()
    if not cfg:
        cfg = models.ConfiguracionSistema(clave="anio_activo", valor=str(ANIO_DEFAULT))
        db.add(cfg)
        db.commit()
        return ANIO_DEFAULT
    try:
        return int(cfg.valor)
    except ValueError:
        return ANIO_DEFAULT