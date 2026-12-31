import logging
import os
from datetime import datetime, timedelta, timezone
import bcrypt
from jose import jwt

logger = logging.getLogger(__name__)


def _leer_entero_env(nombre: str, default: int, minimo: int = 1, maximo: int = 10080) -> int:
    raw = (os.getenv(nombre) or str(default)).strip()
    try:
        val = int(raw)
    except ValueError:
        return default
    return max(minimo, min(val, maximo))


def _cargar_secret_key() -> str:
    clave = (os.getenv("SECRET_KEY") or "").strip()
    en_produccion = bool(os.getenv("RENDER")) or os.getenv("ENVIRONMENT", "").strip().lower() == "production"

    if not clave:
        if en_produccion:
            raise RuntimeError(
                "Falta la variable de entorno SECRET_KEY en producción. "
                "Configúrala en Render antes de iniciar el servidor."
            )
        logger.warning(
            "SECRET_KEY no configurada: usando clave temporal solo para desarrollo local."
        )
        return "clave_local_solo_desarrollo_cambiar_en_render"

    if len(clave) < 32:
        logger.warning("SECRET_KEY es corta (<32 caracteres). Se recomienda usar una clave aleatoria más larga.")
    return clave


SECRET_KEY = _cargar_secret_key()
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = _leer_entero_env(
    "ACCESS_TOKEN_EXPIRE_MINUTES",
    default=480,  # 8 horas
    minimo=15,
    maximo=10080,
)


def obtener_hash_password(password: str) -> str:
    pwd_bytes = (password or "").encode("utf-8")
    if len(pwd_bytes) > 72:
        raise ValueError("La contraseña supera el límite de 72 bytes en bcrypt (usa menos caracteres especiales).")
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(pwd_bytes, salt).decode("utf-8")


def verificar_password(plain_password: str, hashed_password: str) -> bool:
    if not plain_password or not hashed_password:
        return False
    try:
        pwd_bytes = plain_password.encode("utf-8")
        if len(pwd_bytes) > 72:
            return False
        return bcrypt.checkpw(
            pwd_bytes,
            hashed_password.encode("utf-8"),
        )
    except (ValueError, TypeError):
        return False


def crear_token_acceso(data: dict) -> str:
    to_encode = data.copy()
    ahora = datetime.now(timezone.utc)
    expire = ahora + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"iat": ahora, "exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)