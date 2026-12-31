from io import BytesIO
import pandas as pd
import qrcode
import streamlit as st
from utils.adjuntos import (
    MAX_UPLOAD_BYTES,
    formatear_tamano,
    preparar_archivo_para_envio,
)
from utils.api import (
    API_URL,
    COLEGIOS_PARROQUIA,
    ESTADOS_BAUTISMO,
    GRUPOS_OPCIONES,
    SALONES_OPCIONES,
    ahora_peru,
    api_delete,
    api_get,
    api_get_raw,
    api_post,
    api_put,
    auth_headers,
    aviso_solo_lectura,
    es_anio_historico,
    extraer_error_api,
    get_http_session,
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

                st.markdown("**Contactos de Apoderados (hasta 2 — usados para activar el PIN del portal)**")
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

            # --- GESTIÓN DE PIN DEL PORTAL Y FOTO DE PERFIL ---
            st.divider()
            with st.expander("🔐 Portal del Catequizando (PIN y Foto de Perfil)"):
                opciones_portal = {
                    f"{j['Nombres']} {j['Apellidos']} (DNI: {j['DNI']})": j
                    for j in lista
                }
                cat_p = selector_con_buscador("Catequizando", opciones_portal, "portal_mgmt")
                if cat_p:
                    id_cp = int(cat_p["ID"])
                    tiene_pin = bool(cat_p.get("tiene_pin_raw"))
                    tiene_foto = bool(cat_p.get("tiene_foto_raw"))
                    foto_bloq = bool(cat_p.get("foto_bloqueada_raw"))
                    foto_tam = cat_p.get("foto_tamano_raw") or 0
                    foto_usados = int(cat_p.get("foto_cambios_app_raw") or 0)
                    foto_max = int(cat_p.get("foto_cambios_max_raw") or 2)
                    foto_rest = (
                        int(cat_p.get("foto_cambios_restantes_raw"))
                        if cat_p.get("foto_cambios_restantes_raw") is not None
                        else max(0, foto_max - foto_usados)
                    )
                    tiene_apoderado = bool(
                        (cat_p.get("celular_apoderado_1_raw") or "").strip()
                        or (cat_p.get("celular_apoderado_2_raw") or "").strip()
                    )

                    if foto_bloq:
                        estado_app_lbl = "Bloqueada"
                    elif foto_rest <= 0:
                        estado_app_lbl = "Sin cupo"
                    else:
                        estado_app_lbl = "Habilitada"

                    sp1, sp2, sp3, sp4 = st.columns(4)
                    sp1.metric("PIN del Portal", "Activo" if tiene_pin else "Sin activar")
                    sp2.metric("Foto de Perfil", f"Sí ({formatear_tamano(foto_tam)})" if tiene_foto else "Sin foto")
                    sp3.metric("Subida desde App", estado_app_lbl)
                    sp4.metric("Subidas App", f"{foto_usados} / {foto_max}")

                    if not tiene_apoderado:
                        st.warning(
                            "Este catequizando no tiene celular de apoderado registrado. "
                            "Agrégale uno en **Editar Catequizando** para que pueda activar su PIN en la app."
                        )

                    # Vista previa privada de la foto (sin enlaces externos)
                    cache_fotos = st.session_state.setdefault("r2_links_activos", {})
                    clave_foto = ("perfil", id_cp)
                    if tiene_foto:
                        fb1, fb2, _ = st.columns([1.4, 1.4, 2.2])
                        if fb1.button("👁️ Ver foto de perfil", key=f"btn_ver_foto_{id_cp}"):
                            try:
                                r_foto = api_get_raw(f"/api/v1/catequizandos/{id_cp}/foto", timeout=20)
                                if r_foto.status_code == 200:
                                    cache_fotos[clave_foto] = r_foto.content
                                else:
                                    st.error(extraer_error_api(r_foto, "No se pudo cargar la foto de perfil."))
                            except Exception as exc:
                                st.error(extraer_error_api(exc, "Error al cargar la foto de perfil."))
                        if clave_foto in cache_fotos and fb2.button("🙈 Ocultar foto", key=f"btn_ocultar_foto_{id_cp}"):
                            cache_fotos.pop(clave_foto, None)
                            st.rerun()
                        if clave_foto in cache_fotos:
                            st.image(cache_fotos[clave_foto], caption=f"{cat_p['Nombres']} {cat_p['Apellidos']}", width=220)

                    if puede_ed:
                        st.divider()
                        col_pin, col_bloq = st.columns(2)
                        with col_pin:
                            st.markdown("**PIN de acceso (4 dígitos)**")
                            if tiene_pin:
                                conf_pin = st.checkbox(
                                    "Confirmo resetear el PIN (deberá activarlo de nuevo con el celular del apoderado).",
                                    key=f"chk_reset_pin_{id_cp}",
                                )
                                if conf_pin and st.button("🔑 Resetear PIN del Portal", key=f"btn_reset_pin_{id_cp}"):
                                    r_rp = api_post(f"/api/v1/catequizandos/{id_cp}/resetear-pin", timeout=15)
                                    if r_rp.status_code == 200:
                                        st.cache_data.clear()
                                        st.session_state["flash_directorio"] = (
                                            "success",
                                            r_rp.json().get("mensaje", "PIN reseteado correctamente."),
                                        )
                                        st.rerun()
                                    else:
                                        st.error(extraer_error_api(r_rp, "No se pudo resetear el PIN."))
                            else:
                                st.caption("Aún no activa su PIN. Se activará al ingresar a la app con los últimos 4 dígitos del celular de su apoderado.")

                        with col_bloq:
                            st.markdown("**Control de foto desde la app**")
                            etq_toggle = "🔓 Habilitar subida de foto" if foto_bloq else "🚫 Bloquear subida de foto"
                            ayuda_toggle = (
                                "Permite nuevamente que el catequizando use su cupo disponible en la app."
                                if foto_bloq
                                else "Impide que el catequizando suba o cambie su foto desde la app aunque le quede cupo."
                            )
                            st.caption(ayuda_toggle)
                            if st.button(etq_toggle, key=f"btn_bloq_foto_{id_cp}"):
                                r_bf = api_put(
                                    f"/api/v1/catequizandos/{id_cp}/foto-bloqueo",
                                    json={"bloqueada": not foto_bloq},
                                    timeout=15,
                                )
                                if r_bf.status_code == 200:
                                    st.cache_data.clear()
                                    st.session_state["flash_directorio"] = (
                                        "success",
                                        r_bf.json().get("mensaje", "Permiso de foto actualizado."),
                                    )
                                    st.rerun()
                                else:
                                    st.error(extraer_error_api(r_bf, "No se pudo actualizar el permiso de foto."))

                        st.markdown("**Autorización de cambios de foto (Oficina)**")
                        st.caption(
                            f"Subidas usadas desde la app: **{foto_usados} / {foto_max}** • "
                            f"Disponibles: **{foto_rest}** "
                            "(1 foto inicial + 1 cambio permitido; las fotos subidas por oficina no consumen este cupo)."
                        )
                        sin_pendiente_aut = foto_usados == 0 and not foto_bloq
                        au1, au2, _ = st.columns([1.6, 1.6, 1.8])
                        if au1.button(
                            "✅ Autorizar 1 cambio más",
                            key=f"btn_aut1_foto_{id_cp}",
                            disabled=sin_pendiente_aut,
                        ):
                            r_au = api_post(
                                f"/api/v1/catequizandos/{id_cp}/foto-autorizar",
                                json={"reiniciar": False},
                                timeout=15,
                            )
                            if r_au.status_code == 200:
                                st.cache_data.clear()
                                st.session_state["flash_directorio"] = (
                                    "success",
                                    r_au.json().get("mensaje", "Cambio de foto autorizado."),
                                )
                                st.rerun()
                            else:
                                st.error(extraer_error_api(r_au, "No se pudo autorizar el cambio de foto."))

                        if au2.button(
                            f"🔄 Reiniciar contador (0/{foto_max})",
                            key=f"btn_aut0_foto_{id_cp}",
                            disabled=sin_pendiente_aut,
                        ):
                            r_ar = api_post(
                                f"/api/v1/catequizandos/{id_cp}/foto-autorizar",
                                json={"reiniciar": True},
                                timeout=15,
                            )
                            if r_ar.status_code == 200:
                                st.cache_data.clear()
                                st.session_state["flash_directorio"] = (
                                    "success",
                                    r_ar.json().get("mensaje", "Contador de foto reiniciado."),
                                )
                                st.rerun()
                            else:
                                st.error(extraer_error_api(r_ar, "No se pudo reiniciar el contador de foto."))

                        st.markdown("**Subir, reemplazar o eliminar foto de perfil (máx. 5 MB)**")
                        ver_fp = st.session_state.get(f"ver_foto_up_{id_cp}", 0)
                        modo_foto = st.radio(
                            "Origen de la foto:",
                            ["📁 Subir imagen", "📷 Tomar foto ahora"],
                            horizontal=True,
                            key=f"modo_foto_dir_{id_cp}_{ver_fp}",
                        )
                        if modo_foto == "📷 Tomar foto ahora":
                            foto_up = st.camera_input(
                                "Tomar foto para el carnet",
                                key=f"cam_foto_dir_{id_cp}_{ver_fp}",
                            )
                            es_cam_fp = True
                        else:
                            foto_up = st.file_uploader(
                                "Formatos permitidos: JPG, PNG o WEBP (se recorta cuadrada a 512×512 px)",
                                type=["jpg", "jpeg", "png", "webp"],
                                key=f"file_foto_dir_{id_cp}_{ver_fp}",
                            )
                            es_cam_fp = False

                        af1, af2 = st.columns([1.4, 1.4])
                        if foto_up is not None and af1.button(
                            "☁️ Guardar foto de perfil",
                            type="primary",
                            key=f"btn_save_foto_{id_cp}",
                        ):
                            if getattr(foto_up, "size", 0) > MAX_UPLOAD_BYTES:
                                st.error("La imagen supera el tamaño máximo permitido (5 MB).")
                            else:
                                nom_f, bytes_f, mime_f = preparar_archivo_para_envio(
                                    foto_up,
                                    es_camara=es_cam_fp,
                                    prefijo_camara="perfil",
                                )
                                try:
                                    with st.spinner("Recortando y subiendo foto de perfil..."):
                                        r_sf = get_http_session().post(
                                            f"{API_URL}/api/v1/catequizandos/{id_cp}/foto",
                                            files={"archivo": (nom_f, bytes_f, mime_f)},
                                            headers=auth_headers(),
                                            timeout=60,
                                        )
                                    if r_sf.status_code in (200, 201):
                                        cache_fotos.pop(clave_foto, None)
                                        st.session_state[f"ver_foto_up_{id_cp}"] = ver_fp + 1
                                        st.cache_data.clear()
                                        st.session_state["flash_directorio"] = (
                                            "success",
                                            "Foto de perfil actualizada correctamente (no consumió el cupo del joven).",
                                        )
                                        st.rerun()
                                    else:
                                        st.error(extraer_error_api(r_sf, "No se pudo subir la foto de perfil."))
                                except Exception as exc:
                                    st.error(extraer_error_api(exc, "Error de conexión al subir la foto."))

                        if tiene_foto:
                            with af2:
                                conf_df = st.checkbox(
                                    "Confirmar eliminación de foto (no reinicia el cupo de la app)",
                                    key=f"chk_del_foto_{id_cp}",
                                )
                                if conf_df and st.button("🗑️ Eliminar foto de perfil", key=f"btn_del_foto_{id_cp}"):
                                    r_df = api_delete(f"/api/v1/catequizandos/{id_cp}/foto", timeout=20)
                                    if r_df.status_code == 200:
                                        cache_fotos.pop(clave_foto, None)
                                        st.cache_data.clear()
                                        st.session_state["flash_directorio"] = (
                                            "success",
                                            "Foto de perfil eliminada correctamente.",
                                        )
                                        st.rerun()
                                    else:
                                        st.error(extraer_error_api(r_df, "No se pudo eliminar la foto de perfil."))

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

                                st.markdown("**Contactos de Apoderados (hasta 2 — usados para activar el PIN del portal)**")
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
                                "Eliminar un catequizando también borra sus asistencias, expedientes y foto de perfil "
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
                                    st.session_state.get("r2_links_activos", {}).pop(
                                        ("perfil", int(cat_obj["ID"])), None
                                    )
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