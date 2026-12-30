import requests
import streamlit as st

st.set_page_config(page_title="ERP Parroquia - Confirmación", layout="wide")

from utils.api import API_URL, ahora_peru, api_get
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


def _auth_headers() -> dict:
    token = st.session_state.get("access_token", "")
    return {"Authorization": f"Bearer {token}"} if token else {}


# Estado de sesión global
if "admin_logueado" not in st.session_state:
    st.session_state["admin_logueado"] = False
    st.session_state["admin_info"] = ""
    st.session_state["admin_rol"] = ""
    st.session_state["admin_id"] = 1
    st.session_state["access_token"] = ""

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
            "<p style='text-align:center; color:#7A5C48; font-size:0.9rem;'>Ingresa con tu cuenta de Coordinador, Secretario, Tesorero, Vocal o Catequista.</p>",
            unsafe_allow_html=True,
        )

        with st.form("login_general_form"):
            dni_input = st.text_input("DNI de Usuario")
            pass_input = st.text_input("Contraseña", type="password")
            btn_ingresar = st.form_submit_button("Ingresar al Sistema", use_container_width=True)

            if btn_ingresar:
                try:
                    resp = requests.post(
                        f"{API_URL}/api/v1/admin/login",
                        json={"dni": dni_input, "password": pass_input},
                        timeout=15
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        st.session_state["admin_logueado"] = True
                        st.session_state["admin_info"] = f"{data['usuario']} ({data['rol']})"
                        st.session_state["admin_rol"] = data["rol"]
                        st.session_state["admin_id"] = data.get("id_usuario", 1)
                        st.session_state["access_token"] = data.get("access_token", "")
                        st.session_state["acceso_temporal"] = False
                        st.cache_data.clear()
                        st.rerun()
                    else:
                        st.error(resp.json().get("detail", "Credenciales inválidas."))
                except Exception as e:
                    st.error(f"Error de conexión con la API: {e}")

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

st.sidebar.markdown(
    f'<div style="background-color:#3E2C22; border:1px solid #9C6644; border-radius:12px; '
    f'padding:10px 14px; color:#F5EFE6; font-weight:600; font-size:0.95rem; margin-bottom:12px;">'
    f'👤 {st.session_state["admin_info"]}</div>',
    unsafe_allow_html=True,
)

rol_actual = st.session_state.get("admin_rol", "").strip().lower()
es_admin = rol_actual in ["administrador", "admin", "coordinador"]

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
    st.cache_data.clear()
    st.rerun()

if anio_elegido != anio_activo_srv:
    st.sidebar.warning(
        f"👁️ Consultando historial {anio_elegido}. Los nuevos registros se guardan en {anio_activo_srv}."
    )

if rol_actual in ["administrador", "admin"]:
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
                "la APK y el Portal pasarán a consultar ese año y se revocarán los códigos SRV activos del año anterior."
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
                    r_anio = requests.put(
                        f"{API_URL}/api/v1/admin/anio-activo",
                        json={
                            "anio": int(nuevo_anio),
                            "confirmacion": texto_conf.strip().upper(),
                        },
                        headers=_auth_headers(),
                        timeout=15,
                    )
                    if r_anio.status_code == 200:
                        res = r_anio.json()
                        st.session_state["anio_seleccionado"] = int(nuevo_anio)
                        st.cache_data.clear()
                        st.success(
                            f"Año operativo cambiado a {int(nuevo_anio)} "
                            f"(códigos APK revocados: {res.get('codigos_apk_revocados', 0)})."
                        )
                        st.rerun()
                    else:
                        try:
                            msg = r_anio.json().get("detail", r_anio.text)
                        except Exception:
                            msg = r_anio.text
                        st.error(msg)
                except Exception as e:
                    st.error(f"Error de conexión: {e}")
        else:
            st.caption(f"Actualmente operando en **{anio_activo_srv}**.")

st.sidebar.divider()

TODOS_LOS_MODULOS = [
    "📊 Resumen General",
    "🔎 Visualizador General",
    "👥 Directorio de Catequizandos",
    "📋 Control de Asistencias",
    "💰 Tesorería",
    "📁 Secretaría",
]

PERMISOS_POR_ROL = {
    "administrador": TODOS_LOS_MODULOS + ["🏫 Grupos y Salones", "🔐 Accesos Temporales", "👤 Gestión de Usuarios", "💾 Respaldo y Restauración"],
    "admin": TODOS_LOS_MODULOS + ["🏫 Grupos y Salones", "🔐 Accesos Temporales", "👤 Gestión de Usuarios", "💾 Respaldo y Restauración"],
    "coordinador": TODOS_LOS_MODULOS + ["🏫 Grupos y Salones", "🔐 Accesos Temporales", "👤 Gestión de Usuarios", "💾 Respaldo y Restauración"],
    "vocal": ["📊 Resumen General", "🔎 Visualizador General", "👥 Directorio de Catequizandos", "📋 Control de Asistencias"],
    "tesorero": ["📊 Resumen General", "💰 Tesorería"],
    "tesorera": ["📊 Resumen General", "💰 Tesorería"],
    "secretario": ["📊 Resumen General", "🔎 Visualizador General", "👥 Directorio de Catequizandos", "📁 Secretaría"],
    "secretaria": ["📊 Resumen General", "🔎 Visualizador General", "👥 Directorio de Catequizandos", "📁 Secretaría"],
    "catequista": ["🔎 Visualizador General"],
}

if st.session_state["acceso_temporal"]:
    opciones_menu = TODOS_LOS_MODULOS
else:
    opciones_menu = PERMISOS_POR_ROL.get(rol_actual, ["📊 Resumen General"])

pagina = st.sidebar.radio("Navegación", opciones_menu)

if not es_admin:
    st.sidebar.divider()
    if st.session_state["acceso_temporal"]:
        st.sidebar.info("🔓 Acceso temporal activo")
    else:
        with st.sidebar.expander("🔑 ¿Tienes clave temporal?"):
            clave_ingresada = st.text_input("Código temporal", placeholder="Ej: TMP-A1B2C3")
            if st.button("Desbloquear módulos", use_container_width=True):
                try:
                    r = requests.post(
                        f"{API_URL}/api/v1/admin/validar-clave-temporal",
                        json={"codigo": clave_ingresada},
                        headers=_auth_headers(),
                        timeout=15
                    )
                    if r.status_code == 200:
                        st.session_state["acceso_temporal"] = True
                        st.rerun()
                    else:
                        st.error(r.json().get("detail", "Clave inválida."))
                except Exception as e:
                    st.error(f"Error de conexión: {e}")

if st.sidebar.button("🔄 Actualizar datos", use_container_width=True):
    st.cache_data.clear()
    st.rerun()

st.sidebar.divider()
if st.sidebar.button("🚪 Cerrar sesión", use_container_width=True):
    st.session_state["admin_logueado"] = False
    st.session_state["admin_info"] = ""
    st.session_state["admin_rol"] = ""
    st.session_state["access_token"] = ""
    st.session_state["acceso_temporal"] = False
    st.session_state.pop("anio_seleccionado", None)
    st.session_state.pop("anio_activo", None)
    st.cache_data.clear()
    st.rerun()

# =========================================================
# ENRUTADOR DE VISTAS
# =========================================================
RUTAS = {
    "📊 Resumen General": mostrar_resumen,
    "🔎 Visualizador General": mostrar_visualizador,
    "👥 Directorio de Catequizandos": mostrar_directorio,
    "📋 Control de Asistencias": mostrar_asistencias,
    "💰 Tesorería": mostrar_tesoreria,
    "📁 Secretaría": mostrar_secretaria,
    "🏫 Grupos y Salones": mostrar_grupos,
    "🔐 Accesos Temporales": mostrar_accesos_temporales,
    "👤 Gestión de Usuarios": mostrar_gestion_usuarios,
    "💾 Respaldo y Restauración": mostrar_respaldo,
}

RUTAS[pagina]()