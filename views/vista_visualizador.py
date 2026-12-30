import pandas as pd
import streamlit as st
from utils.api import (
    ACTIVIDADES_PARROQUIALES,
    MISAS_ANUALES,
    TEMAS_CATEQUESIS,
    api_get,
    api_get_raw,
    extraer_error_api,
    puede_leer,
)
from utils.estilos import mostrar_encabezado_modulo, selector_con_buscador
from utils.reportes import mostrar_botones_exportacion


def mostrar_visualizador():
    anio_sel = st.session_state.get("anio_seleccionado", st.session_state.get("anio_activo", 2026))
    ver_tesoreria = puede_leer("tesoreria")
    ver_secretaria = puede_leer("secretaria")

    mostrar_encabezado_modulo(
        "Visualizador General",
        f"Ficha integral de la promoción {anio_sel}",
        "assets/custodia.jpg",
    )
    st.caption("Consulta en un solo lugar los datos personales, asistencias detalladas y secciones habilitadas para tu rol.")

    lista_j = api_get("/api/v1/catequizandos") or []

    if not lista_j:
        st.info("No hay catequizandos registrados aún en esta promoción.")
        st.session_state.pop("ficha_id_actual", None)
        return

    ids_validos = {j["ID"] for j in lista_j}
    if st.session_state.get("ficha_id_actual") not in ids_validos:
        st.session_state.pop("ficha_id_actual", None)

    opciones_vis = {
        f"{j['DNI']} - {j['Nombres']} {j['Apellidos']} ({j.get('Colegio', 'Sin asignar')})": j["ID"]
        for j in lista_j
    }
    id_seleccionado = selector_con_buscador(
        "Catequizando",
        opciones_vis,
        "vis_general",
        placeholder="Buscar por DNI, nombre, apellido o colegio...",
    )

    if st.button("🔎 Buscar Ficha", type="primary", key="btn_buscar_ficha"):
        if id_seleccionado:
            st.session_state["ficha_id_actual"] = id_seleccionado

    id_mostrar = st.session_state.get("ficha_id_actual")
    if not id_mostrar:
        return

    with st.spinner("Cargando ficha integral..."):
        r_ficha = api_get_raw(f"/api/v1/catequizandos/{id_mostrar}/ficha-completa", timeout=15)

    if r_ficha.status_code != 200:
        st.error(f"No se pudo cargar la ficha ({r_ficha.status_code}): {extraer_error_api(r_ficha)}")
        return

    ficha = r_ficha.json()
    datos = ficha["datos"]
    asistencias = ficha["asistencias"]
    pagos_resumen = ficha["pagos"]["resumen"] if ver_tesoreria else []
    pagos_historial = ficha["pagos"]["historial"] if ver_tesoreria else []
    documentos = ficha["documentos"] if ver_secretaria else []

    st.divider()
    st.subheader(f"👤 {datos['Nombres']} {datos['Apellidos']}")

    d1, d2, d3, d4 = st.columns(4)
    d1.markdown(f"**DNI:** {datos['DNI']}\n\n**QR Token:** `{datos['QR Token']}`")
    d2.markdown(
        f"**Colegio:** {datos['Colegio']}\n\n"
        f"**Grupo / Salón:** {datos.get('Grupo', 'Sin asignar')} | {datos.get('Salón', 'Sin asignar')}\n\n"
        f"**Bautismo:** {datos['Bautismo']}"
    )
    d3.markdown(f"**Celular Joven:** {datos['Celular Joven']}")
    d4.markdown(f"**Apoderado 1:** {datos['Apoderado 1']}\n\n**Apoderado 2:** {datos['Apoderado 2']}")

    mapa_cat = {a["detalle"]: a for a in asistencias if a["tipo"] == "Catequesis"}
    mapa_misa = {a["detalle"]: a for a in asistencias if a["tipo"] == "Misa"}
    mapa_act = {a["detalle"]: a for a in asistencias if a["tipo"] == "Actividad Parroquial"}

    def construir_tabla_control(lista_items, mapa_reg, nombre_col):
        filas = []
        for item in lista_items:
            reg = mapa_reg.get(item)
            if reg:
                icono = "⏰ Tardanza" if reg["estado"] == "Tardanza" else "✅ Presente"
                filas.append({
                    nombre_col: item,
                    "Estado": icono,
                    "Fecha y Hora": reg["fecha_hora"],
                    "Método": reg["metodo"],
                    "Registrado por": reg["registrado_por"],
                })
            else:
                filas.append({
                    nombre_col: item,
                    "Estado": "❌ Falta",
                    "Fecha y Hora": "-",
                    "Método": "-",
                    "Registrado por": "-",
                })
        return pd.DataFrame(filas)

    df_temas = construir_tabla_control(TEMAS_CATEQUESIS, mapa_cat, "Tema")
    df_misas = construir_tabla_control(MISAS_ANUALES, mapa_misa, "Misa")
    df_acts = construir_tabla_control(ACTIVIDADES_PARROQUIALES, mapa_act, "Actividad")

    st.divider()
    asist_cat = sum(1 for t in TEMAS_CATEQUESIS if t in mapa_cat)
    asist_misa = sum(1 for m in MISAS_ANUALES if m in mapa_misa)
    asist_act = sum(1 for a in ACTIVIDADES_PARROQUIALES if a in mapa_act)

    kpi_cols = st.columns(3 + int(ver_tesoreria) + int(ver_secretaria))
    kpi_cols[0].metric("📖 Catequesis", f"{asist_cat} / {len(TEMAS_CATEQUESIS)}")
    kpi_cols[1].metric("⛪ Misas", f"{asist_misa} / {len(MISAS_ANUALES)}")
    kpi_cols[2].metric("🎉 Actividades", f"{asist_act} / {len(ACTIVIDADES_PARROQUIALES)}")
    idx_k = 3
    if ver_tesoreria:
        deuda_total = sum(p["Debe (S/)"] for p in pagos_resumen)
        kpi_cols[idx_k].metric("💸 Deuda Total", f"S/ {deuda_total:.2f}")
        idx_k += 1
    if ver_secretaria:
        docs_ok = sum(1 for d in documentos if d["Estado"] == "Entregado")
        kpi_cols[idx_k].metric("📁 Documentos", f"{docs_ok} / {len(documentos)}")

    tabs_vis_cfg = [
        ("cat", "📖 Catequesis (Tema por Tema)"),
        ("misa", "⛪ Misas (Misa por Misa)"),
        ("act", "🎉 Actividades"),
    ]
    if ver_tesoreria:
        tabs_vis_cfg.append(("pagos", "💰 Pagos"))
    if ver_secretaria:
        tabs_vis_cfg.append(("docs", "📁 Documentos"))

    tabs_vis_ui = st.tabs([lbl for _, lbl in tabs_vis_cfg])
    mapa_tabs_vis = {clave: tab for (clave, _), tab in zip(tabs_vis_cfg, tabs_vis_ui)}

    with mapa_tabs_vis["cat"]:
        st.dataframe(df_temas, use_container_width=True, hide_index=True)
        mostrar_botones_exportacion(
            df_temas,
            f"catequesis_{datos['DNI']}",
            f"Catequesis - {datos['Nombres']} {datos['Apellidos']}",
        )

    with mapa_tabs_vis["misa"]:
        st.dataframe(df_misas, use_container_width=True, hide_index=True)
        mostrar_botones_exportacion(
            df_misas,
            f"misas_{datos['DNI']}",
            f"Misas - {datos['Nombres']} {datos['Apellidos']}",
        )

    with mapa_tabs_vis["act"]:
        st.dataframe(df_acts, use_container_width=True, hide_index=True)
        mostrar_botones_exportacion(
            df_acts,
            f"actividades_{datos['DNI']}",
            f"Actividades - {datos['Nombres']} {datos['Apellidos']}",
        )

    if "pagos" in mapa_tabs_vis:
        with mapa_tabs_vis["pagos"]:
            st.markdown("**Resumen por Concepto**")
            if pagos_resumen:
                st.dataframe(pd.DataFrame(pagos_resumen), use_container_width=True, hide_index=True)
            else:
                st.info("No hay conceptos de pago configurados.")

            st.markdown("**Historial de Pagos Realizados**")
            if pagos_historial:
                df_ph = pd.DataFrame(pagos_historial)
                st.dataframe(df_ph, use_container_width=True, hide_index=True)
                mostrar_botones_exportacion(
                    df_ph,
                    f"pagos_{datos['DNI']}",
                    f"Pagos - {datos['Nombres']} {datos['Apellidos']}",
                )
            else:
                st.info("Este catequizando aún no tiene pagos registrados.")

    if "docs" in mapa_tabs_vis:
        with mapa_tabs_vis["docs"]:
            if documentos:
                df_d = pd.DataFrame(documentos)
                st.dataframe(df_d, use_container_width=True, hide_index=True)
                mostrar_botones_exportacion(
                    df_d,
                    f"documentos_{datos['DNI']}",
                    f"Documentos - {datos['Nombres']} {datos['Apellidos']}",
                )
            else:
                st.info("No hay documentos requisito configurados.")