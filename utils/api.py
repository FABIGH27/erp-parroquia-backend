import requests
import streamlit as st
from datetime import datetime, timedelta, timezone

API_URL = "https://erp-parroquia-api.onrender.com"
PERU_TZ = timezone(timedelta(hours=-5))

_MENSAJES_POR_CODIGO = {
    400: "Los datos enviados no son válidos. Revisa los campos e intenta nuevamente.",
    401: "Tu sesión no es válida o ya expiró. Cierra sesión y vuelve a ingresar.",
    403: "Tu rol no tiene permiso para realizar esta acción.",
    404: "No se encontró el registro o recurso solicitado.",
    405: "Operación no permitida por el servidor.",
    408: "El servidor tardó demasiado en responder. Espera unos segundos e intenta de nuevo.",
    409: "Conflicto de datos: el registro ya existe o ya fue procesado anteriormente.",
    413: "El archivo supera el tamaño máximo permitido (5 MB).",
    422: "Revisa los campos obligatorios y el formato de los datos ingresados.",
    429: "Demasiados intentos seguidos. Espera unos minutos e intenta nuevamente.",
    500: "Ocurrió un error interno en el servidor. Intenta nuevamente en unos segundos; si persiste, avisa al administrador.",
    502: "El servidor se está iniciando o no está disponible temporalmente. Espera 15–30 segundos y vuelve a intentar.",
    503: "El servidor o la base de datos no están disponibles temporalmente. Espera unos segundos y reintenta.",
    504: "El servidor tardó demasiado en responder. Espera 15–30 segundos y vuelve a intentar.",
}

_TRADUCCIONES_TEXTO_EN = {
    "internal server error": _MENSAJES_POR_CODIGO[500],
    "bad gateway": _MENSAJES_POR_CODIGO[502],
    "service unavailable": _MENSAJES_POR_CODIGO[503],
    "gateway timeout": _MENSAJES_POR_CODIGO[504],
    "not found": _MENSAJES_POR_CODIGO[404],
    "unauthorized": _MENSAJES_POR_CODIGO[401],
    "not authenticated": _MENSAJES_POR_CODIGO[401],
    "forbidden": _MENSAJES_POR_CODIGO[403],
    "method not allowed": _MENSAJES_POR_CODIGO[405],
    "bad request": _MENSAJES_POR_CODIGO[400],
}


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


def _humanizar_texto_error(texto: str, status_code: int | None = None) -> str:
    limpio = (texto or "").strip()
    if not limpio:
        return _MENSAJES_POR_CODIGO.get(status_code, "")
    lower = limpio.lower()
    if "<html" in lower or "<!doctype" in lower:
        return _MENSAJES_POR_CODIGO.get(status_code, "")
    if lower in _TRADUCCIONES_TEXTO_EN:
        return _TRADUCCIONES_TEXTO_EN[lower]
    if len(limpio) > 400:
        return _MENSAJES_POR_CODIGO.get(status_code, limpio[:350] + "...")
    return limpio


def _formatear_lista_validacion(items: list) -> str:
    mensajes = []
    for err in items:
        if not isinstance(err, dict):
            continue
        loc = [str(p) for p in err.get("loc", []) if str(p) not in {"body", "query", "path", "form"}]
        campo = loc[-1].replace("_", " ").capitalize() if loc else "campo"
        tipo = str(err.get("type", ""))
        if tipo == "missing":
            m = f"Falta completar '{campo}'."
        else:
            m = f"Revisa el valor de '{campo}'."
        if m not in mensajes:
            mensajes.append(m)
    return " ".join(mensajes[:3]) if mensajes else _MENSAJES_POR_CODIGO[422]


def extraer_error_api(resp, fallback: str = "Ocurrió un error inesperado.") -> str:
    if resp is None:
        return fallback
    if isinstance(resp, requests.exceptions.Timeout):
        return (
            "El servidor tardó demasiado en responder (puede estar despertando). "
            "Espera 15–30 segundos y vuelve a intentar."
        )
    if isinstance(resp, requests.exceptions.ConnectionError):
        return "No se pudo conectar con el servidor. Revisa tu conexión a internet e intenta nuevamente."
    if isinstance(resp, Exception):
        return fallback

    status_code = getattr(resp, "status_code", None)
    try:
        data = resp.json()
        if isinstance(data, dict):
            raw_detail = data.get("detail")
            codigo_err = str(data.get("codigo_error") or "").strip()
            msg = ""
            if isinstance(raw_detail, list):
                msg = _formatear_lista_validacion(raw_detail)
            elif raw_detail is not None:
                msg = _humanizar_texto_error(str(raw_detail), status_code)
            elif data.get("mensaje"):
                msg = _humanizar_texto_error(str(data["mensaje"]), status_code)

            if msg:
                if codigo_err and codigo_err not in msg:
                    msg = f"{msg} (Código: {codigo_err})"
                return msg
    except Exception:
        pass

    texto_plano = _humanizar_texto_error(getattr(resp, "text", ""), status_code)
    if texto_plano:
        return texto_plano

    return _MENSAJES_POR_CODIGO.get(status_code, fallback)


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