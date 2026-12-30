from datetime import datetime, timedelta, timezone
from typing import Dict, List, Set
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
import models
import security
from database import get_db

PERU_TZ = timezone(timedelta(hours=-5))
ANIO_DEFAULT = 2026
DNI_CUENTA_SISTEMA = "00000001"

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="login")

# Roles canónicos: nombre_clave -> (Nombre visible, nivel_acceso; menor = mayor jerarquía)
ROLES_OFICIALES: Dict[str, tuple[str, int]] = {
    "administrador": ("Administrador", 1),
    "coordinador": ("Coordinador", 2),
    "secretario": ("Secretario", 3),
    "tesorero": ("Tesorero", 3),
    "catequista": ("Catequista", 4),
    "vocal": ("Vocal", 5),
}

ALIAS_ROLES: Dict[str, str] = {
    "admin": "administrador",
    "administrador": "administrador",
    "coordinador": "coordinador",
    "coordinadora": "coordinador",
    "secretario": "secretario",
    "secretaria": "secretario",
    "tesorero": "tesorero",
    "tesorera": "tesorero",
    "catequista": "catequista",
    "vocal": "vocal",
}

ROLES_SUPER_ADMIN: Set[str] = {"administrador"}
ROLES_ADMIN: Set[str] = {"administrador", "coordinador"}

# Únicamente estos módulos operativos pueden desbloquearse con una clave TMP-*
MODULOS_TEMPORALES_VALIDOS: Set[str] = {
    "resumen",
    "visualizador",
    "directorio",
    "asistencias",
    "tesoreria",
    "secretaria",
    "grupos",
}

NOMBRES_MODULOS_VISIBLES: Dict[str, str] = {
    "resumen": "Resumen General",
    "visualizador": "Visualizador General",
    "directorio": "Directorio de Catequizandos",
    "asistencias": "Control de Asistencias",
    "tesoreria": "Tesorería",
    "secretaria": "Secretaría",
    "grupos": "Grupos y Salones",
    "accesos": "Accesos Temporales",
    "usuarios": "Gestión de Usuarios",
    "respaldos": "Respaldo y Restauración",
}

VERBOS_ACCION_VISIBLES: Dict[str, str] = {
    "leer": "consultar",
    "escribir": "registrar o editar en",
    "eliminar": "eliminar registros en",
}

# Acciones posibles: "leer", "escribir", "eliminar"
PERMISOS_MATRIZ: Dict[str, Dict[str, Set[str]]] = {
    "administrador": {
        "resumen": {"leer"},
        "visualizador": {"leer"},
        "directorio": {"leer", "escribir", "eliminar"},
        "asistencias": {"leer", "escribir", "eliminar"},
        "tesoreria": {"leer", "escribir", "eliminar"},
        "secretaria": {"leer", "escribir", "eliminar"},
        "grupos": {"leer", "escribir"},
        "accesos": {"leer", "escribir"},
        "usuarios": {"leer", "escribir", "eliminar"},
        "respaldos": {"leer", "escribir"},
    },
    "coordinador": {
        "resumen": {"leer"},
        "visualizador": {"leer"},
        "directorio": {"leer", "escribir"},      # Sin eliminar
        "asistencias": {"leer", "escribir"},     # Incluye auditoría; sin eliminar
        "tesoreria": {"leer"},                   # Solo lectura
        "secretaria": {"leer"},                  # Solo lectura
        "grupos": {"leer", "escribir"},
        "accesos": {"leer", "escribir"},         # Códigos SRV-* y TMP-*
        "usuarios": {"leer", "escribir"},        # Solo roles nivel 3-5; sin eliminar
    },
    "secretario": {
        "resumen": {"leer"},
        "visualizador": {"leer"},
        "directorio": {"leer", "escribir"},      # Sin eliminar
        "asistencias": {"leer"},                 # Solo lectura para constancias
        "secretaria": {"leer", "escribir"},      # Sin eliminar
    },
    "tesorero": {
        "resumen": {"leer"},
        "visualizador": {"leer"},
        "tesoreria": {"leer", "escribir"},       # Anulación/borrado queda en Admin
    },
    "catequista": {
        "resumen": {"leer"},
        "visualizador": {"leer"},
        "directorio": {"leer"},
        "asistencias": {"leer"},                 # Web solo lectura; escaneo via APK SRV-*
        "grupos": {"leer"},
    },
    "vocal": {
        "asistencias": {"leer"},                 # Web solo lectura; otros módulos via TMP-*
    },
}


def _ahora_utc_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def normalizar_rol(nombre_rol: str | None) -> str:
    limpio = (nombre_rol or "").strip().lower()
    return ALIAS_ROLES.get(limpio, limpio)


def nivel_de_rol(usuario: models.Usuario) -> int:
    rol_norm = normalizar_rol(usuario.rol.nombre_rol if usuario.rol else "")
    if rol_norm in ROLES_OFICIALES:
        return ROLES_OFICIALES[rol_norm][1]
    return usuario.rol.nivel_acceso if usuario.rol else 99


def parsear_modulos_csv(raw: str | None) -> List[str]:
    if not raw:
        return []
    return sorted({
        m.strip().lower()
        for m in raw.split(",")
        if m.strip().lower() in MODULOS_TEMPORALES_VALIDOS
    })


def _a_hora_peru(dt) -> str:
    if not dt:
        return "-"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(PERU_TZ).strftime("%Y-%m-%d %H:%M:%S")


def calcular_permisos_efectivos(usuario: models.Usuario) -> Dict[str, List[str]]:
    rol_norm = normalizar_rol(usuario.rol.nombre_rol if usuario.rol else "")
    base = PERMISOS_MATRIZ.get(rol_norm, {})
    resultado: Dict[str, Set[str]] = {mod: set(acc) for mod, acc in base.items()}

    tmp_modulos = getattr(usuario, "tmp_modulos", []) or []
    tmp_solo_lectura = getattr(usuario, "tmp_solo_lectura", True)
    for mod in tmp_modulos:
        if mod in MODULOS_TEMPORALES_VALIDOS:
            resultado.setdefault(mod, set()).add("leer")
            if not tmp_solo_lectura and mod not in {"resumen", "visualizador"}:
                resultado[mod].add("escribir")
            # Las claves TMP-* no conceden permiso de eliminar

    return {mod: sorted(acc) for mod, acc in resultado.items()}


def obtener_usuario_actual(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)):
    excepcion_credenciales = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Tu sesión no es válida o ya expiró. Vuelve a iniciar sesión.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, security.SECRET_KEY, algorithms=[security.ALGORITHM])
        dni: str | None = payload.get("sub")
        if not dni:
            raise excepcion_credenciales
    except JWTError:
        raise excepcion_credenciales

    dni_limpio = str(dni).strip()
    if dni_limpio == DNI_CUENTA_SISTEMA:
        raise excepcion_credenciales

    usuario = db.query(models.Usuario).filter(
        models.Usuario.dni == dni_limpio,
        models.Usuario.estado == True,
    ).first()
    if usuario is None or usuario.rol is None:
        raise excepcion_credenciales

    # Si el token pertenece a una cuenta anterior con el mismo DNI, rechazarlo
    id_tok = payload.get("id_usuario")
    if id_tok is not None:
        try:
            if int(id_tok) != int(usuario.id_usuario):
                raise excepcion_credenciales
        except (ValueError, TypeError):
            raise excepcion_credenciales

    # Si el JWT trae una clave temporal, se valida en vivo contra TiDB (revocación inmediata)
    usuario.tmp_codigo = None
    usuario.tmp_modulos = []
    usuario.tmp_solo_lectura = True
    usuario.tmp_expirada = False

    tmp_codigo = payload.get("tmp_codigo")
    if tmp_codigo:
        clave = db.query(models.ClaveTemporal).filter(
            models.ClaveTemporal.codigo == str(tmp_codigo).strip().upper(),
            models.ClaveTemporal.activa == True,
        ).first()
        ahora = _ahora_utc_naive()
        vigente = (
            clave is not None
            and (clave.fecha_expiracion is None or clave.fecha_expiracion > ahora)
        )
        if vigente:
            usuario.tmp_codigo = clave.codigo
            usuario.tmp_modulos = parsear_modulos_csv(clave.modulos_permitidos)
            usuario.tmp_solo_lectura = bool(clave.solo_lectura)
        else:
            usuario.tmp_expirada = True

    return usuario


def requerir_solo_admin(usuario: models.Usuario = Depends(obtener_usuario_actual)):
    rol_norm = normalizar_rol(usuario.rol.nombre_rol if usuario.rol else "")
    if rol_norm not in ROLES_SUPER_ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Esta acción es exclusiva para el Administrador principal.",
        )
    return usuario


def requerir_admin(usuario: models.Usuario = Depends(obtener_usuario_actual)):
    rol_norm = normalizar_rol(usuario.rol.nombre_rol if usuario.rol else "")
    if rol_norm not in ROLES_ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Esta acción solo está permitida para Administradores o Coordinadores.",
        )
    return usuario


def requerir_modulo(modulo: str, accion: str = "leer"):
    mod_clave = modulo.strip().lower()
    acc_clave = accion.strip().lower()

    def _validador(usuario: models.Usuario = Depends(obtener_usuario_actual)):
        permisos = calcular_permisos_efectivos(usuario)
        if acc_clave in permisos.get(mod_clave, []):
            return usuario
        if getattr(usuario, "tmp_expirada", False):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Tu clave temporal expiró o fue revocada. Solicita una nueva o vuelve a iniciar sesión.",
            )
        mod_lbl = NOMBRES_MODULOS_VISIBLES.get(mod_clave, mod_clave)
        verbo_lbl = VERBOS_ACCION_VISIBLES.get(acc_clave, f"realizar '{acc_clave}' en")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Tu rol no tiene permiso para {verbo_lbl} {mod_lbl}.",
        )

    return _validador


def requerir_roles(roles_permitidos: List[str]):
    permitidos = {normalizar_rol(r) for r in roles_permitidos} | ROLES_ADMIN

    def _validador(usuario: models.Usuario = Depends(obtener_usuario_actual)):
        rol_norm = normalizar_rol(usuario.rol.nombre_rol if usuario.rol else "")
        if rol_norm not in permitidos:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Tu rol no tiene privilegios suficientes para realizar esta acción.",
            )
        return usuario

    return _validador


def requerir_rol_tesoreria(usuario: models.Usuario = Depends(requerir_roles(["tesorero"]))):
    return usuario


def obtener_anio_activo(db: Session) -> int:
    cfg = db.query(models.ConfiguracionSistema).filter(
        models.ConfiguracionSistema.clave == "anio_activo"
    ).first()
    if not cfg:
        cfg = models.ConfiguracionSistema(clave="anio_activo", valor=str(ANIO_DEFAULT))
        db.add(cfg)
        try:
            db.commit()
            return ANIO_DEFAULT
        except IntegrityError:
            db.rollback()
            cfg = db.query(models.ConfiguracionSistema).filter(
                models.ConfiguracionSistema.clave == "anio_activo"
            ).first()
            if not cfg:
                return ANIO_DEFAULT
    try:
        return int(cfg.valor)
    except (ValueError, TypeError):
        return ANIO_DEFAULT