import pandas as pd
import streamlit as st
from utils.api import (
    api_delete,
    api_get,
    api_get_raw,
    api_post,
    aviso_solo_lectura,
    es_anio_historico,
    extraer_error_api,
    puede_eliminar,
    puede_escribir,
)
from utils.estilos import mostrar_encabezado_modulo, selector_con_buscador
from utils.reportes import mostrar_botones_exportacion


def mostrar_secretaria():
    mostrar_encabezado_modulo(
        "Módulo de Secretaría",
        "Control de expedientes y documentos requisito",
        "assets/corazon.jpg",
    )

    solo_lectura_hist = es_anio_historico()
    if solo_lectura_hist:
        aviso_solo_lectura("Secretaría")

    puede_ed = puede_escribir("secretaria") and not solo_lectura_hist
    puede_del = puede_eliminar("secretaria") and not solo_lectura_hist

    tab_exp, tab_docs = st.tabs(["📋 Control de Expedientes", "⚙️ Catálogo de Documentos Requisito"])

    lista_docs = api_get("/api/v1/secretaria/documentos") or []

    with tab_docs:
        st.subheader("Catálogo Anual de Documentos Requisito")
        if puede_ed:
            with st.form("form_nuevo_doc", clear_on_submit=True):
                c1, c2 = st.columns([3, 1])
                nombre_doc = c1.text_input("Nombre del Documento", placeholder="Ej: Partida de Bautismo, Copia de DNI")
                es_obligatorio = c2.checkbox("Obligatorio", value=True)
                btn_crear_doc = st.form_submit_button("Agregar Documento", type="primary")

                if btn_crear_doc:
                    if not nombre_doc.strip():
                        st.warning("Ingresa el nombre del documento.")
                    else:
                        r = api_post(
                            "/api/v1/secretaria/documentos",
                            json={"nombre_doc": nombre_doc.strip(), "es_obligatorio": es_obligatorio},
                            timeout=15,
                        )
                        if r.status_code in [200, 201]:
                            st.cache_data.clear()
                            st.success("Documento agregado al catálogo.")
                            st.rerun()
                        else:
                            st.error(f"Error ({r.status_code}): {extraer_error_api(r)}")

        if lista_docs:
            st.dataframe(pd.DataFrame(lista_docs), use_container_width=True, hide_index=True)
            if puede_del:
                with st.expander("🗑️ Eliminar Documento del Catálogo"):
                    opciones_del_doc = {f"{d['nombre_doc']} (ID: {d['id_doc']})": d["id_doc"] for d in lista_docs}
                    id_doc_sel = selector_con_buscador(
                        "Documento a eliminar",
                        opciones_del_doc,
                        "del_doc",
                        placeholder="Buscar documento...",
                    )
                    if id_doc_sel and st.button("Eliminar Documento", key="btn_del_doc"):
                        r_del = api_delete(f"/api/v1/secretaria/documentos/{id_doc_sel}", timeout=15)
                        if r_del.status_code == 200:
                            st.cache_data.clear()
                            st.success("Documento eliminado del catálogo.")
                            st.rerun()
                        else:
                            st.error(extraer_error_api(r_del, "No se pudo eliminar el documento."))
        else:
            st.info("Aún no hay documentos requisito registrados para este año.")

    with tab_exp:
        lista_jovenes = api_get("/api/v1/catequizandos") or []

        if puede_ed:
            with st.expander("📝 Registrar / Actualizar Documento de Catequizando", expanded=True):
                if lista_jovenes and lista_docs:
                    with st.form("form_expediente", clear_on_submit=True):
                        opciones_j = {
                            f"{j['Nombres']} {j['Apellidos']} (DNI: {j['DNI']})": j["DNI"]
                            for j in lista_jovenes
                        }
                        opciones_d = {d["nombre_doc"]: d["id_doc"] for d in lista_docs}

                        c1, c2, c3 = st.columns(3)
                        alumno_sel = c1.selectbox("Catequizando", list(opciones_j.keys()))
                        doc_sel = c2.selectbox("Documento Requisito", list(opciones_d.keys()))
                        estado_exp = c3.selectbox("Estado", ["Entregado", "Pendiente", "Observado"])
                        btn_exp = st.form_submit_button("Guardar Estado", type="primary")

                        if btn_exp:
                            resp_e = api_post(
                                "/api/v1/secretaria/expedientes",
                                json={
                                    "dni_catequizando": opciones_j[alumno_sel],
                                    "id_doc": opciones_d[doc_sel],
                                    "estado": estado_exp,
                                    "id_usuario": st.session_state.get("admin_id", 1),
                                },
                                timeout=15,
                            )
                            if resp_e.status_code in [200, 201]:
                                st.cache_data.clear()
                                st.success("Expediente actualizado correctamente.")
                                st.rerun()
                            else:
                                st.error(f"Error ({resp_e.status_code}): {extraer_error_api(resp_e)}")
                else:
                    st.warning("Necesitas tener al menos un catequizando y un documento en el catálogo.")

        st.subheader("Consultar Expediente por Catequizando")
        if lista_jovenes:
            opciones_consulta = {
                f"{j['Nombres']} {j['Apellidos']} (DNI: {j['DNI']})": j
                for j in lista_jovenes
            }
            cat_consulta = selector_con_buscador("Catequizando a consultar", opciones_consulta, "consulta_exp")

            if cat_consulta:
                dni_consulta = cat_consulta["DNI"]
                nombre_consulta = f"{cat_consulta['Nombres']} {cat_consulta['Apellidos']}"
                params_exp = {}
                if st.session_state.get("anio_seleccionado") is not None:
                    params_exp["anio"] = st.session_state["anio_seleccionado"]

                resp_exp = api_get_raw(
                    f"/api/v1/secretaria/expedientes/{dni_consulta}",
                    params=params_exp or None,
                    timeout=15,
                )
                if resp_exp.status_code == 200:
                    docs_alumno = resp_exp.json().get("documentos", [])
                    if docs_alumno:
                        df_exp = pd.DataFrame(docs_alumno)
                        st.dataframe(df_exp, use_container_width=True, hide_index=True)
                        mostrar_botones_exportacion(
                            df_exp,
                            f"expediente_{dni_consulta}",
                            f"Expediente - {nombre_consulta}",
                        )

                        if puede_del:
                            with st.expander("🗑️ Eliminar Registro de Expediente"):
                                opciones_del_exp = {
                                    f"ID {d['id_exp']} - {d['documento']} ({d['estado']})": d["id_exp"]
                                    for d in docs_alumno
                                    if "id_exp" in d
                                }
                                if opciones_del_exp:
                                    id_exp_sel = selector_con_buscador(
                                        "Registro de expediente a eliminar",
                                        opciones_del_exp,
                                        "del_exp",
                                    )
                                    if id_exp_sel and st.button("Eliminar Registro", key="btn_del_exp"):
                                        r_del = api_delete(
                                            f"/api/v1/secretaria/expedientes/{id_exp_sel}",
                                            timeout=15,
                                        )
                                        if r_del.status_code == 200:
                                            st.cache_data.clear()
                                            st.success("Registro de expediente eliminado.")
                                            st.rerun()
                                        else:
                                            st.error(
                                                f"No se pudo eliminar ({r_del.status_code}): "
                                                f"{extraer_error_api(r_del)}"
                                            )
                    else:
                        st.info("Este catequizando aún no tiene documentos registrados.")
                else:
                    st.error(
                        f"No se pudo consultar el expediente ({resp_exp.status_code}): "
                        f"{extraer_error_api(resp_exp)}"
                    )
        else:
            st.info("Aún no hay catequizandos registrados.")