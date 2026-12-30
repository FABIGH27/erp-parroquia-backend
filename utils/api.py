import requests
import streamlit as st
from datetime import datetime, timedelta, timezone

API_URL = "https://erp-parroquia-api.onrender.com"
PERU_TZ = timezone(timedelta(hours=-5))


def ahora_peru() -> datetime:
    return datetime.now(PERU_TZ)


def auth_headers() -> dict:
    token = st.session_state.get("access_token", "")
    return {"Authorization": f"Bearer {token}"} if token else {}


@st.cache_resource
def get_http_session():
    return requests.Session()


@st.cache_data(ttl=45, show_spinner=False)
def _api_get_cached(ruta: str, params=None, token: str = ""):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    r = get_http_session().get(
        f"{API_URL}{ruta}",
        params=params,
        headers=headers,
        timeout=30,
    )
    r.raise_for_status()
    return r.json()


def api_get(ruta: str, params=None):
    try:
        params_final = dict(params) if params else {}
        if ruta not in {"/api/v1/admin/ciclos", "/api/v1/admin/mi-sesion"} and "anio" not in params_final:
            anio_sel = st.session_state.get("anio_seleccionado")
            if anio_sel is not None:
                params_final["anio"] = anio_sel
        token = st.session_state.get("access_token", "")
        return _api_get_cached(ruta, params_final or None, token)
    except Exception:
        return None


def api_get_raw(ruta: str, params=None, timeout: int = 15):
    return get_http_session().get(
        f"{API_URL}{ruta}",
        params=params,
        headers=auth_headers(),
        timeout=timeout,
    )


def api_post(ruta: str, json=None, params=None, timeout: int = 30):
    return get_http_session().post(
        f"{API_URL}{ruta}",
        json=json,
        params=params,
        headers=auth_headers(),
        timeout=timeout,
    )


def api_put(ruta: str, json=None, params=None, timeout: int = 30):
    return get_http_session().put(
        f"{API_URL}{ruta}",
        json=json,
        params=params,
        headers=auth_headers(),
        timeout=timeout,
    )


def api_delete(ruta: str, params=None, timeout: int = 30):
    return get_http_session().delete(
        f"{API_URL}{ruta}",
        params=params,
        headers=auth_headers(),
        timeout=timeout,
    )


def extraer_error_api(resp, fallback: str = "Ocurrió un error inesperado.") -> str:
    try:
        data = resp.json()
        if isinstance(data, dict) and data.get("detail"):
            return str(data["detail"])
    except Exception:
        pass
    return resp.text or fallback


def es_super_admin() -> bool:
    rol_clave = (st.session_state.get("rol_clave") or "").strip().lower()
    rol_raw = (st.session_state.get("admin_rol") or "").strip().lower()
    return rol_clave == "administrador" or rol_raw in {"administrador", "admin"}


def _tiene_permiso(modulo: str, accion: str) -> bool:
    permisos = st.session_state.get("permisos") or {}
    return accion.strip().lower() in permisos.get(modulo.strip().lower(), [])


def puede_leer(modulo: str) -> bool:
    return _tiene_permiso(modulo, "leer")


def puede_escribir(modulo: str) -> bool:
    return _tiene_permiso(modulo, "escribir")


def puede_eliminar(modulo: str) -> bool:
    return _tiene_permiso(modulo, "eliminar")


def es_anio_historico() -> bool:
    anio_act = st.session_state.get("anio_activo")
    anio_sel = st.session_state.get("anio_seleccionado")
    return anio_act is not None and anio_sel is not None and int(anio_sel) != int(anio_act)


def aviso_solo_lectura(modulo: str = "este módulo"):
    anio_sel = st.session_state.get("anio_seleccionado")
    anio_act = st.session_state.get("anio_activo")
    st.info(
        f"👁️ **Modo solo lectura ({anio_sel})**: para registrar, editar o eliminar en {modulo} "
        f"sin mezclar promociones, cambia a **{anio_act}** en el menú lateral o pide al Administrador "
        f"volver temporalmente el **Año Operativo** a **{anio_sel}**."
    )


COLEGIOS_PARROQUIA = [
    "Mercedes",
    "Politécnico",
    "Santa Mónica",
    "César Vallejo",
    "San Francisco de Borja",
    "Particulares",
]

ESTADOS_BAUTISMO = ["Bautizado", "Por bautizar"]
TEMAS_CATEQUESIS = [f"Tema {i}" for i in range(1, 27)]
MISAS_ANUALES = [f"Misa {i}" for i in range(1, 31)]
ACTIVIDADES_PARROQUIALES = [
    "Bienvenida",
    "Corpus Christi",
    "Pollada",
    "Marcha por la Paz",
    "San Francisco de Asis",
    "Retiro Espiritual",
    "Confesión",
    "Ensayo de Ceremonia",
    "Ceremonia",
]

GRUPOS_OPCIONES = ["Sin asignar", "Grupo Único", "Grupo A", "Grupo B", "Grupo C", "Grupo D"]
SALONES_OPCIONES = ["Sin asignar", "Salón 1", "Salón 2", "Salón 3", "Salón 4"]
LETRAS_AZ = list("ABCDEFGHIJKLMNOPQRSTUVWXYZ")