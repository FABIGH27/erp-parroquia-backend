from io import BytesIO
import pandas as pd
import qrcode
import requests
import streamlit as st

st.set_page_config(
    page_title="Portal del Catequizando - Paz y Bien",
    page_icon="⛪",
    layout="centered",
)

from utils.api import API_URL
from utils.estilos import _img_b64, aplicar_estilo_franciscano

aplicar_estilo_franciscano()

# Ocultar sidebar en el portal de jóvenes
st.markdown(
    """
    <style>
    [data-testid="stSidebar"], [data-testid="collapsedControl"] { display: none !important; }
    </style>
    """,
    unsafe_allow_html=True,
)

if "ficha_joven" not in st.session_state:
    st.session_state["ficha_joven"] = None

# =========================================================
# PANTALLA 1: INGRESO SOLO CON DNI
# =========================================================
if not st.session_state["ficha_joven"]:
    b64_tau = _img_b64("assets/tau.jpg")
    if b64_tau:
        st.markdown(
            f"""
            <div style="text-align:center; padding:12px 0 8px 0;">
                <img src="{b64_tau}"
                    style="width:96px; height:96px; object-fit:cover; border-radius:50%;
                           border:2px solid #9C6644; background:#FFFFFF; padding:4px;" />
            </div>
            """,
            unsafe_allow_html=True,
        )

    st.markdown(
        "<h2 style='text-align:center; color:#2E2018; margin-bottom:4px;'>⛪ Portal del Catequizando</h2>"
        "<p style='text-align:center; color:#7A5C48; font-size:0.95rem;'>"
        "Consulta tus datos, asistencias, documentos y pagos ingresando tu DNI.</p>",
        unsafe_allow_html=True,
    )

    with st.form("form_portal_dni"):
        dni_in = st.text_input(
            "Número de DNI (8 dígitos)",
            max_chars=8,
            placeholder="Ej: 72810368",
        )
        btn_buscar = st.form_submit_button("Consultar mi ficha", type="primary", use_container_width=True)

        if btn_buscar:
            dni_limpio = dni_in.strip()
            if len(dni_limpio) != 8 or not dni_limpio.isdigit():
                st.warning("Por favor ingresa un DNI válido de 8 dígitos.")
            else:
                with st.spinner("Buscando tu ficha..."):
                    try:
                        r = requests.get(f"{API_URL}/api/v1/portal/consulta/{dni_limpio}", timeout=20)
                        if r.status_code == 200:
                            st.session_state["ficha_joven"] = r.json()
                            st.rerun()
                        else:
                            st.error(r.json().get("detail", "No se encontró el DNI."))
                    except Exception:
                        st.error("No se pudo conectar con el servidor. Intenta nuevamente en unos segundos.")

    st.stop()

# =========================================================
# PANTALLA 2: FICHA COMPLETA DEL JOVEN
# =========================================================
ficha = st.session_state["ficha_joven"]
datos = ficha.get("datos", {})
asistencias = ficha.get("asistencias", [])
pagos_resumen = ficha.get("pagos", {}).get("resumen", [])
pagos_historial = ficha.get("pagos", {}).get("historial", [])
documentos = ficha.get("documentos", [])
anio_ciclo = ficha.get("anio_ciclo", 2026)

# Encabezado con nombre y botón de salida
col_tit, col_salir = st.columns([4, 1.3])
with col_tit:
    st.markdown(
        f"<h2 style='margin:0; color:#2E2018;'>👋 {datos.get('Nombres', '')} {datos.get('Apellidos', '')}</h2>"
        f"<p style='margin:2px 0 0 0; color:#7A5C48;'>Promoción {anio_ciclo} • DNI: {datos.get('DNI', '-')}</p>",
        unsafe_allow_html=True,
    )
with col_salir:
    if st.button("🚪 Salir", use_container_width=True):
        st.session_state["ficha_joven"] = None
        st.rerun()

st.divider()

# Métricas rápidas superiores
tot_cat = sum(1 for a in asistencias if a.get("tipo") == "Catequesis")
tot_misas = sum(1 for a in asistencias if a.get("tipo") == "Misa")
tot_acts = sum(1 for a in asistencias if a.get("tipo") == "Actividad Parroquial")
deuda_total = sum(float(p.get("Debe (S/)", 0)) for p in pagos_resumen)

m1, m2, m3, m4 = st.columns(4)
m1.metric("Catequesis", tot_cat)
m2.metric("Misas", tot_misas)
m3.metric("Actividades", tot_acts)
m4.metric("Saldo Pendiente", f"S/ {deuda_total:.2f}")

# Pestañas de información
tab_datos, tab_asis, tab_docs, tab_pagos = st.tabs([
    "👤 Mis Datos y QR",
    "📋 Asistencias",
    "📁 Documentos",
    "💰 Pagos",
])

with tab_datos:
    c_info, c_qr = st.columns([2, 1.2])
    with c_info:
        st.write(f"**Colegio:** {datos.get('Colegio', 'Sin asignar')}")
        st.write(f"**Grupo:** {datos.get('Grupo', 'Sin asignar')}")
        st.write(f"**Salón:** {datos.get('Salón', 'Sin asignar')}")
        st.write(f"**Bautismo:** {datos.get('Bautismo', 'Bautizado')}")
        st.write(f"**Celular:** {datos.get('Celular Joven', '-')}")
        st.write(f"**Apoderado 1:** {datos.get('Apoderado 1', '-')}")
        if datos.get("Apoderado 2") and datos.get("Apoderado 2") != "-":
            st.write(f"**Apoderado 2:** {datos.get('Apoderado 2')}")

    with c_qr:
        qr_token = datos.get("QR Token", "")
        if qr_token:
            img_qr = qrcode.make(qr_token)
            buf = BytesIO()
            img_qr.save(buf, format="PNG")
            st.image(buf.getvalue(), caption=qr_token, use_container_width=True)

with tab_asis:
    if asistencias:
        df_asis = pd.DataFrame(asistencias).rename(columns={
            "tipo": "Tipo",
            "detalle": "Evento / Tema",
            "estado": "Estado",
            "fecha_hora": "Fecha y Hora",
        })
        st.dataframe(
            df_asis[["Tipo", "Evento / Tema", "Estado", "Fecha y Hora"]],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("Aún no tienes asistencias registradas.")

with tab_docs:
    if documentos:
        df_docs = pd.DataFrame(documentos)
        st.dataframe(
            df_docs[["Documento", "Obligatorio", "Estado", "Fecha Recepción"]],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("No hay documentos configurados para este ciclo.")

with tab_pagos:
    st.markdown("**Resumen por Concepto**")
    if pagos_resumen:
        st.dataframe(pd.DataFrame(pagos_resumen), use_container_width=True, hide_index=True)
    else:
        st.info("No hay conceptos de pago configurados.")

    st.markdown("**Historial de Pagos Realizados**")
    if pagos_historial:
        df_hist = pd.DataFrame(pagos_historial)
        st.dataframe(
            df_hist[["Concepto", "Boleta", "Monto (S/)", "Método", "Fecha y Hora"]],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("Aún no tienes pagos registrados.")