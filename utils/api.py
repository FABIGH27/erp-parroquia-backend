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
    r = get_http_session().get(f"{API_URL}{ruta}", params=params, headers=headers, timeout=30)
    r.raise_for_status()
    return r.json()


def api_get(ruta: str, params=None):
    try:
        params_final = dict(params) if params else {}
        if ruta != "/api/v1/admin/ciclos" and "anio" not in params_final:
            anio_sel = st.session_state.get("anio_seleccionado")
            if anio_sel is not None:
                params_final["anio"] = anio_sel
        token = st.session_state.get("access_token", "")
        return _api_get_cached(ruta, params_final or None, token)
    except Exception:
        return None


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