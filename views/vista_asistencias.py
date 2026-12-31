import pandas as pd
import streamlit as st
from utils.api import (
    ACTIVIDADES_PARROQUIALES,
    COLEGIOS_PARROQUIA,
    MISAS_ANUALES,
    TEMAS_CATEQUESIS,
    ahora_peru,
    api_delete,
    api_get,
    aviso_solo_lectura,
    es_anio_historico,
    extraer_error_api,
    puede_eliminar,
)
from utils.estilos import mostrar_encabezado_modulo, selector_con_buscador
from utils.reportes import mostrar_botones_exportacion


def _coincide_busqueda(row, query_lower: str) -> bool:
    return query_lower in " ".join(row.astype(str).str.lower().tolist())


def mostrar_asistencias():
    mostrar_encabezado_modulo(
        "Control de Asistencias",
        "Seguimiento de los temas, misas y actividades parroquiales",
        "assets/llama.jpg",
    )

    flash = st.session_state.pop("flash_asistencias", None)
    if flash:
        nivel, texto = flash
        if nivel == "success":
            st.success(texto)
        elif nivel == "warning":
            st.warning(texto)
        else:
            st.error(texto)

    solo_lectura_hist = es_anio_historico()
    if solo_lectura_hist:
        aviso_solo_lectura("Control de Asistencias")

    puede_del = puede_eliminar("asistencias") and not solo_lectura_hist

    rol_clave = (st.session_state.get("rol_clave") or "").strip().lower()
    rol_raw = (st.session_state.get("admin_rol") or "").strip().lower()
    es_admin = (
        rol_clave in {"administrador", "coordinador"}
        or rol_raw in {"administrador", "admin", "coordinador", "coordinadora"}
    )

    if es_admin:
        tab1, tab2, tab3, tab4 = st.tabs([
            "📖 Catequesis (26 Temas)",
            "⛪ Misas (30 Misas)",
            "🎉 Actividades Parroquiales",
            "🕵️ Auditoría de Escaneos",
        ])
    else:
        tab1, tab2, tab3 = st.tabs([
            "📖 Catequesis (26 Temas)",
            "⛪ Misas (30 Misas)",
            "🎉 Actividades Parroquiales",
        ])
        tab4 = None

    @st.fragment
    def mostrar_tabla_asistencias(tipo_filtro, etiqueta_detalle, opciones_detalle):
        nombre_slug = tipo_filtro.lower().replace(" ", "_")

        fd1, fd2, _ = st.columns([1.2, 1.2, 2])
        modo_fecha_tab = fd1.selectbox(
            "Filtrar por Fecha:",
            ["General", "Hoy", "Por fecha"],
            key=f"modo_fecha_{nombre_slug}",
        )
        params_api = {"tipo": tipo_filtro}
        if modo_fecha_tab == "Hoy":
            params_api["fecha"] = ahora_peru().strftime("%Y-%m-%d")
        elif modo_fecha_tab == "Por fecha":
            fecha_tab_sel = fd2.date_input(
                "Selecciona la fecha:",
                value=ahora_peru().date(),
                key=f"fecha_sel_{nombre_slug}",
            )
            params_api["fecha"] = fecha_tab_sel.strftime("%Y-%m-%d")

        registros = api_get("/api/v1/asistencias", params_api)
        if registros is not None:
            if registros:
                df = pd.DataFrame(registros)

                if "Actividad" in df.columns:
                    df = df.rename(columns={"Actividad": etiqueta_detalle})

                f1, f2, f3 = st.columns([2, 1.2, 1.2])
                busq_asis = f1.text_input(
                    "🔍 Buscar por DNI, nombre o fecha:",
                    key=f"busq_tabla_asis_{nombre_slug}",
                )
                filtro_det = f2.selectbox(
                    f"Filtrar por {etiqueta_detalle}:",
                    ["Todos"] + opciones_detalle,
                    key=f"filt_det_{nombre_slug}",
                )
                filtro_col = f3.selectbox(
                    "Filtrar por Colegio:",
                    ["Todos"] + COLEGIOS_PARROQUIA,
                    key=f"filt_col_{nombre_slug}",
                )

                df_filtrado = df.copy()
                if busq_asis.strip():
                    q = busq_asis.strip().lower()
                    df_filtrado = df_filtrado[
                        df_filtrado.apply(lambda row: _coincide_busqueda(row, q), axis=1)
                    ]
                if filtro_det != "Todos" and etiqueta_detalle in df_filtrado.columns:
                    df_filtrado = df_filtrado[df_filtrado[etiqueta_detalle] == filtro_det]
                if filtro_col != "Todos" and "Colegio" in df_filtrado.columns:
                    df_filtrado = df_filtrado[df_filtrado["Colegio"] == filtro_col]

                st.caption(f"Mostrando **{len(df_filtrado)}** de **{len(df)}** asistencias.")
                st.dataframe(df_filtrado, use_container_width=True, hide_index=True)
                mostrar_botones_exportacion(
                    df_filtrado,
                    f"asistencias_{nombre_slug}",
                    f"Asistencias - {tipo_filtro}",
                )

                if puede_del:
                    with st.expander("🗑️ Eliminar asistencia duplicada o errónea"):
                        opciones_asis = {
                            f"ID {r['ID']} - {r['Catequizando']} (DNI: {r['DNI']}) | {r.get('Actividad', '-')} | {r['Fecha y Hora']}": r["ID"]
                            for r in registros
                        }
                        id_asis_sel = selector_con_buscador(
                            "Asistencia a eliminar",
                            opciones_asis,
                            f"del_asis_{nombre_slug}",
                            placeholder="Buscar por DNI, nombre, ID o fecha...",
                        )
                        if id_asis_sel:
                            conf_del = st.checkbox(
                                "Confirmo que deseo eliminar esta asistencia.",
                                key=f"chk_del_asis_{nombre_slug}_{id_asis_sel}",
                            )
                            if conf_del and st.button(
                                "Eliminar Asistencia",
                                key=f"btn_del_asis_{nombre_slug}",
                            ):
                                r_del = api_delete(f"/api/v1/asistencias/{id_asis_sel}", timeout=15)
                                if r_del.status_code == 200:
                                    st.cache_data.clear()
                                    st.session_state["flash_asistencias"] = (
                                        "success",
                                        "Asistencia eliminada.",
                                    )
                                    st.rerun()
                                else:
                                    st.error(
                                        extraer_error_api(
                                            r_del,
                                            "No se pudo eliminar la asistencia.",
                                        )
                                    )
            else:
                st.info(f"No hay asistencias registradas en {tipo_filtro} para el filtro seleccionado.")
        else:
            st.error("Error al consultar las asistencias.")

    with tab1:
        mostrar_tabla_asistencias("Catequesis", "Tema", TEMAS_CATEQUESIS)
    with tab2:
        mostrar_tabla_asistencias("Misa", "Misa", MISAS_ANUALES)
    with tab3:
        mostrar_tabla_asistencias("Actividad Parroquial", "Actividad", ACTIVIDADES_PARROQUIALES)

    if tab4 is not None:
        with tab4:
            st.caption(
                "Registro completo de todos los escaneos (válidos, tardanzas, duplicados y bloqueados por colegio) agrupable por catequista."
            )

            h1, h2, _ = st.columns([1.2, 1.2, 1.6])
            modo_fecha_h = h1.selectbox("Fecha:", ["Hoy", "Por fecha", "Todas"], key="aud_modo_fecha")
            params_aud = {}
            if modo_fecha_h == "Hoy":
                params_aud["fecha"] = ahora_peru().strftime("%Y-%m-%d")
            elif modo_fecha_h == "Por fecha":
                f_aud = h2.date_input("Selecciona la fecha:", value=ahora_peru().date(), key="aud_fecha_sel")
                params_aud["fecha"] = f_aud.strftime("%Y-%m-%d")

            hist_data = api_get("/api/v1/admin/historial-escaneos", params_aud)
            if hist_data is not None:
                if hist_data:
                    df_h = pd.DataFrame(hist_data)

                    c_f1, c_f2, c_f3 = st.columns(3)
                    catequistas_unicos = ["Todos"] + sorted(df_h["Catequista"].unique().tolist())
                    resultados_unicos = ["Todos"] + sorted(df_h["Resultado"].unique().tolist())

                    f_cat_h = c_f1.selectbox("Filtrar por Catequista:", catequistas_unicos, key="aud_filt_cat")
                    f_res_h = c_f2.selectbox("Filtrar por Resultado:", resultados_unicos, key="aud_filt_res")
                    busq_h = c_f3.text_input("🔍 Buscar DNI, nombre o código:", key="aud_busq")

                    df_hf = df_h.copy()
                    if f_cat_h != "Todos":
                        df_hf = df_hf[df_hf["Catequista"] == f_cat_h]
                    if f_res_h != "Todos":
                        df_hf = df_hf[df_hf["Resultado"] == f_res_h]
                    if busq_h.strip():
                        q = busq_h.strip().lower()
                        df_hf = df_hf[df_hf.apply(lambda r: _coincide_busqueda(r, q), axis=1)]

                    st.caption(f"Mostrando **{len(df_hf)}** de **{len(df_h)}** eventos auditados.")
                    st.dataframe(df_hf, use_container_width=True, hide_index=True)
                    mostrar_botones_exportacion(
                        df_hf,
                        "auditoria_escaneos",
                        "Auditoria de Escaneos por Catequista",
                    )
                else:
                    st.info("No hay escaneos auditados para el filtro seleccionado.")
            else:
                st.error("Error al consultar la auditoría de escaneos.")