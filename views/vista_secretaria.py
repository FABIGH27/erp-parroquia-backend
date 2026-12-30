import pandas as pd
import streamlit as st
from utils.api import (
    API_URL,
    api_delete,
    api_get,
    api_get_raw,
    api_post,
    auth_headers,
    aviso_solo_lectura,
    es_anio_historico,
    extraer_error_api,
    get_http_session,
    puede_eliminar,
    puede_escribir,
)
from utils.estilos import mostrar_encabezado_modulo, selector_con_buscador
from utils.reportes import mostrar_botones_exportacion


def _formatear_tamano(num_bytes) -> str:
    if not num_bytes:
        return "-"
    kb = float(num_bytes) / 1024.0
    if kb < 1024:
        return f"{kb:.1f} KB"
    return f"{kb / 1024.0:.2f} MB"


def mostrar_secretaria():
    mostrar_encabezado_modulo(
        "Módulo de Secretaría",
        "Control de expedientes, documentos requisito y archivo digital privado",
        "assets/corazon.jpg",
    )

    solo_lectura_hist = es_anio_historico()
    if solo_lectura_hist:
        aviso_solo_lectura("Secretaría")

    puede_ed = puede_escribir("secretaria") and not solo_lectura_hist
    puede_del = puede_eliminar("secretaria") and not solo_lectura_hist

    r2_estado = api_get("/api/v1/secretaria/r2/estado")
    r2_ok = bool((r2_estado or {}).get("configurado", False))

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
        if r2_estado is not None and not r2_ok:
            st.warning(
                "☁️ El almacenamiento privado **Cloudflare R2** aún no tiene sus variables cargadas en Render "
                "(`R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET_NAME`). "
                "Puedes registrar estados normalmente; la subida de fotos/PDF se habilitará al cargarlas."
            )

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

        st.subheader("Consultar Expediente y Archivo Digital por Catequizando")
        if not lista_jovenes:
            st.info("Aún no hay catequizandos registrados.")
            return

        opciones_consulta = {
            f"{j['Nombres']} {j['Apellidos']} (DNI: {j['DNI']})": j
            for j in lista_jovenes
        }
        cat_consulta = selector_con_buscador("Catequizando a consultar", opciones_consulta, "consulta_exp")
        if not cat_consulta:
            return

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
        if resp_exp.status_code != 200:
            st.error(
                f"No se pudo consultar el expediente ({resp_exp.status_code}): "
                f"{extraer_error_api(resp_exp)}"
            )
            return

        docs_alumno = resp_exp.json().get("documentos", [])
        if not docs_alumno:
            st.info("Este catequizando aún no tiene documentos registrados. Regístralo primero arriba para poder adjuntar su PDF o foto.")
            return

        filas_tabla = []
        for d in docs_alumno:
            if d.get("tiene_archivo"):
                arch_txt = f"📎 {d.get('archivo_nombre') or 'archivo'} ({_formatear_tamano(d.get('archivo_tamano'))})"
            else:
                arch_txt = "Sin adjunto"
            filas_tabla.append({
                "id_exp": d["id_exp"],
                "Documento": d["documento"],
                "Obligatorio": "Sí" if d.get("obligatorio") else "No",
                "Estado": d["estado"],
                "Archivo Digital": arch_txt,
                "Fecha Recepción": d.get("fecha_recepcion", "-"),
                "Registrado por": d.get("registrado_por", "-"),
            })

        df_exp = pd.DataFrame(filas_tabla)
        st.dataframe(df_exp, use_container_width=True, hide_index=True)
        mostrar_botones_exportacion(
            df_exp,
            f"expediente_{dni_consulta}",
            f"Expediente - {nombre_consulta}",
        )

        # --- GESTIÓN DE ARCHIVOS PRIVADOS (CLOUDFLARE R2) ---
        st.divider()
        st.subheader("📎 Archivo Digital Privado (Cloudflare R2)")
        opciones_arch = {
            f"{d['documento']} ({d['estado']}) — {'Con archivo' if d.get('tiene_archivo') else 'Sin adjunto'}": d
            for d in docs_alumno
        }
        doc_arch_lbl = st.selectbox(
            "Selecciona el documento:",
            list(opciones_arch.keys()),
            key=f"sel_arch_{dni_consulta}",
        )
        doc_arch = opciones_arch[doc_arch_lbl]
        id_exp_arch = doc_arch["id_exp"]

        if doc_arch.get("tiene_archivo"):
            st.caption(
                f"Archivo actual: **{doc_arch.get('archivo_nombre') or 'documento'}** • "
                f"{_formatear_tamano(doc_arch.get('archivo_tamano'))} • `{doc_arch.get('archivo_mime') or '-'}`"
            )
            c_v1, c_v2, c_v3 = st.columns([1.4, 1.4, 1.2])
            forzar_dl = c_v1.checkbox(
                "Forzar descarga",
                value=False,
                key=f"chk_dl_r2_{id_exp_arch}",
            )
            if c_v2.button(
                "🔗 Generar enlace temporal",
                type="primary",
                key=f"btn_url_r2_{id_exp_arch}",
                disabled=not r2_ok,
            ):
                r_url = api_get_raw(
                    f"/api/v1/secretaria/expedientes/{id_exp_arch}/archivo-url",
                    params={"descargar": str(forzar_dl).lower()},
                    timeout=15,
                )
                if r_url.status_code == 200:
                    data_url = r_url.json()
                    data_url["id_exp"] = id_exp_arch
                    st.session_state["r2_link_activo"] = data_url
                else:
                    st.error(
                        f"No se pudo generar el enlace ({r_url.status_code}): "
                        f"{extraer_error_api(r_url)}"
                    )

            if puede_del and c_v3.button(
                "🗑️ Quitar solo archivo",
                key=f"btn_del_arch_r2_{id_exp_arch}",
            ):
                r_da = api_delete(
                    f"/api/v1/secretaria/expedientes/{id_exp_arch}/archivo",
                    timeout=20,
                )
                if r_da.status_code == 200:
                    st.session_state.pop("r2_link_activo", None)
                    st.cache_data.clear()
                    st.success("Archivo digital eliminado.")
                    st.rerun()
                else:
                    st.error(f"Error ({r_da.status_code}): {extraer_error_api(r_da)}")

            link_activo = st.session_state.get("r2_link_activo")
            if link_activo and link_activo.get("id_exp") == id_exp_arch:
                mins = max(1, int(link_activo.get("expira_en_seg", 600)) // 60)
                st.link_button(
                    f"📄 Abrir / Descargar: {link_activo.get('archivo_nombre', 'documento')}",
                    link_activo["url"],
                    use_container_width=True,
                )
                st.caption(
                    f"🔒 Enlace privado temporal (vigente ~{mins} min). "
                    "Por privacidad, no lo compartas fuera de Secretaría."
                )

        if puede_ed and r2_ok:
            st.markdown("**Subir o reemplazar foto / PDF (máx. 5 MB)**")
            archivo_up = st.file_uploader(
                "Formatos permitidos: PDF, JPG, PNG o WEBP",
                type=["pdf", "jpg", "jpeg", "png", "webp"],
                key=f"r2_up_{id_exp_arch}",
            )
            marcar_ent = st.checkbox(
                "Marcar documento como 'Entregado' al subir",
                value=(doc_arch.get("estado") != "Entregado"),
                key=f"r2_mark_ent_{id_exp_arch}",
            )
            if archivo_up is not None and st.button(
                "☁️ Subir archivo privado",
                type="primary",
                key=f"btn_subir_r2_{id_exp_arch}",
            ):
                with st.spinner("Subiendo documento a Cloudflare R2..."):
                    r_up = get_http_session().post(
                        f"{API_URL}/api/v1/secretaria/expedientes/{id_exp_arch}/archivo",
                        files={
                            "archivo": (
                                archivo_up.name,
                                archivo_up.getvalue(),
                                archivo_up.type or "application/octet-stream",
                            )
                        },
                        data={"marcar_entregado": str(marcar_ent).lower()},
                        headers=auth_headers(),
                        timeout=60,
                    )
                if r_up.status_code == 200:
                    st.session_state.pop("r2_link_activo", None)
                    st.cache_data.clear()
                    st.success("Archivo subido y vinculado correctamente.")
                    st.rerun()
                else:
                    st.error(f"Error al subir ({r_up.status_code}): {extraer_error_api(r_up)}")

        if puede_del:
            st.divider()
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
                            st.session_state.pop("r2_link_activo", None)
                            st.cache_data.clear()
                            st.success("Registro de expediente eliminado.")
                            st.rerun()
                        else:
                            st.error(
                                f"No se pudo eliminar ({r_del.status_code}): "
                                f"{extraer_error_api(r_del)}"
                            )