import pandas as pd
import streamlit as st
from utils.adjuntos import etiqueta_adjunto, mostrar_visor_adjunto_r2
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
    st.caption("Consulta en un solo lugar los datos personales, foto de perfil, asistencias detalladas y secciones habilitadas para tu rol.")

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
        st.error(extraer_error_api(r_ficha, "No se pudo cargar la ficha."))
        return

    ficha = r_ficha.json()
    datos = ficha["datos"]
    asistencias = ficha["asistencias"]
    pagos_resumen = ficha["pagos"]["resumen"] if ver_tesoreria else []
    pagos_historial = ficha["pagos"]["historial"] if ver_tesoreria else []
    documentos = ficha["documentos"] if ver_secretaria else []

    st.divider()
    col_foto, col_cab = st.columns([1, 4.2])
    with col_foto:
        if datos.get("tiene_foto"):
            try:
                r_ft = api_get_raw(f"/api/v1/catequizandos/{id_mostrar}/foto", timeout=15)
                if r_ft.status_code == 200:
                    st.image(r_ft.content, width=130)
                else:
                    st.caption("Foto no disponible")
            except Exception:
                st.caption("Foto no disponible")
        else:
            st.markdown(
                "<div style='width:110px; height:110px; border-radius:16px; border:2px dashed #D4A373; "
                "display:flex; align-items:center; justify-content:center; color:#7A5C48; font-size:0.85rem; "
                "text-align:center; background:#FAF6F0;'>Sin foto<br>de perfil</div>",
                unsafe_allow_html=True,
            )

    with col_cab:
        st.subheader(f"👤 {datos['Nombres']} {datos['Apellidos']}")
        pin_lbl = "Activo" if datos.get("tiene_pin") else "Sin activar"
        foto_usados = int(datos.get("foto_cambios_app") or 0)
        foto_max = int(datos.get("foto_cambios_max") or 2)
        foto_rest = (
            int(datos.get("foto_cambios_restantes"))
            if datos.get("foto_cambios_restantes") is not None
            else max(0, foto_max - foto_usados)
        )
        if datos.get("foto_bloqueada"):
            foto_est_lbl = "Bloqueada por oficina"
        elif foto_rest <= 0:
            foto_est_lbl = "Sin cupo (autorizar en oficina)"
        else:
            foto_est_lbl = "Habilitada"
        st.caption(
            f"PIN App Portal: **{pin_lbl}** • Foto desde App: **{foto_est_lbl}** "
            f"(subidas usadas: **{foto_usados} / {foto_max}**)"
        )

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
                df_ph["Comprobante"] = [etiqueta_adjunto(p) for p in pagos_historial]
                cols_ocultar = {"tiene_archivo", "archivo_nombre", "archivo_mime", "archivo_tamano"}
                df_ph_ver = df_ph[[c for c in df_ph.columns if c not in cols_ocultar]]

                st.dataframe(df_ph_ver, use_container_width=True, hide_index=True)
                mostrar_botones_exportacion(
                    df_ph_ver,
                    f"pagos_{datos['DNI']}",
                    f"Pagos - {datos['Nombres']} {datos['Apellidos']}",
                )

                pagos_con_arch = [p for p in pagos_historial if p.get("tiene_archivo")]
                if pagos_con_arch:
                    r2_tes = api_get("/api/v1/tesoreria/r2/estado")
                    r2_tes_ok = bool((r2_tes or {}).get("configurado", False))

                    st.markdown("**📎 Ver comprobante digital**")
                    if not r2_tes_ok:
                        st.caption("☁️ Almacenamiento R2 no disponible o sin configurar en el servidor.")
                    opc_p_vis = {
                        f"ID {p['ID']} - {p['Concepto']} | Boleta: {p['Boleta']} ({p['Fecha y Hora']})": p
                        for p in pagos_con_arch
                    }
                    lbl_p_vis = st.selectbox(
                        "Selecciona el pago con comprobante:",
                        list(opc_p_vis.keys()),
                        key=f"vis_sel_pago_{datos['ID']}",
                    )
                    p_sel = opc_p_vis[lbl_p_vis]
                    mostrar_visor_adjunto_r2(
                        tipo_recurso="pago",
                        id_registro=p_sel["ID"],
                        meta_archivo=p_sel,
                        r2_ok=r2_tes_ok,
                        puede_ed=False,
                        puede_del=False,
                        key_prefix="vis",
                    )
            else:
                st.info("Este catequizando aún no tiene pagos registrados.")

    if "docs" in mapa_tabs_vis:
        with mapa_tabs_vis["docs"]:
            if documentos:
                df_d = pd.DataFrame(documentos)
                df_d["Archivo Digital"] = [etiqueta_adjunto(d) for d in documentos]
                cols_ocultar = {"id_exp", "tiene_archivo", "archivo_nombre", "archivo_mime", "archivo_tamano"}
                df_d_ver = df_d[[c for c in df_d.columns if c not in cols_ocultar]]

                st.dataframe(df_d_ver, use_container_width=True, hide_index=True)
                mostrar_botones_exportacion(
                    df_d_ver,
                    f"documentos_{datos['DNI']}",
                    f"Documentos - {datos['Nombres']} {datos['Apellidos']}",
                )

                docs_con_arch = [
                    d for d in documentos
                    if d.get("tiene_archivo") and d.get("id_exp") is not None
                ]
                if docs_con_arch:
                    r2_sec = api_get("/api/v1/secretaria/r2/estado")
                    r2_sec_ok = bool((r2_sec or {}).get("configurado", False))

                    st.markdown("**📎 Ver archivo digital del expediente**")
                    if not r2_sec_ok:
                        st.caption("☁️ Almacenamiento R2 no disponible o sin configurar en el servidor.")
                    opc_d_vis = {
                        f"{d['Documento']} ({d['Estado']})": d
                        for d in docs_con_arch
                    }
                    lbl_d_vis = st.selectbox(
                        "Selecciona el documento con archivo:",
                        list(opc_d_vis.keys()),
                        key=f"vis_sel_doc_{datos['ID']}",
                    )
                    d_sel = opc_d_vis[lbl_d_vis]
                    mostrar_visor_adjunto_r2(
                        tipo_recurso="expediente",
                        id_registro=d_sel["id_exp"],
                        meta_archivo=d_sel,
                        r2_ok=r2_sec_ok,
                        puede_ed=False,
                        puede_del=False,
                        key_prefix="vis",
                    )
            else:
                st.info("No hay documentos requisito configurados.")