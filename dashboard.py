import html
import requests
import streamlit as st

st.set_page_config(page_title="ERP Parroquia - Confirmación", layout="wide")

from utils.api import (
    API_URL,
    ahora_peru,
    api_get,
    api_post,
    api_put,
    extraer_error_api,
)
from utils.estilos import _img_b64, aplicar_estilo_franciscano
from views.vista_resumen import mostrar_resumen
from views.vista_visualizador import mostrar_visualizador
from views.vista_directorio import mostrar_directorio
from views.vista_asistencias import mostrar_asistencias
from views.vista_tesoreria import mostrar_tesoreria
from views.vista_secretaria import mostrar_secretaria
from views.vista_grupos import mostrar_grupos
from views.vista_admin import (
    mostrar_accesos_temporales,
    mostrar_gestion_usuarios,
    mostrar_respaldo,
)

aplicar_estilo_franciscano()

MODULOS_ORDEN = [
    ("resumen", "📊 Resumen General", mostrar_resumen),
    ("visualizador", "🔎 Visualizador General", mostrar_visualizador),
    ("directorio", "👥 Directorio de Catequizandos", mostrar_directorio),
    ("asistencias", "📋 Control de Asistencias", mostrar_asistencias),
    ("tesoreria", "💰 Tesorería", mostrar_tesoreria),
    ("secretaria", "📁 Secretaría", mostrar_secretaria),
    ("grupos", "🏫 Grupos y Salones", mostrar_grupos),
    ("accesos", "🔐 Accesos Temporales", mostrar_accesos_temporales),
    ("usuarios", "👤 Gestión de Usuarios", mostrar_gestion_usuarios),
    ("respaldos", "💾 Respaldo y Restauración", mostrar_respaldo),
]

ALIAS_ROLES = {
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

# Respaldo alineado con rt_deps.PERMISOS_MATRIZ (si aún no responde con permisos en el login)
PERMISOS_FALLBACK = {
    "administrador": {
        "resumen": ["leer"],
        "visualizador": ["leer"],
        "directorio": ["leer", "escribir", "eliminar"],
        "asistencias": ["leer", "escribir", "eliminar"],
        "tesoreria": ["leer", "escribir", "eliminar"],
        "secretaria": ["leer", "escribir", "eliminar"],
        "grupos": ["leer", "escribir"],
        "accesos": ["leer", "escribir"],
        "usuarios": ["leer", "escribir", "eliminar"],
        "respaldos": ["leer", "escribir"],
    },
    "coordinador": {
        "resumen": ["leer"],
        "visualizador": ["leer"],
        "directorio": ["leer", "escribir"],
        "asistencias": ["leer", "escribir"],
        "tesoreria": ["leer"],
        "secretaria": ["leer"],
        "grupos": ["leer", "escribir"],
        "accesos": ["leer", "escribir"],
        "usuarios": ["leer", "escribir"],
    },
    "secretario": {
        "resumen": ["leer"],
        "visualizador": ["leer"],
        "directorio": ["leer", "escribir"],
        "asistencias": ["leer"],
        "secretaria": ["leer", "escribir"],
    },
    "tesorero": {
        "resumen": ["leer"],
        "visualizador": ["leer"],
        "tesoreria": ["leer", "escribir"],
    },
    "catequista": {
        "resumen": ["leer"],
        "visualizador": ["leer"],
        "directorio": ["leer"],
        "asistencias": ["leer"],
        "grupos": ["leer"],
    },
    "vocal": {
        "asistencias": ["leer"],
    },
}


def _limpiar_sesion():
    claves_fijas = [
        "admin_logueado", "admin_info", "admin_rol", "rol_clave", "nivel_acceso",
        "admin_id", "access_token", "base_access_token", "permisos", "base_permisos",
        "tmp_info", "acceso_temporal", "anio_seleccionado", "anio_activo", "modulo_actual",
        "ficha_id_actual", "dnis_directorio_filtrados", "r2_links_activos",
        "ultimo_codigo_srv", "ultima_clave_tmp", "flash_dashboard",
    ]
    for clave in claves_fijas:
        st.session_state.pop(clave, None)
    for clave in list(st.session_state.keys()):
        if clave.startswith("flash_"):
            st.session_state.pop(clave, None)


# Estado de sesión inicial
if "admin_logueado" not in st.session_state:
    st.session_state["admin_logueado"] = False
    st.session_state["admin_info"] = ""
    st.session_state["admin_rol"] = ""
    st.session_state["rol_clave"] = ""
    st.session_state["nivel_acceso"] = 99
    st.session_state["admin_id"] = None
    st.session_state["access_token"] = ""
    st.session_state["base_access_token"] = ""
    st.session_state["permisos"] = {}
    st.session_state["base_permisos"] = {}
    st.session_state["tmp_info"] = None

if "acceso_temporal" not in st.session_state:
    st.session_state["acceso_temporal"] = False

# =========================================================
# PANTALLA DE INICIO DE SESIÓN GENERAL
# =========================================================
if not st.session_state["admin_logueado"]:
    col_izq, col_centro, col_der = st.columns([1, 2, 1])
    with col_centro:
        b64_portada = _img_b64("assets/portada.jpg")
        if b64_portada:
            st.markdown(
                f'<img src="{b64_portada}" '
                f'style="width:100%; border-radius:18px; margin-bottom:14px; '
                f'box-shadow:0 6px 18px rgba(46,32,24,0.14);" />',
                unsafe_allow_html=True,
            )
        st.markdown(
            "<h3 style='text-align:center; color:#2E2018; margin-bottom:2px;'>🔒 Inicio de Sesión Administrativo</h3>"
            "<p style='text-align:center; color:#7A5C48; font-size:0.9rem;'>Ingresa con tu cuenta de Administrador, Coordinador, Secretario, Tesorero, Catequista o Vocal.</p>",
            unsafe_allow_html=True,
        )

        with st.form("login_general_form"):
            dni_input = st.text_input("DNI de Usuario", max_chars=8)
            pass_input = st.text_input("Contraseña", type="password")
            btn_ingresar = st.form_submit_button("Ingresar al Sistema", use_container_width=True)

            if btn_ingresar:
                dni_limpio = dni_input.strip()
                if not dni_limpio or not pass_input:
                    st.warning("Ingresa tu DNI y tu contraseña.")
                else:
                    try:
                        resp = requests.post(
                            f"{API_URL}/api/v1/admin/login",
                            json={"dni": dni_limpio, "password": pass_input},
                            timeout=20,
                        )
                        if resp.status_code == 200:
                            data = resp.json()
                            rol_raw = data.get("rol", "")
                            rol_clave = data.get("rol_clave") or ALIAS_ROLES.get(
                                rol_raw.strip().lower(), rol_raw.strip().lower()
                            )
                            permisos = data.get("permisos") or PERMISOS_FALLBACK.get(
                                rol_clave, {"resumen": ["leer"]}
                            )
                            token = data.get("access_token", "")

                            st.session_state["admin_logueado"] = True
                            st.session_state["admin_info"] = f"{data['usuario']} ({rol_raw})"
                            st.session_state["admin_rol"] = rol_raw
                            st.session_state["rol_clave"] = rol_clave
                            st.session_state["nivel_acceso"] = data.get("nivel_acceso", 99)
                            st.session_state["admin_id"] = data.get("id_usuario")
                            st.session_state["access_token"] = token
                            st.session_state["base_access_token"] = token
                            st.session_state["permisos"] = permisos
                            st.session_state["base_permisos"] = permisos
                            st.session_state["tmp_info"] = None
                            st.session_state["acceso_temporal"] = False
                            st.cache_data.clear()
                            st.rerun()
                        else:
                            st.error(extraer_error_api(resp, "DNI o contraseña incorrectos."))
                    except Exception as exc:
                        st.error(
                            extraer_error_api(
                                exc,
                                "No se pudo conectar con el servidor. Espera unos segundos e intenta nuevamente.",
                            )
                        )

    st.stop()

# =========================================================
# MENÚ LATERAL (SIDEBAR) CON PERMISOS POR ROL (RBAC)
# =========================================================
b64_tau = _img_b64("assets/tau.jpg")
if b64_tau:
    st.sidebar.markdown(
        f"""
        <div style="text-align:center; padding:8px 0 12px 0;">
            <img src="{b64_tau}"
                style="width:92px; height:92px; object-fit:cover; border-radius:50%;
                    border:2px solid #9C6644; background:#FFFFFF; padding:4px;" />
            <div style="font-size:1.15rem; font-weight:700; margin-top:8px;">Confirmación</div>
            <div style="font-size:0.8rem; opacity:0.8;">Paz y Bien • ERP Parroquial</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
else:
    st.sidebar.title("⛪ ERP Parroquia")

admin_info_seguro = html.escape(str(st.session_state["admin_info"]))
st.sidebar.markdown(
    f'<div style="background-color:#3E2C22; border:1px solid #9C6644; border-radius:12px; '
    f'padding:10px 14px; color:#F5EFE6; font-weight:600; font-size:0.95rem; margin-bottom:12px;">'
    f'👤 {admin_info_seguro}</div>',
    unsafe_allow_html=True,
)

rol_clave = st.session_state.get("rol_clave") or ALIAS_ROLES.get(
    st.session_state.get("admin_rol", "").strip().lower(), ""
)
es_super_admin = rol_clave == "administrador"
permisos_actuales = st.session_state.get("permisos") or PERMISOS_FALLBACK.get(
    rol_clave, {"resumen": ["leer"]}
)

# =========================================================
# SELECTOR MULTI-AÑO (PROMOCIÓN)
# =========================================================
ciclos_data = api_get("/api/v1/admin/ciclos")
if ciclos_data:
    anio_activo_srv = ciclos_data.get("anio_activo", 2026)
    anios_disp = ciclos_data.get("anios_disponibles", [anio_activo_srv])
else:
    anio_activo_srv = 2026
    anios_disp = [2026]

st.session_state["anio_activo"] = anio_activo_srv
if "anio_seleccionado" not in st.session_state or st.session_state["anio_seleccionado"] not in anios_disp:
    st.session_state["anio_seleccionado"] = anio_activo_srv

anio_elegido = st.sidebar.selectbox(
    "📅 Promoción / Año:",
    options=anios_disp,
    index=anios_disp.index(st.session_state["anio_seleccionado"]),
    format_func=lambda a: f"Promoción {a} (Activo)" if a == anio_activo_srv else f"Promoción {a} (Histórico)",
)

if anio_elegido != st.session_state["anio_seleccionado"]:
    st.session_state["anio_seleccionado"] = anio_elegido
    st.session_state.pop("ficha_id_actual", None)
    st.session_state.pop("dnis_directorio_filtrados", None)
    st.cache_data.clear()
    st.rerun()

if anio_elegido != anio_activo_srv:
    st.sidebar.markdown(
        f'<div style="background-color:#4A311D; border:1px solid #D4A373; '
        f'border-left:4px solid #E9B872; border-radius:10px; padding:10px 12px; '
        f'color:#F5EFE6; font-size:0.86rem; line-height:1.4; margin:6px 0 10px 0;">'
        f'👁️ <strong>Consultando historial {anio_elegido}</strong> (solo lectura).<br>'
        f'La operación activa está en <strong>{anio_activo_srv}</strong>.'
        f'</div>',
        unsafe_allow_html=True,
    )

if es_super_admin:
    with st.sidebar.expander("⚙️ Cambiar Año Operativo"):
        st.caption(
            "Define el año en el que operarán el Dashboard, la APK móvil y el Portal. "
            "No borra datos de años anteriores."
        )
        max_permitido = max(int(anio_activo_srv), ahora_peru().year + 1)
        nuevo_anio = st.number_input(
            "Año activo:",
            min_value=2024,
            max_value=max_permitido,
            value=int(anio_activo_srv),
            step=1,
            key="input_nuevo_anio_activo",
        )

        if int(nuevo_anio) != int(anio_activo_srv):
            frase_esperada = f"CAMBIAR-{int(nuevo_anio)}"
            st.warning(
                f"Al cambiar de **{anio_activo_srv}** a **{int(nuevo_anio)}**, "
                "el Dashboard y los nuevos códigos APK operarán en ese año."
            )
            texto_conf = st.text_input(
                f"Escribe {frase_esperada} para confirmar:",
                key="input_conf_anio_activo",
            )
            if st.button(
                "Confirmar Cambio de Año",
                use_container_width=True,
                key="btn_guardar_anio",
                disabled=(texto_conf.strip().upper() != frase_esperada),
            ):
                try:
                    r_anio = api_put(
                        "/api/v1/admin/anio-activo",
                        json={
                            "anio": int(nuevo_anio),
                            "confirmacion": texto_conf.strip().upper(),
                        },
                        timeout=15,
                    )
                    if r_anio.status_code == 200:
                        res = r_anio.json()
                        st.session_state["anio_seleccionado"] = int(nuevo_anio)
                        st.session_state.pop("ultimo_codigo_srv", None)
                        st.session_state.pop("ficha_id_actual", None)
                        st.session_state.pop("dnis_directorio_filtrados", None)
                        st.cache_data.clear()
                        detalle_apk = (
                            f" (códigos APK revocados: {res['codigos_apk_revocados']})"
                            if "codigos_apk_revocados" in res
                            else f" (códigos APK activos de otro año: {res.get('codigos_apk_activos_otro_anio', 0)})"
                        )
                        st.session_state["flash_dashboard"] = (
                            "success",
                            f"Año operativo cambiado a {int(nuevo_anio)}{detalle_apk}.",
                        )
                        st.rerun()
                    else:
                        st.error(extraer_error_api(r_anio, "No se pudo cambiar el año operativo."))
                except Exception as exc:
                    st.error(
                        extraer_error_api(
                            exc,
                            "No se pudo conectar con el servidor para cambiar el año.",
                        )
                    )
        else:
            st.caption(f"Actualmente operando en **{anio_activo_srv}**.")

st.sidebar.divider()

# Navegación dinámica según permisos efectivos (rol base + clave TMP-* si está activa)
opciones_disponibles = [
    (slug, etiqueta, fn)
    for slug, etiqueta, fn in MODULOS_ORDEN
    if "leer" in permisos_actuales.get(slug, [])
]
if not opciones_disponibles:
    opciones_disponibles = [("asistencias", "📋 Control de Asistencias", mostrar_asistencias)]

etiquetas_menu = [etiqueta for _, etiqueta, _ in opciones_disponibles]
pagina = st.sidebar.radio("Navegación", etiquetas_menu)
slug_actual, _, vista_actual = next(item for item in opciones_disponibles if item[1] == pagina)
st.session_state["modulo_actual"] = slug_actual

# Claves temporales acotadas (para cualquier rol distinto de Administrador)
if not es_super_admin:
    st.sidebar.divider()
    tmp_info = st.session_state.get("tmp_info")
    if st.session_state.get("acceso_temporal") and tmp_info:
        modo_lbl = "Solo lectura" if tmp_info.get("tmp_solo_lectura", True) else "Lectura y registro"
        mods_lbl = html.escape(", ".join(tmp_info.get("tmp_modulos", [])) or "-")
        codigo_lbl = html.escape(str(tmp_info.get("tmp_codigo") or "-"))
        expira_lbl = html.escape(str(tmp_info.get("tmp_expira_peru", "-")))
        st.sidebar.markdown(
            f'<div style="background-color:#2F3A32; border:1px solid #7CA982; '
            f'border-left:4px solid #A3C9A8; border-radius:10px; padding:10px 12px; '
            f'color:#F5EFE6; font-size:0.85rem; line-height:1.4; margin-bottom:10px;">'
            f'🔓 <strong>Clave temporal {codigo_lbl}</strong><br>'
            f'Módulos: <code>{mods_lbl}</code><br>'
            f'Modo: <strong>{modo_lbl}</strong><br>'
            f'Expira: {expira_lbl}'
            f'</div>',
            unsafe_allow_html=True,
        )
        if st.sidebar.button("Quitar clave temporal", use_container_width=True):
            st.session_state["access_token"] = st.session_state.get("base_access_token", "")
            st.session_state["permisos"] = st.session_state.get("base_permisos", {})
            st.session_state["tmp_info"] = None
            st.session_state["acceso_temporal"] = False
            st.cache_data.clear()
            st.rerun()
    else:
        with st.sidebar.expander("🔑 ¿Tienes clave temporal?"):
            clave_ingresada = st.text_input("Código temporal", placeholder="Ej: TMP-A1B2C3")
            if st.button("Desbloquear módulos", use_container_width=True):
                codigo_tmp = clave_ingresada.strip().upper()
                if not codigo_tmp:
                    st.warning("Ingresa tu código temporal.")
                else:
                    try:
                        r = api_post(
                            "/api/v1/admin/validar-clave-temporal",
                            json={"codigo": codigo_tmp},
                            timeout=15,
                        )
                        if r.status_code == 200:
                            data_tmp = r.json()
                            if not data_tmp.get("access_token") or not data_tmp.get("tmp_codigo"):
                                st.error(
                                    "El servidor respondió con un formato antiguo de clave temporal. "
                                    "Verifica que el último deploy de `routers/rt_auth.py` en Render esté en Live."
                                )
                            else:
                                st.session_state["access_token"] = data_tmp["access_token"]
                                st.session_state["permisos"] = data_tmp.get("permisos", permisos_actuales)
                                st.session_state["tmp_info"] = data_tmp
                                st.session_state["acceso_temporal"] = True
                                st.cache_data.clear()
                                st.session_state["flash_dashboard"] = (
                                    "success",
                                    data_tmp.get("mensaje", "Acceso temporal activado."),
                                )
                                st.rerun()
                        else:
                            st.error(extraer_error_api(r, "La clave temporal no es válida o ya expiró."))
                    except Exception as exc:
                        st.error(
                            extraer_error_api(
                                exc,
                                "No se pudo conectar con el servidor para validar la clave.",
                            )
                        )

if st.sidebar.button("🔄 Actualizar datos", use_container_width=True):
    st.cache_data.clear()
    st.rerun()

st.sidebar.divider()
if st.sidebar.button("🚪 Cerrar sesión", use_container_width=True):
    _limpiar_sesion()
    st.cache_data.clear()
    st.rerun()

# Notificación persistente tras st.rerun()
flash_dash = st.session_state.pop("flash_dashboard", None)
if flash_dash:
    nivel, texto = flash_dash
    if nivel == "success":
        st.success(texto)
    elif nivel == "warning":
        st.warning(texto)
    else:
        st.error(texto)

# Aviso visual de solo lectura si el rol/clave actual no tiene permiso de escritura en este módulo
if slug_actual not in {"resumen", "visualizador"} and "escribir" not in permisos_actuales.get(slug_actual, []):
    st.info("👁️ Tu rol (o clave temporal) tiene acceso de **solo lectura** en este módulo.")

# =========================================================
# ENRUTADOR DE VISTAS
# =========================================================
vista_actual()