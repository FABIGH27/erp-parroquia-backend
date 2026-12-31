import json
from io import BytesIO
import pandas as pd
import streamlit as st
from utils.api import (
    ACTIVIDADES_PARROQUIALES,
    COLEGIOS_PARROQUIA,
    MISAS_ANUALES,
    TEMAS_CATEQUESIS,
    ahora_peru,
    api_delete,
    api_get_raw,
    api_post,
    api_put,
    aviso_solo_lectura,
    es_anio_historico,
    es_super_admin,
    extraer_error_api,
    puede_eliminar,
    puede_escribir,
)
from utils.estilos import selector_con_buscador
from utils.reportes import generar_excel

MODULOS_TMP_OPCIONES = {
    "Resumen General": "resumen",
    "Visualizador General": "visualizador",
    "Directorio de Catequizandos": "directorio",
    "Control de Asistencias": "asistencias",
    "Tesorería": "tesoreria",
    "Secretaría": "secretaria",
    "Grupos y Salones": "grupos",
}

ROLES_ADMIN_OPCIONES = [
    "Vocal",
    "Catequista",
    "Secretario",
    "Tesorero",
    "Coordinador",
    "Administrador",
]

ROLES_COORDINADOR_OPCIONES = [
    "Vocal",
    "Catequista",
    "Secretario",
    "Tesorero",
]

DNI_CUENTA_SISTEMA = "00000001"


def _mostrar_flash(clave: str):
    flash = st.session_state.pop(clave, None)
    if flash:
        nivel, texto = flash
        if nivel == "success":
            st.success(texto)
        elif nivel == "warning":
            st.warning(texto)
        else:
            st.error(texto)


def mostrar_accesos_temporales():
    st.title("🔐 Accesos Temporales y Turnos APK")
    _mostrar_flash("flash_accesos")

    puede_ed = puede_escribir("accesos")
    anio_activo = st.session_state.get("anio_activo", 2026)
    anio_sel = st.session_state.get("anio_seleccionado", anio_activo)

    tab_apk, tab_web = st.tabs([
        "📱 Códigos de Servicio APK (Máx. 4h)",
        "🌐 Claves Temporales Web",
    ])

    # --- PESTAÑA 1: CÓDIGOS DE SERVICIO PARA LA APK ---
    with tab_apk:
        st.subheader("Generar Código de Servicio para Catequistas / Vocales")
        st.caption(
            f"El código amarra la APK al evento elegido y cierra la sesión automáticamente al vencer (máx. 4 horas). "
            f"Los nuevos códigos **SRV-\\*** siempre se emiten para la promoción activa (**{anio_activo}**)."
        )

        ultimo_srv = st.session_state.get("ultimo_codigo_srv")
        if ultimo_srv:
            st.success(
                f"Último código generado: **{ultimo_srv['codigo']}** | Promoción: **{ultimo_srv.get('anio_ciclo', anio_activo)}** | "
                f"Evento: **{ultimo_srv['evento']}** | Tardanza desde: **{ultimo_srv['hora_limite_tardanza']}** | "
                f"Expira (Perú): **{ultimo_srv['expira_peru']}**"
            )

        if puede_ed:
            c1, c2 = st.columns(2)
            tipo_srv = c1.selectbox(
                "Evento del turno",
                ["Catequesis", "Misa", "Actividad Parroquial"],
                key="srv_tipo",
            )
            if tipo_srv == "Catequesis":
                detalle_srv = c2.selectbox("Número de Tema", TEMAS_CATEQUESIS, key="srv_detalle_tema")
            elif tipo_srv == "Misa":
                detalle_srv = c2.selectbox("Número de Misa", MISAS_ANUALES, key="srv_detalle_misa")
            else:
                detalle_srv = c2.selectbox("Actividad específica", ACTIVIDADES_PARROQUIALES, key="srv_detalle_act")

            colegio_srv = st.selectbox(
                "Colegio permitido para este código",
                ["Todos"] + COLEGIOS_PARROQUIA,
                key="srv_colegio",
            )

            c3, c4, c5 = st.columns([1, 1, 1])
            duracion_srv = c3.selectbox(
                "Duración del turno",
                [1, 2, 3, 4],
                index=3,
                format_func=lambda h: f"{h} hora(s)",
                key="srv_dur",
            )
            usar_tardanza = c4.checkbox("Activar límite de tardanza", value=False, key="srv_chk_tard")
            hora_limite_str = None
            if usar_tardanza:
                hora_lim = c5.time_input("Tardanza a partir de (Hora Perú):", key="srv_hora_lim")
                hora_limite_str = hora_lim.strftime("%H:%M")

            if st.button("🔑 Generar Código de Servicio APK", type="primary", key="btn_gen_srv"):
                r_srv = api_post(
                    "/api/v1/admin/codigos-servicio",
                    json={
                        "tipo_asistencia": tipo_srv,
                        "colegio_permitido": colegio_srv,
                        "detalle_evento": detalle_srv,
                        "duracion_horas": duracion_srv,
                        "hora_limite_tardanza": hora_limite_str,
                    },
                    timeout=15,
                )
                if r_srv.status_code == 200:
                    st.session_state["ultimo_codigo_srv"] = r_srv.json()
                    st.rerun()
                else:
                    st.error(extraer_error_api(r_srv, "No se pudo generar el código de servicio."))

        st.divider()
        st.subheader(f"Códigos de Servicio Recientes (Promoción {anio_sel})")
        resp_srv = api_get_raw(
            "/api/v1/admin/codigos-servicio",
            params={"anio": anio_sel},
            timeout=15,
        )
        if resp_srv.status_code == 200:
            lista_srv = resp_srv.json()
            if lista_srv:
                st.dataframe(pd.DataFrame(lista_srv), use_container_width=True, hide_index=True)

                activos_srv = [c for c in lista_srv if c.get("Estado") == "Activo"]
                if activos_srv and puede_ed:
                    opciones_rev_srv = {
                        f"{c['Código']} - {c['Evento']} (Expira: {c['Expira (Perú)']})": c["ID"]
                        for c in activos_srv
                    }
                    srv_rev = st.selectbox(
                        "Revocar un código activo en vivo:",
                        list(opciones_rev_srv.keys()),
                        key="sel_rev_srv",
                    )
                    if st.button("🚫 Revocar Código APK Ahora", key="btn_rev_srv"):
                        r_rev = api_put(
                            f"/api/v1/admin/codigos-servicio/{opciones_rev_srv[srv_rev]}/revocar",
                            timeout=15,
                        )
                        if r_rev.status_code == 200:
                            st.session_state.pop("ultimo_codigo_srv", None)
                            st.session_state["flash_accesos"] = (
                                "success",
                                "Código revocado. Cualquier celular usándolo será expulsado al intentar escanear.",
                            )
                            st.rerun()
                        else:
                            st.error(extraer_error_api(r_rev, "No se pudo revocar el código de servicio."))
            else:
                st.info(f"Aún no hay códigos de servicio generados en la promoción {anio_sel}.")
        else:
            st.error(extraer_error_api(resp_srv, "No se pudieron cargar los códigos de servicio."))

    # --- PESTAÑA 2: CLAVES TEMPORALES PARA EL DASHBOARD WEB ---
    with tab_web:
        st.subheader("Claves Temporales del Dashboard Web")
        st.caption(
            "Emite códigos acotados por módulo y modo de acceso. "
            "Las claves temporales **nunca** permiten eliminar registros ni abrir Usuarios, Accesos o Respaldos."
        )

        ultima_tmp = st.session_state.get("ultima_clave_tmp")
        if ultima_tmp:
            mods_txt = ", ".join(ultima_tmp.get("modulos_permitidos", [])) or "-"
            modo_txt = "Solo lectura" if ultima_tmp.get("solo_lectura", True) else "Lectura y registro"
            st.success(
                f"Última clave generada: **{ultima_tmp['codigo']}** | Módulos: **{mods_txt}** | "
                f"Modo: **{modo_txt}** | Expira: **{ultima_tmp['expira']}**"
            )

        if puede_ed:
            with st.form("form_clave_temporal"):
                duracion_map = {
                    "24 horas": "24h",
                    "48 horas": "48h",
                    "1 semana (7 días)": "7d",
                    "Indeterminado (hasta revocar)": "indeterminado",
                }
                c_t1, c_t2 = st.columns([1, 2])
                seleccion_dur = c_t1.selectbox(
                    "Duración de la clave",
                    list(duracion_map.keys()),
                    key="tmp_duracion",
                )
                modulos_elegidos_lbl = c_t2.multiselect(
                    "Módulos permitidos",
                    options=list(MODULOS_TMP_OPCIONES.keys()),
                    default=["Directorio de Catequizandos", "Control de Asistencias"],
                    key="tmp_modulos",
                )
                solo_lectura_tmp = st.checkbox(
                    "Solo lectura (recomendado)",
                    value=True,
                    help="Desmárcalo solo si esa persona necesita registrar o editar datos en los módulos elegidos. Nunca otorga permiso para eliminar.",
                    key="tmp_solo_lectura",
                )

                if st.form_submit_button("Generar Nueva Clave", type="primary"):
                    if not modulos_elegidos_lbl:
                        st.warning("Selecciona al menos un módulo permitido.")
                    else:
                        modulos_slugs = [MODULOS_TMP_OPCIONES[lbl] for lbl in modulos_elegidos_lbl]
                        r = api_post(
                            "/api/v1/admin/claves-temporales",
                            json={
                                "duracion": duracion_map[seleccion_dur],
                                "modulos_permitidos": modulos_slugs,
                                "solo_lectura": solo_lectura_tmp,
                            },
                            timeout=15,
                        )
                        if r.status_code == 200:
                            st.session_state["ultima_clave_tmp"] = r.json()
                            st.rerun()
                        else:
                            st.error(extraer_error_api(r, "No se pudo generar la clave temporal."))

        st.divider()
        st.subheader("Claves Registradas")
        resp_claves = api_get_raw("/api/v1/admin/claves-temporales", timeout=15)
        if resp_claves.status_code == 200:
            claves = resp_claves.json()
            if claves:
                st.dataframe(pd.DataFrame(claves), use_container_width=True, hide_index=True)

                activas = [c for c in claves if c.get("Estado") == "Activa"]
                if activas and puede_ed:
                    opciones_rev = {}
                    for c in activas:
                        exp_txt = c.get("Expira (Perú)") or c.get("Expira (UTC)", "-")
                        mods_txt = c.get("Módulos", "-")
                        modo_txt = c.get("Modo", "-")
                        etiqueta = f"{c['Código']} | {mods_txt} ({modo_txt}) — Expira: {exp_txt}"
                        opciones_rev[etiqueta] = c["ID"]

                    clave_rev = st.selectbox(
                        "Revocar una clave activa:",
                        list(opciones_rev.keys()),
                        key="sel_rev_tmp",
                    )
                    if st.button("🚫 Revocar Clave Seleccionada", key="btn_rev_tmp"):
                        r_rev = api_put(
                            f"/api/v1/admin/claves-temporales/{opciones_rev[clave_rev]}/revocar",
                            timeout=15,
                        )
                        if r_rev.status_code == 200:
                            st.session_state.pop("ultima_clave_tmp", None)
                            st.session_state["flash_accesos"] = ("success", "Clave temporal revocada.")
                            st.rerun()
                        else:
                            st.error(extraer_error_api(r_rev, "No se pudo revocar la clave temporal."))
            else:
                st.info("No hay claves temporales generadas aún.")
        else:
            st.error(extraer_error_api(resp_claves, "No se pudieron cargar las claves temporales."))


def mostrar_gestion_usuarios():
    st.title("👤 Gestión de Usuarios del Sistema")
    _mostrar_flash("flash_usuarios")

    super_admin = es_super_admin()
    puede_ed = puede_escribir("usuarios")
    puede_del = puede_eliminar("usuarios")
    mi_id = st.session_state.get("admin_id")
    roles_asignables = ROLES_ADMIN_OPCIONES if super_admin else ROLES_COORDINADOR_OPCIONES

    if super_admin:
        st.caption("Administra las cuentas de todo el equipo parroquial: creación, activación/baja, rol, contraseña y eliminación.")
    else:
        st.caption("Como **Coordinador**, puedes crear y gestionar cuentas operativas (Vocal, Catequista, Secretario y Tesorero). Las cuentas de Administrador y Coordinador solo las gestiona el Administrador principal.")

    if puede_ed:
        form_ver = st.session_state.get("usr_form_ver", 0)
        with st.expander("➕ Crear Nuevo Usuario", expanded=True):
            with st.form(f"form_nuevo_usuario_{form_ver}", clear_on_submit=False):
                c1, c2 = st.columns(2)
                dni_u = c1.text_input("DNI (8 dígitos)", max_chars=8, key=f"usr_dni_{form_ver}")
                nombre_u = c2.text_input("Nombre Completo", key=f"usr_nombre_{form_ver}")

                c3, c4 = st.columns(2)
                pass_u = c3.text_input("Contraseña (mín. 6 caracteres)", type="password", key=f"usr_pass_{form_ver}")
                rol_u = c4.selectbox("Rol asignado", roles_asignables, key=f"usr_rol_{form_ver}")

                if st.form_submit_button("Crear Usuario", type="primary"):
                    dni_limpio = dni_u.strip()
                    if len(dni_limpio) != 8 or not dni_limpio.isdigit():
                        st.warning("El DNI debe tener exactamente 8 dígitos numéricos.")
                    elif not nombre_u.strip():
                        st.warning("Ingresa el nombre completo.")
                    elif len(pass_u.strip()) < 6:
                        st.warning("La contraseña debe tener al menos 6 caracteres.")
                    else:
                        r = api_post(
                            "/api/v1/admin/usuarios",
                            json={
                                "dni": dni_limpio,
                                "nombre": nombre_u.strip(),
                                "password": pass_u.strip(),
                                "rol": rol_u,
                            },
                            timeout=15,
                        )
                        if r.status_code in [200, 201]:
                            st.session_state["usr_form_ver"] = form_ver + 1
                            st.session_state["flash_usuarios"] = (
                                "success",
                                f"Usuario **{nombre_u.strip()}** ({rol_u}) creado correctamente.",
                            )
                            st.rerun()
                        else:
                            st.error(extraer_error_api(r, "No se pudo crear el usuario."))

    st.divider()
    st.subheader("Usuarios Registrados")
    resp_u = api_get_raw("/api/v1/admin/usuarios", timeout=15)
    if resp_u.status_code != 200:
        st.error(extraer_error_api(resp_u, "No se pudo cargar la lista de usuarios."))
        return

    usuarios = resp_u.json()
    if not usuarios:
        st.info("No hay usuarios registrados.")
        return

    st.dataframe(pd.DataFrame(usuarios), use_container_width=True, hide_index=True)

    if not puede_ed and not puede_del:
        return

    # Coordinador solo puede gestionar cuentas de nivel 3 a 5; nunca se edita la cuenta interna del sistema
    gestionables = [
        u for u in usuarios
        if str(u.get("DNI", "")).strip() != DNI_CUENTA_SISTEMA
        and (super_admin or int(u.get("Nivel", 99)) >= 3)
    ]
    if not gestionables:
        st.info("No hay cuentas operativas disponibles para gestionar con tu rol.")
        return

    st.divider()
    st.subheader("Administrar Cuenta Existente")
    opciones_usr = {
        f"{u['Nombre']} — {u['Rol']} [{u.get('Estado', 'Activo')}] (DNI: {u['DNI']})": u["ID"]
        for u in gestionables
    }
    id_sel = selector_con_buscador(
        "Selecciona el usuario",
        opciones_usr,
        "gestion_usuario_sel",
        placeholder="Buscar por DNI, nombre o rol...",
    )
    if not id_sel:
        return

    u_sel = next((u for u in gestionables if u["ID"] == id_sel), None)
    if not u_sel:
        return

    es_mi_cuenta = mi_id is not None and int(u_sel["ID"]) == int(mi_id)
    esta_activo = u_sel.get("Estado", "Activo") == "Activo"

    etiquetas_tabs = ["🔄 Estado", "🏷️ Cambiar Rol", "🔑 Resetear Contraseña"]
    if puede_del:
        etiquetas_tabs.append("🗑️ Eliminar")
    tabs = st.tabs(etiquetas_tabs)

    with tabs[0]:
        st.write(f"**Cuenta:** {u_sel['Nombre']} ({u_sel['Rol']}) • **Estado actual:** {u_sel.get('Estado', 'Activo')}")
        if esta_activo:
            st.caption("Desactivar bloquea al instante su acceso al Dashboard y a la APK, preservando todo su historial en asistencias, pagos y expedientes.")
            if es_mi_cuenta:
                st.warning("No puedes desactivar tu propia cuenta.")
            elif st.button("⏸️ Desactivar Cuenta", key="btn_desactivar_usr"):
                r_est = api_put(
                    f"/api/v1/admin/usuarios/{u_sel['ID']}/estado",
                    json={"activo": False},
                    timeout=15,
                )
                if r_est.status_code == 200:
                    st.session_state["flash_usuarios"] = ("success", "Usuario desactivado correctamente.")
                    st.rerun()
                else:
                    st.error(extraer_error_api(r_est, "No se pudo desactivar el usuario."))
        else:
            if st.button("▶️ Reactivar Cuenta", type="primary", key="btn_reactivar_usr"):
                r_est = api_put(
                    f"/api/v1/admin/usuarios/{u_sel['ID']}/estado",
                    json={"activo": True},
                    timeout=15,
                )
                if r_est.status_code == 200:
                    st.session_state["flash_usuarios"] = ("success", "Usuario reactivado correctamente.")
                    st.rerun()
                else:
                    st.error(extraer_error_api(r_est, "No se pudo reactivar el usuario."))

    with tabs[1]:
        rol_actual_u = u_sel.get("Rol", "")
        idx_rol = roles_asignables.index(rol_actual_u) if rol_actual_u in roles_asignables else 0
        nuevo_rol = st.selectbox(
            "Nuevo rol para esta cuenta",
            options=roles_asignables,
            index=idx_rol,
            key="sel_nuevo_rol_usr",
        )
        if es_mi_cuenta and super_admin and nuevo_rol != "Administrador":
            st.warning("No puedes degradar tu propia cuenta de Administrador.")
        elif st.button("Guardar Nuevo Rol", key="btn_cambiar_rol_usr", disabled=(nuevo_rol == rol_actual_u)):
            r_rol = api_put(
                f"/api/v1/admin/usuarios/{u_sel['ID']}/rol",
                json={"rol": nuevo_rol},
                timeout=15,
            )
            if r_rol.status_code == 200:
                st.session_state["flash_usuarios"] = ("success", f"Rol actualizado a **{nuevo_rol}**.")
                st.rerun()
            else:
                st.error(extraer_error_api(r_rol, "No se pudo actualizar el rol."))

    with tabs[2]:
        c_p1, c_p2 = st.columns(2)
        nueva_pass = c_p1.text_input("Nueva contraseña (mín. 6 caracteres)", type="password", key="usr_nueva_pass")
        nueva_pass_conf = c_p2.text_input("Confirmar nueva contraseña", type="password", key="usr_nueva_pass_conf")
        if st.button("Actualizar Contraseña", key="btn_reset_pass_usr"):
            if len(nueva_pass.strip()) < 6:
                st.warning("La nueva contraseña debe tener al menos 6 caracteres.")
            elif nueva_pass.strip() != nueva_pass_conf.strip():
                st.warning("Las contraseñas no coinciden.")
            else:
                r_pw = api_put(
                    f"/api/v1/admin/usuarios/{u_sel['ID']}/password",
                    json={"password": nueva_pass.strip()},
                    timeout=15,
                )
                if r_pw.status_code == 200:
                    st.success("Contraseña actualizada correctamente.")
                else:
                    st.error(extraer_error_api(r_pw, "No se pudo actualizar la contraseña."))

    if puede_del:
        with tabs[3]:
            st.caption(
                "Solo es posible eliminar cuentas sin asistencias, pagos ni expedientes registrados. "
                "Si el usuario ya operó en el sistema, desactívalo en la pestaña **Estado**."
            )
            if es_mi_cuenta:
                st.warning("No puedes eliminar tu propia cuenta.")
            else:
                conf_del = st.checkbox(
                    f"Confirmo que deseo eliminar definitivamente a **{u_sel['Nombre']}**.",
                    key=f"chk_conf_del_usr_{u_sel['ID']}",
                )
                if conf_del and st.button("🗑️ Eliminar Usuario Definitivamente", key="btn_del_usr"):
                    r_del = api_delete(f"/api/v1/admin/usuarios/{u_sel['ID']}", timeout=15)
                    if r_del.status_code == 200:
                        st.session_state["flash_usuarios"] = ("success", "Usuario eliminado.")
                        st.rerun()
                    else:
                        st.error(extraer_error_api(r_del, "No se pudo eliminar el usuario."))


def mostrar_respaldo():
    st.title("💾 Respaldo y Restauración de Base de Datos")
    if not es_super_admin():
        st.error("Este módulo es exclusivo para el Administrador principal.")
        return

    st.caption("Descarga copias de seguridad completas o restaura el sistema ante cualquier imprevisto.")
    solo_lectura_imp = es_anio_historico()
    anio_activo = st.session_state.get("anio_activo", 2026)

    tab_bk, tab_rest, tab_imp = st.tabs([
        "📦 Descargar Copia de Seguridad",
        "♻️ Restaurar desde Backup (.json)",
        "📥 Importar Catequizandos (.xlsx)",
    ])

    with tab_bk:
        st.subheader("Generar Respaldo Completo")
        st.write(
            "- **Backup Técnico (`.json`):** Permite restaurar las 9 tablas principales de todas las promociones (`configuracion_sistema`, `roles`, `usuarios`, `catequizandos`, `conceptos_pago`, `documentos_requisito`, `asistencias`, `pagos` y `expedientes`).\n"
            "- **Respaldo Legible (`.xlsx`):** Archivo Excel con esas tablas en pestañas separadas para archivo local (omite `password_hash` y `pin_hash`, y conserva `dni`/celulares como texto)."
        )
        st.caption(
            "Nota: las tablas operativas temporales (`claves_temporales`, `codigos_servicio` y `historial_escaneos`) "
            "no se incluyen en el archivo `.json` de restauración. El `.json` guarda solo metadatos/claves de Cloudflare R2 (no las imágenes ni PDFs binarios); resguárdalo en una carpeta privada porque incluye `password_hash` y `pin_hash`."
        )

        if st.button("🔄 Generar Copia de Seguridad Ahora", type="primary", key="btn_gen_bk"):
            with st.spinner("Extrayendo tablas desde TiDB Cloud..."):
                r_bk = api_get_raw("/api/v1/admin/backup/exportar", timeout=120)

            if r_bk.status_code == 200:
                backup_data = r_bk.json()
                fecha_tag = ahora_peru().strftime("%Y%m%d_%H%M")
                json_bytes = json.dumps(backup_data, indent=2, ensure_ascii=False).encode("utf-8")

                excel_buf = BytesIO()
                with pd.ExcelWriter(excel_buf, engine="openpyxl") as writer:
                    for tabla in [
                        "catequizandos", "asistencias", "pagos",
                        "expedientes", "conceptos_pago", "documentos_requisito",
                        "usuarios", "roles", "configuracion_sistema",
                    ]:
                        df_t = pd.DataFrame(backup_data.get(tabla, []))
                        if tabla == "usuarios" and "password_hash" in df_t.columns:
                            df_t = df_t.drop(columns=["password_hash"])
                        if tabla == "catequizandos" and "pin_hash" in df_t.columns:
                            df_t = df_t.drop(columns=["pin_hash"])
                        sheet_name = tabla[:31]
                        df_t.to_excel(writer, index=False, sheet_name=sheet_name)

                        if not df_t.empty:
                            ws = writer.sheets[sheet_name]
                            for col_txt in (
                                "dni",
                                "celular_joven",
                                "celular_apoderado_1",
                                "celular_apoderado_2",
                            ):
                                if col_txt in df_t.columns:
                                    col_idx = df_t.columns.get_loc(col_txt) + 1
                                    for row_idx in range(2, len(df_t) + 2):
                                        cell = ws.cell(row=row_idx, column=col_idx)
                                        if cell.value is not None:
                                            cell.value = str(cell.value)
                                        cell.number_format = "@"
                excel_bytes = excel_buf.getvalue()

                st.success("Copia de seguridad generada correctamente.")
                c1, c2 = st.columns(2)
                with c1:
                    st.download_button(
                        label="⬇️ Descargar Backup Técnico (.json)",
                        data=json_bytes,
                        file_name=f"backup_erp_parroquia_{fecha_tag}.json",
                        mime="application/json",
                    )
                with c2:
                    st.download_button(
                        label="📊 Descargar Respaldo Completo (.xlsx)",
                        data=excel_bytes,
                        file_name=f"respaldo_erp_parroquia_{fecha_tag}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    )
            else:
                st.error(extraer_error_api(r_bk, "No se pudo generar la copia de seguridad."))

    with tab_rest:
        st.subheader("Restaurar Base de Datos desde Archivo `.json`")
        st.warning(
            "Esta operación inserta los registros faltantes respetando sus IDs y relaciones originales. "
            "Los registros que ya existan en la base de datos se omiten sin sobrescribirse."
        )

        archivo_json = st.file_uploader(
            "Selecciona tu archivo backup_erp_parroquia_*.json",
            type=["json"],
            key="uploader_bk_json",
        )
        if archivo_json is not None:
            try:
                contenido = json.loads(archivo_json.read().decode("utf-8"))
                if not isinstance(contenido, dict):
                    st.error("El archivo JSON no tiene el formato esperado de respaldo.")
                else:
                    st.info(
                        f"**Fecha del respaldo (Perú):** {contenido.get('fecha_backup_peru') or contenido.get('fecha_backup', 'Desconocida')} | "
                        f"**Catequizandos:** {len(contenido.get('catequizandos', []))} | "
                        f"**Asistencias:** {len(contenido.get('asistencias', []))} | "
                        f"**Pagos:** {len(contenido.get('pagos', []))} | "
                        f"**Config:** {len(contenido.get('configuracion_sistema', []))}"
                    )
                    confirmar = st.checkbox(
                        "Confirmo que deseo restaurar estos datos en la base de datos actual.",
                        key="chk_conf_rest",
                    )
                    if confirmar and st.button("♻️ Iniciar Restauración", type="primary", key="btn_restaurar"):
                        with st.spinner("Restaurando tablas en orden de dependencias..."):
                            r_res = api_post(
                                "/api/v1/admin/backup/restaurar",
                                json=contenido,
                                timeout=120,
                            )
                        if r_res.status_code == 200:
                            st.cache_data.clear()
                            st.success("¡Restauración completada!")
                            st.json(r_res.json().get("registros_restaurados", {}))
                        else:
                            st.error(extraer_error_api(r_res, "No se pudo completar la restauración."))
            except (json.JSONDecodeError, UnicodeDecodeError):
                st.error("El archivo seleccionado no es un JSON válido o tiene una codificación incompatible.")
            except Exception:
                st.error("No se pudo leer el archivo de respaldo.")

    with tab_imp:
        st.subheader(f"Importación Masiva de Catequizandos desde Excel (Promoción {anio_activo})")
        if solo_lectura_imp:
            aviso_solo_lectura("Importación Masiva")
            return

        st.caption(
            "Columnas obligatorias: **DNI**, **Nombres**, **Apellidos**. "
            "Columnas opcionales: **Colegio**, **Bautismo**, **Celular Joven**, **Celular Apoderado 1**, "
            "**Parentesco Apoderado 1**, **Celular Apoderado 2**, **Parentesco Apoderado 2**, **Grupo**, **Salón**."
        )

        df_plantilla = pd.DataFrame([
            {
                "DNI": "12345678",
                "Nombres": "Juan Carlos",
                "Apellidos": "Perez Quispe",
                "Colegio": "Mercedes",
                "Bautismo": "Bautizado",
                "Celular Joven": "987654321",
                "Celular Apoderado 1": "912345678",
                "Parentesco Apoderado 1": "Mamá - María",
                "Celular Apoderado 2": "955443322",
                "Parentesco Apoderado 2": "Papá - Juan",
                "Grupo": "Grupo A",
                "Salón": "Salón 1",
            }
        ])
        st.download_button(
            label="📄 Descargar Plantilla Excel Completa",
            data=generar_excel(df_plantilla),
            file_name="plantilla_catequizandos_completa.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

        archivo_xlsx = st.file_uploader(
            "Sube tu archivo Excel (.xlsx)",
            type=["xlsx"],
            key="uploader_imp_xlsx",
        )
        if archivo_xlsx is not None:
            try:
                df_imp = pd.read_excel(archivo_xlsx, dtype=str)
                df_imp.columns = [c.strip() for c in df_imp.columns]

                columnas_req = {"DNI", "Nombres", "Apellidos"}
                if not columnas_req.issubset(set(df_imp.columns)):
                    st.error("El Excel debe contener al menos las columnas exactas: DNI, Nombres, Apellidos.")
                else:
                    st.dataframe(df_imp.head(20), use_container_width=True, hide_index=True)
                    st.caption(f"Total de filas detectadas: **{len(df_imp)}**")

                    def _celda(row, col_nombre, default=None):
                        if col_nombre not in row.index:
                            return default
                        val = row[col_nombre]
                        if pd.isna(val):
                            return default
                        texto = str(val).strip()
                        return texto if texto and texto.lower() != "nan" else default

                    if st.button("📥 Importar Catequizandos", type="primary", key="btn_importar_cat"):
                        payload = []
                        for _, row in df_imp.dropna(subset=["DNI", "Nombres", "Apellidos"]).iterrows():
                            dni_raw = str(row["DNI"]).strip().split(".")[0]
                            nom_val = str(row["Nombres"]).strip()
                            ape_val = str(row["Apellidos"]).strip()
                            if not dni_raw or not nom_val or not ape_val:
                                continue
                            dni_val = dni_raw.zfill(8) if dni_raw.isdigit() and 1 <= len(dni_raw) <= 8 else dni_raw
                            salon_val = _celda(row, "Salón") or _celda(row, "Salon")
                            payload.append({
                                "dni": dni_val,
                                "nombres": nom_val,
                                "apellidos": ape_val,
                                "colegio": _celda(row, "Colegio"),
                                "estado_bautismo": _celda(row, "Bautismo", "Bautizado"),
                                "celular_joven": _celda(row, "Celular Joven"),
                                "celular_apoderado_1": _celda(row, "Celular Apoderado 1"),
                                "parentesco_apoderado_1": _celda(row, "Parentesco Apoderado 1"),
                                "celular_apoderado_2": _celda(row, "Celular Apoderado 2"),
                                "parentesco_apoderado_2": _celda(row, "Parentesco Apoderado 2"),
                                "grupo": _celda(row, "Grupo"),
                                "salon": salon_val,
                            })

                        if not payload:
                            st.warning("No se encontraron filas válidas para importar.")
                        else:
                            with st.spinner("Importando catequizandos..."):
                                r_imp = api_post(
                                    "/api/v1/admin/importar/catequizandos",
                                    json=payload,
                                    timeout=60,
                                )
                            if r_imp.status_code == 200:
                                st.cache_data.clear()
                                res = r_imp.json()
                                st.success(
                                    f"Importación terminada en **{anio_activo}**: **{res['creados']}** creados, "
                                    f"**{res['omitidos']}** omitidos (duplicados o DNI inválido)."
                                )
                            else:
                                st.error(extraer_error_api(r_imp, "No se pudo completar la importación."))
            except Exception:
                st.error("No se pudo leer el archivo Excel. Verifica que sea un archivo .xlsx válido y no esté dañado o protegido con contraseña.")