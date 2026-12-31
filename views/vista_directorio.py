from io import BytesIO
import pandas as pd
import qrcode
import streamlit as st
from utils.api import (
    COLEGIOS_PARROQUIA,
    ESTADOS_BAUTISMO,
    GRUPOS_OPCIONES,
    SALONES_OPCIONES,
    ahora_peru,
    api_delete,
    api_get,
    api_post,
    api_put,
    aviso_solo_lectura,
    es_anio_historico,
    extraer_error_api,
    puede_eliminar,
    puede_escribir,
)
from utils.estilos import mostrar_encabezado_modulo, selector_con_buscador
from utils.reportes import (
    generar_carnet_individual_pdf,
    generar_carnets_bloque_pdf,
    mostrar_botones_exportacion,
)


def _coincide_busqueda(row, query_lower: str) -> bool:
    return query_lower in " ".join(row.astype(str).str.lower().tolist())


def mostrar_directorio():
    mostrar_encabezado_modulo(
        "Directorio de Catequizandos",
        "Registro, carnets QR y gestión de jóvenes",
        "assets/san_francisco.jpg",
    )

    flash = st.session_state.pop("flash_directorio", None)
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
        aviso_solo_lectura("Directorio de Catequizandos")

    puede_ed = puede_escribir("directorio") and not solo_lectura_hist
    puede_del = puede_eliminar("directorio") and not solo_lectura_hist

    if puede_ed:
        with st.expander("➕ Registrar Nuevo Catequizando"):
            with st.form("form_nuevo_catequizando", clear_on_submit=False):
                c1, c2, c3 = st.columns(3)
                dni_nuevo = c1.text_input("DNI del Joven (8 dígitos) *", max_chars=8)
                nombres_nuevo = c2.text_input("Nombres *")
                apellidos_nuevo = c3.text_input("Apellidos *")

                c4, c5, c6 = st.columns(3)
                colegio_nuevo = c4.selectbox("Colegio", COLEGIOS_PARROQUIA)
                bautismo_nuevo = c5.selectbox("Bautismo", ESTADOS_BAUTISMO)
                cel_joven_nuevo = c6.text_input("Celular del Joven", max_chars=15, placeholder="Ej: 987654321")

                st.markdown("**Contactos de Apoderados (hasta 2)**")
                a1, a2 = st.columns(2)
                cel_ap1_nuevo = a1.text_input("Celular Apoderado 1", max_chars=15, placeholder="Ej: 912345678")
                par_ap1_nuevo = a2.text_input("¿De quién es? (Apoderado 1)", placeholder="Ej: Mamá - María")

                a3, a4 = st.columns(2)
                cel_ap2_nuevo = a3.text_input("Celular Apoderado 2 (Opcional)", max_chars=15)
                par_ap2_nuevo = a4.text_input("¿De quién es? (Apoderado 2 - Opcional)", placeholder="Ej: Papá - Juan")

                btn_guardar = st.form_submit_button("Guardar y Generar QR", type="primary")

                if btn_guardar:
                    dni_limpio = dni_nuevo.strip()
                    if len(dni_limpio) != 8 or not dni_limpio.isdigit():
                        st.warning("El DNI debe tener exactamente 8 dígitos numéricos.")
                    elif not nombres_nuevo.strip() or not apellidos_nuevo.strip():
                        st.warning("Completa nombres y apellidos.")
                    else:
                        resp_crear = api_post(
                            "/api/v1/catequizandos",
                            json={
                                "dni": dni_limpio,
                                "nombres": nombres_nuevo.strip(),
                                "apellidos": apellidos_nuevo.strip(),
                                "colegio": colegio_nuevo,
                                "estado_bautismo": bautismo_nuevo,
                                "celular_joven": cel_joven_nuevo.strip() or None,
                                "celular_apoderado_1": cel_ap1_nuevo.strip() or None,
                                "parentesco_apoderado_1": par_ap1_nuevo.strip() or None,
                                "celular_apoderado_2": cel_ap2_nuevo.strip() or None,
                                "parentesco_apoderado_2": par_ap2_nuevo.strip() or None,
                            },
                            timeout=15,
                        )
                        if resp_crear.status_code in (200, 201):
                            st.cache_data.clear()
                            st.session_state["flash_directorio"] = (
                                "success",
                                f"Registrado correctamente. Token QR: {resp_crear.json().get('qr_token', '')}",
                            )
                            st.rerun()
                        else:
                            st.error(extraer_error_api(resp_crear, "No se pudo registrar el catequizando."))

    lista = api_get("/api/v1/catequizandos")
    if lista is not None:
        if lista:
            df = pd.DataFrame(lista)

            @st.fragment
            def _tabla_directorio(df_base):
                f1, f2, f3, f4 = st.columns([2, 1.2, 1.2, 1.2])
                busqueda = f1.text_input("🔍 Buscar por DNI, nombre, apellido o celular:", key="busq_cat_dir")
                filtro_colegio = f2.selectbox("Colegio", ["Todos"] + COLEGIOS_PARROQUIA, key="filt_col_dir")
                filtro_grupo = f3.selectbox("Grupo", ["Todos"] + GRUPOS_OPCIONES, key="filt_grp_dir")
                filtro_bautismo = f4.selectbox("Bautismo", ["Todos"] + ESTADOS_BAUTISMO, key="filt_baut_dir")

                df_filtrado = df_base.copy()
                if busqueda.strip():
                    q = busqueda.strip().lower()
                    df_filtrado = df_filtrado[
                        df_filtrado.apply(lambda row: _coincide_busqueda(row, q), axis=1)
                    ]
                if filtro_colegio != "Todos" and "Colegio" in df_filtrado.columns:
                    df_filtrado = df_filtrado[df_filtrado["Colegio"] == filtro_colegio]
                if filtro_grupo != "Todos" and "Grupo" in df_filtrado.columns:
                    df_filtrado = df_filtrado[df_filtrado["Grupo"] == filtro_grupo]
                if filtro_bautismo != "Todos" and "Bautismo" in df_filtrado.columns:
                    df_filtrado = df_filtrado[df_filtrado["Bautismo"] == filtro_bautismo]

                cols_visibles = [c for c in df_filtrado.columns if not c.endswith("_raw")]
                df_mostrar = df_filtrado[cols_visibles]

                st.caption(f"Mostrando **{len(df_mostrar)}** de **{len(df_base)}** catequizandos.")
                st.dataframe(df_mostrar, use_container_width=True, hide_index=True)
                mostrar_botones_exportacion(df_mostrar, "directorio_catequizandos", "Directorio de Catequizandos")
                st.session_state["dnis_directorio_filtrados"] = set(df_mostrar["DNI"].tolist())

            _tabla_directorio(df)

            st.divider()
            st.subheader("🎫 Carnet QR Individual")
            opciones_qr = {f"{j['Nombres']} {j['Apellidos']} (DNI: {j['DNI']})": j for j in lista}
            alumno_sel = selector_con_buscador("Catequizando para QR", opciones_qr, "qr_cat")

            if alumno_sel:
                img_qr = qrcode.make(alumno_sel["QR Token"])
                buffer = BytesIO()
                img_qr.save(buffer, format="PNG")
                bytes_qr = buffer.getvalue()

                col_img, col_btn = st.columns([1, 2])
                with col_img:
                    st.image(bytes_qr, caption=alumno_sel["QR Token"], width=200)
                with col_btn:
                    st.write(f"**Catequizando:** {alumno_sel['Nombres']} {alumno_sel['Apellidos']}")
                    st.write(f"**DNI:** {alumno_sel['DNI']}")
                    st.write(f"**Colegio:** {alumno_sel.get('Colegio', 'Sin asignar')}")
                    st.write(f"**Bautismo:** {alumno_sel.get('Bautismo', 'Bautizado')}")
                    b1, b2 = st.columns(2)
                    with b1:
                        st.download_button(
                            label="🪪 Descargar Carnet PDF (Pequeño)",
                            data=generar_carnet_individual_pdf(alumno_sel),
                            file_name=f"Carnet_{alumno_sel['DNI']}_{alumno_sel['Apellidos']}.pdf",
                            mime="application/pdf",
                            key=f"pdf_carnet_{alumno_sel['DNI']}",
                        )
                    with b2:
                        st.download_button(
                            label="⬇️ Solo imagen QR (PNG)",
                            data=bytes_qr,
                            file_name=f"QR_{alumno_sel['DNI']}_{alumno_sel['Apellidos']}.png",
                            mime="image/png",
                            key=f"png_qr_{alumno_sel['DNI']}",
                        )

            st.divider()
            with st.expander("🖨️ Impresión de Carnets QR en Bloque (Hoja A4 - 10 por página)"):
                modo_bloque = st.radio(
                    "¿Qué carnets deseas generar?",
                    [
                        "Por Colegio, Grupo y/o Salón",
                        "Todos los catequizandos filtrados en la tabla superior",
                        "Seleccionar catequizandos específicos",
                    ],
                    horizontal=True,
                    key="modo_bloque_qr",
                )

                alumnos_a_imprimir = []
                etiqueta_archivo = "Bloque"

                if modo_bloque == "Por Colegio, Grupo y/o Salón":
                    b1, b2, b3 = st.columns(3)
                    col_qr = b1.selectbox("Colegio:", ["Todos"] + COLEGIOS_PARROQUIA, key="qr_bloque_col")
                    grp_qr = b2.selectbox("Grupo:", ["Todos"] + GRUPOS_OPCIONES, key="qr_bloque_grp")
                    sal_qr = b3.selectbox("Salón:", ["Todos"] + SALONES_OPCIONES, key="qr_bloque_sal")

                    alumnos_a_imprimir = lista.copy()
                    partes_nombre = []
                    if col_qr != "Todos":
                        alumnos_a_imprimir = [j for j in alumnos_a_imprimir if j.get("Colegio") == col_qr]
                        partes_nombre.append(col_qr.replace(" ", "_"))
                    if grp_qr != "Todos":
                        alumnos_a_imprimir = [j for j in alumnos_a_imprimir if j.get("Grupo", "Sin asignar") == grp_qr]
                        partes_nombre.append(grp_qr.replace(" ", "_"))
                    if sal_qr != "Todos":
                        alumnos_a_imprimir = [j for j in alumnos_a_imprimir if j.get("Salón", "Sin asignar") == sal_qr]
                        partes_nombre.append(sal_qr.replace(" ", "_"))

                    if partes_nombre:
                        etiqueta_archivo = "_".join(partes_nombre)

                elif modo_bloque == "Todos los catequizandos filtrados en la tabla superior":
                    dnis_filtrados = st.session_state.get("dnis_directorio_filtrados", set(df["DNI"].tolist()))
                    alumnos_a_imprimir = [j for j in lista if j["DNI"] in dnis_filtrados]
                    etiqueta_archivo = "Filtrados"

                else:
                    opciones_multi = {
                        f"{j['Apellidos']}, {j['Nombres']} (DNI: {j['DNI']} - {j.get('Colegio', 'Sin asignar')})": j
                        for j in lista
                    }
                    seleccionados = st.multiselect(
                        "Elige los catequizandos (puedes escribir para buscar):",
                        list(opciones_multi.keys()),
                        key="multi_qr_bloque",
                    )
                    alumnos_a_imprimir = [opciones_multi[s] for s in seleccionados]
                    etiqueta_archivo = "Seleccion"

                alumnos_a_imprimir.sort(
                    key=lambda x: (x.get("Apellidos", "").upper(), x.get("Nombres", "").upper())
                )

                if alumnos_a_imprimir:
                    st.caption(
                        f"Se generarán **{len(alumnos_a_imprimir)}** carnets ordenados alfabéticamente "
                        f"({(len(alumnos_a_imprimir) + 9) // 10} hoja(s) A4)."
                    )
                    if st.button("⚙️ Preparar PDF en Bloque", key="btn_prep_bloque", type="primary"):
                        with st.spinner("Generando carnets..."):
                            pdf_bloque = generar_carnets_bloque_pdf(alumnos_a_imprimir)
                        st.download_button(
                            label="📄 Descargar PDF de Carnets A4",
                            data=pdf_bloque,
                            file_name=f"Carnets_QR_{etiqueta_archivo}_{ahora_peru().strftime('%Y%m%d')}.pdf",
                            mime="application/pdf",
                            key="btn_dl_bloque",
                        )
                else:
                    st.info("No hay catequizandos que coincidan con los filtros seleccionados.")

            if puede_ed or puede_del:
                st.divider()
                titulo_exp = "✏️ Editar o Eliminar Catequizando" if puede_del else "✏️ Editar Catequizando"
                with st.expander(titulo_exp):
                    opciones_edit = {
                        f"ID {j['ID']} - {j['Nombres']} {j['Apellidos']} (DNI: {j['DNI']})": j
                        for j in lista
                    }
                    cat_obj = selector_con_buscador("Catequizando a modificar", opciones_edit, "edit_cat")

                    if cat_obj:
                        if puede_ed:
                            col_actual = cat_obj.get("Colegio", "Particulares")
                            idx_col = (
                                COLEGIOS_PARROQUIA.index(col_actual)
                                if col_actual in COLEGIOS_PARROQUIA
                                else len(COLEGIOS_PARROQUIA) - 1
                            )
                            baut_actual = cat_obj.get("Bautismo", "Bautizado")
                            idx_baut = (
                                ESTADOS_BAUTISMO.index(baut_actual)
                                if baut_actual in ESTADOS_BAUTISMO
                                else 0
                            )

                            with st.form(f"form_editar_cat_{cat_obj['ID']}"):
                                c1, c2, c3 = st.columns(3)
                                edit_dni = c1.text_input("DNI del Joven *", value=cat_obj["DNI"], max_chars=8)
                                edit_nom = c2.text_input("Nombres *", value=cat_obj["Nombres"])
                                edit_ape = c3.text_input("Apellidos *", value=cat_obj["Apellidos"])

                                c4, c5, c6 = st.columns(3)
                                edit_col = c4.selectbox("Colegio", COLEGIOS_PARROQUIA, index=idx_col)
                                edit_baut = c5.selectbox("Bautismo", ESTADOS_BAUTISMO, index=idx_baut)
                                edit_cel_j = c6.text_input(
                                    "Celular del Joven",
                                    value=cat_obj.get("celular_joven_raw", ""),
                                    max_chars=15,
                                )

                                st.markdown("**Contactos de Apoderados (hasta 2)**")
                                ea1, ea2 = st.columns(2)
                                edit_cel_ap1 = ea1.text_input(
                                    "Celular Apoderado 1",
                                    value=cat_obj.get("celular_apoderado_1_raw", ""),
                                    max_chars=15,
                                )
                                edit_par_ap1 = ea2.text_input(
                                    "¿De quién es? (Apoderado 1)",
                                    value=cat_obj.get("parentesco_apoderado_1_raw", ""),
                                )

                                ea3, ea4 = st.columns(2)
                                edit_cel_ap2 = ea3.text_input(
                                    "Celular Apoderado 2 (Opcional)",
                                    value=cat_obj.get("celular_apoderado_2_raw", ""),
                                    max_chars=15,
                                )
                                edit_par_ap2 = ea4.text_input(
                                    "¿De quién es? (Apoderado 2 - Opcional)",
                                    value=cat_obj.get("parentesco_apoderado_2_raw", ""),
                                )

                                if st.form_submit_button("💾 Guardar Cambios", type="primary"):
                                    dni_limpio = edit_dni.strip()
                                    if len(dni_limpio) != 8 or not dni_limpio.isdigit():
                                        st.warning("El DNI debe tener exactamente 8 dígitos numéricos.")
                                    elif not edit_nom.strip() or not edit_ape.strip():
                                        st.warning("Completa nombres y apellidos.")
                                    else:
                                        r_up = api_put(
                                            f"/api/v1/catequizandos/{cat_obj['ID']}",
                                            json={
                                                "dni": dni_limpio,
                                                "nombres": edit_nom.strip(),
                                                "apellidos": edit_ape.strip(),
                                                "colegio": edit_col,
                                                "estado_bautismo": edit_baut,
                                                "celular_joven": edit_cel_j.strip() or None,
                                                "celular_apoderado_1": edit_cel_ap1.strip() or None,
                                                "parentesco_apoderado_1": edit_par_ap1.strip() or None,
                                                "celular_apoderado_2": edit_cel_ap2.strip() or None,
                                                "parentesco_apoderado_2": edit_par_ap2.strip() or None,
                                            },
                                            timeout=15,
                                        )
                                        if r_up.status_code == 200:
                                            st.cache_data.clear()
                                            st.session_state["flash_directorio"] = (
                                                "success",
                                                "Datos actualizados correctamente.",
                                            )
                                            st.rerun()
                                        else:
                                            st.error(
                                                extraer_error_api(
                                                    r_up,
                                                    "No se pudieron actualizar los datos.",
                                                )
                                            )
                        else:
                            st.write(
                                f"**Seleccionado:** {cat_obj['Nombres']} {cat_obj['Apellidos']} (DNI: {cat_obj['DNI']})"
                            )

                        if puede_del:
                            st.caption(
                                "Eliminar un catequizando también borra sus asistencias y expedientes en cascada "
                                "(si tiene pagos, primero deben anularse)."
                            )
                            conf_del = st.checkbox(
                                f"Confirmo que deseo eliminar definitivamente a **{cat_obj['Nombres']} {cat_obj['Apellidos']}**.",
                                key=f"chk_del_cat_{cat_obj['ID']}",
                            )
                            if conf_del and st.button(
                                "🗑️ Eliminar este Catequizando",
                                type="secondary",
                                key=f"btn_del_cat_{cat_obj['ID']}",
                            ):
                                r_del = api_delete(f"/api/v1/catequizandos/{cat_obj['ID']}", timeout=15)
                                if r_del.status_code == 200:
                                    st.cache_data.clear()
                                    st.session_state["flash_directorio"] = (
                                        "success",
                                        "Catequizando eliminado.",
                                    )
                                    st.rerun()
                                else:
                                    st.error(
                                        extraer_error_api(
                                            r_del,
                                            "No se pudo eliminar el catequizando.",
                                        )
                                    )
        else:
            st.warning("Aún no hay catequizandos registrados.")
    else:
        st.error("No se pudo cargar el directorio.")