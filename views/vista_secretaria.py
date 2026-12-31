import pandas as pd
import streamlit as st
from utils.adjuntos import (
    etiqueta_adjunto,
    mostrar_barra_cuota_r2,
    mostrar_visor_adjunto_r2,
)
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


def mostrar_secretaria():
    mostrar_encabezado_modulo(
        "Módulo de Secretaría",
        "Control de expedientes, documentos requisito y archivo digital privado",
        "assets/corazon.jpg",
    )

    flash = st.session_state.pop("flash_secretaria", None)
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
        aviso_solo_lectura("Secretaría")

    puede_ed = puede_escribir("secretaria") and not solo_lectura_hist
    puede_del = puede_eliminar("secretaria") and not solo_lectura_hist

    r2_estado = api_get("/api/v1/secretaria/r2/estado")
    r2_ok = bool((r2_estado or {}).get("configurado", False))
    r2_bloqueado = bool((r2_estado or {}).get("bloqueado", False))

    tab_exp, tab_docs = st.tabs(["📋 Control de Expedientes", "⚙️ Catálogo de Documentos Requisito"])

    lista_docs = api_get("/api/v1/secretaria/documentos") or []

    with tab_docs:
        st.subheader("Catálogo Anual de Documentos Requisito")
        if puede_ed:
            with st.form("form_nuevo_doc", clear_on_submit=False):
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
                            st.session_state["flash_secretaria"] = ("success", "Documento agregado al catálogo.")
                            st.rerun()
                        else:
                            st.error(extraer_error_api(r, "No se pudo agregar el documento."))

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
                            st.session_state["flash_secretaria"] = ("success", "Documento eliminado del catálogo.")
                            st.rerun()
                        else:
                            st.error(extraer_error_api(r_del, "No se pudo eliminar el documento."))
        else:
            st.info("Aún no hay documentos requisito registrados para este año.")

    with tab_exp:
        mostrar_barra_cuota_r2(r2_estado)

        lista_jovenes = api_get("/api/v1/catequizandos") or []

        if puede_ed:
            with st.expander("📝 Registrar / Actualizar Documento de Catequizando", expanded=True):
                if lista_jovenes and lista_docs:
                    opciones_j = {
                        f"{j['DNI']} - {j['Nombres']} {j['Apellidos']}": j["DNI"]
                        for j in lista_jovenes
                    }
                    dni_exp_sel = selector_con_buscador(
                        "Catequizando",
                        opciones_j,
                        "exp_cat",
                        placeholder="Escribe el DNI o nombre del catequizando...",
                    )

                    with st.form("form_expediente", clear_on_submit=False):
                        opciones_d = {d["nombre_doc"]: d["id_doc"] for d in lista_docs}

                        c1, c2 = st.columns(2)
                        doc_sel = c1.selectbox("Documento Requisito", list(opciones_d.keys()))
                        estado_exp = c2.selectbox("Estado", ["Entregado", "Pendiente", "Observado"])

                        archivo_exp_up = None
                        if r2_ok and not r2_bloqueado:
                            archivo_exp_up = st.file_uploader(
                                "Archivo digital (opcional, máx. 5 MB: PDF, JPG, PNG o WEBP)",
                                type=["pdf", "jpg", "jpeg", "png", "webp"],
                                key="up_exp_inicial",
                            )

                        btn_exp = st.form_submit_button("Guardar Estado", type="primary")

                        if btn_exp:
                            if not dni_exp_sel:
                                st.warning("Selecciona un catequizando.")
                            else:
                                resp_e = api_post(
                                    "/api/v1/secretaria/expedientes",
                                    json={
                                        "dni_catequizando": dni_exp_sel,
                                        "id_doc": opciones_d[doc_sel],
                                        "estado": estado_exp,
                                        "id_usuario": st.session_state.get("admin_id", 1),
                                    },
                                    timeout=15,
                                )
                                if resp_e.status_code in [200, 201]:
                                    id_exp_nuevo = resp_e.json().get("id_exp")
                                    msg_ok = resp_e.json().get("mensaje") or "Expediente actualizado correctamente."
                                    if archivo_exp_up is not None and id_exp_nuevo:
                                        with st.spinner("Optimizando y subiendo archivo a Cloudflare R2..."):
                                            r_up = get_http_session().post(
                                                f"{API_URL}/api/v1/secretaria/expedientes/{id_exp_nuevo}/archivo",
                                                files={
                                                    "archivo": (
                                                        archivo_exp_up.name,
                                                        archivo_exp_up.getvalue(),
                                                        archivo_exp_up.type or "application/octet-stream",
                                                    )
                                                },
                                                data={"marcar_entregado": "false"},
                                                headers=auth_headers(),
                                                timeout=60,
                                            )
                                        if r_up.status_code in (200, 201):
                                            st.session_state.get("r2_links_activos", {}).pop(
                                                ("expediente", int(id_exp_nuevo)), None
                                            )
                                            st.session_state["flash_secretaria"] = (
                                                "success",
                                                f"{msg_ok} Archivo adjuntado correctamente.",
                                            )
                                        else:
                                            st.session_state["flash_secretaria"] = (
                                                "warning",
                                                f"{msg_ok} Sin embargo, el archivo no se pudo subir: "
                                                f"{extraer_error_api(r_up)} "
                                                "Puedes subirlo abajo en Archivo Digital Privado.",
                                            )
                                    else:
                                        st.session_state["flash_secretaria"] = ("success", msg_ok)
                                    st.cache_data.clear()
                                    st.rerun()
                                else:
                                    st.error(extraer_error_api(resp_e, "No se pudo actualizar el expediente."))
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
            st.error(extraer_error_api(resp_exp, "No se pudo consultar el expediente."))
            return

        docs_alumno = resp_exp.json().get("documentos", [])
        if not docs_alumno:
            st.info("Este catequizando aún no tiene documentos registrados. Regístralo primero arriba para poder adjuntar su PDF o foto.")
            return

        filas_tabla = [
            {
                "id_exp": d["id_exp"],
                "Documento": d["documento"],
                "Obligatorio": "Sí" if d.get("obligatorio") else "No",
                "Estado": d["estado"],
                "Archivo Digital": etiqueta_adjunto(d),
                "Fecha Recepción": d.get("fecha_recepcion", "-"),
                "Registrado por": d.get("registrado_por", "-"),
            }
            for d in docs_alumno
        ]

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
        mostrar_visor_adjunto_r2(
            tipo_recurso="expediente",
            id_registro=doc_arch["id_exp"],
            meta_archivo=doc_arch,
            r2_ok=r2_ok,
            puede_ed=puede_ed,
            puede_del=puede_del,
            key_prefix="sec",
            estado_doc_actual=doc_arch.get("estado"),
            bloqueado_cuota=r2_bloqueado,
        )

        if puede_del:
            st.divider()
            with st.expander("🗑️ Eliminar Registro de Expediente"):
                opciones_del_exp = {
                    f"ID {d['id_exp']} - {d['documento']} ({d['estado']})": d["id_exp"]
                    for d in docs_alumno
                    if d.get("id_exp") is not None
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
                            st.session_state.get("r2_links_activos", {}).pop(
                                ("expediente", int(id_exp_sel)), None
                            )
                            st.cache_data.clear()
                            st.session_state["flash_secretaria"] = ("success", "Registro de expediente eliminado.")
                            st.rerun()
                        else:
                            st.error(extraer_error_api(r_del, "No se pudo eliminar el registro de expediente."))