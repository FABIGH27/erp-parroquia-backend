import pandas as pd
import streamlit as st
from utils.adjuntos import (
    MAX_UPLOAD_BYTES,
    etiqueta_adjunto,
    mostrar_barra_cuota_r2,
    mostrar_visor_adjunto_r2,
    preparar_archivo_para_envio,
    selector_captura_adjunto,
)
from utils.api import (
    API_URL,
    COLEGIOS_PARROQUIA,
    GRUPOS_OPCIONES,
    api_delete,
    api_get,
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


def _coincide_busqueda(row, query_lower: str) -> bool:
    return query_lower in " ".join(row.astype(str).str.lower().tolist())


def mostrar_tesoreria():
    mostrar_encabezado_modulo(
        "Módulo de Tesorería",
        "Control de aportes, conceptos, comprobantes privados y recaudación",
        "assets/corazon.jpg",
    )

    flash = st.session_state.pop("flash_tesoreria", None)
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
        aviso_solo_lectura("Tesorería")

    puede_ed = puede_escribir("tesoreria") and not solo_lectura_hist
    puede_del = puede_eliminar("tesoreria") and not solo_lectura_hist

    r2_estado = api_get("/api/v1/tesoreria/r2/estado")
    r2_ok = bool((r2_estado or {}).get("configurado", False))
    r2_bloqueado = bool((r2_estado or {}).get("bloqueado", False))

    tab_pagos, tab_conceptos = st.tabs(["💵 Registro de Pagos", "⚙️ Catálogo de Conceptos de Pago"])

    lista_conceptos = api_get("/api/v1/tesoreria/conceptos") or []

    with tab_conceptos:
        st.subheader("Catálogo Anual de Conceptos de Pago")
        if puede_ed:
            with st.form("form_nuevo_concepto", clear_on_submit=False):
                c1, c2 = st.columns(2)
                nombre_conc = c1.text_input("Nombre del Concepto", placeholder="Ej: Inscripción, Retiro, Ceremonia")
                monto_base = c2.number_input("Monto Base (S/)", min_value=1.0, step=1.0)
                btn_crear_conc = st.form_submit_button("Agregar Concepto", type="primary")

                if btn_crear_conc:
                    if not nombre_conc.strip():
                        st.warning("Ingresa el nombre del concepto.")
                    else:
                        r = api_post(
                            "/api/v1/tesoreria/conceptos",
                            json={"nombre_conc": nombre_conc.strip(), "monto_base": monto_base},
                            timeout=15,
                        )
                        if r.status_code in [200, 201]:
                            st.cache_data.clear()
                            st.session_state["flash_tesoreria"] = ("success", "Concepto agregado al catálogo.")
                            st.rerun()
                        else:
                            st.error(extraer_error_api(r, "No se pudo agregar el concepto."))

        if lista_conceptos:
            st.dataframe(pd.DataFrame(lista_conceptos), use_container_width=True, hide_index=True)
        else:
            st.info("Aún no hay conceptos de pago registrados para este año.")

    with tab_pagos:
        mostrar_barra_cuota_r2(r2_estado)
        lista_jovenes = api_get("/api/v1/catequizandos") or []

        if puede_ed:
            tes_ver = st.session_state.get("tes_form_ver", 0)
            with st.expander("➕ Registrar Nuevo Pago / Aporte", expanded=True):
                if lista_jovenes and lista_conceptos:
                    opciones_j = {
                        f"{j['DNI']} - {j['Nombres']} {j['Apellidos']} ({j.get('Colegio', 'Sin asignar')})": j["DNI"]
                        for j in lista_jovenes
                    }
                    dni_pago_sel = selector_con_buscador(
                        "Catequizando",
                        opciones_j,
                        "pago_cat",
                        placeholder="Escribe el DNI o nombre del catequizando...",
                    )

                    opciones_c = {
                        f"{c['nombre_conc']} — Monto fijo: S/ {float(c['monto_base']):.2f}": c
                        for c in lista_conceptos
                    }
                    c1, c2, c3 = st.columns(3)
                    concepto_key = c1.selectbox(
                        "Concepto de Pago",
                        list(opciones_c.keys()),
                        key=f"tes_conc_sel_{tes_ver}",
                    )
                    codigo_boleta = c2.text_input(
                        "Código de Boleta Física *",
                        placeholder="Ej: B001-00452",
                        key=f"tes_boleta_{tes_ver}",
                    )
                    metodo = c3.selectbox(
                        "Método de Pago",
                        ["Efectivo", "Yape", "Transferencia"],
                        key=f"tes_metodo_{tes_ver}",
                    )

                    comprobante_up = None
                    es_camara_pago = False
                    if r2_ok and not r2_bloqueado:
                        comprobante_up, es_camara_pago = selector_captura_adjunto(
                            key_prefix=f"pago_inicial_{tes_ver}",
                            etiqueta_archivo="Comprobante / boleta digital (opcional, máx. 5 MB: PDF, JPG, PNG o WEBP)",
                            etiqueta_camara="Tomar foto de la boleta al instante (opcional)",
                            prefijo_camara="boleta",
                        )

                    if st.button("💾 Registrar Pago", type="primary", key=f"btn_reg_pago_{tes_ver}"):
                        if not dni_pago_sel:
                            st.warning("Selecciona un catequizando.")
                        elif not codigo_boleta.strip():
                            st.warning("Ingresa el código de la boleta física.")
                        elif comprobante_up is not None and getattr(comprobante_up, "size", 0) > MAX_UPLOAD_BYTES:
                            st.error("El comprobante supera el tamaño máximo permitido (5 MB).")
                        else:
                            conc_obj = opciones_c[concepto_key]
                            resp_p = api_post(
                                "/api/v1/tesoreria/pagos",
                                json={
                                    "dni_catequizando": dni_pago_sel,
                                    "id_concepto": conc_obj["id_concepto"],
                                    "monto": float(conc_obj["monto_base"]),
                                    "codigo_boleta": codigo_boleta.strip(),
                                    "metodo_pago": metodo,
                                    "id_usuario": st.session_state.get("admin_id", 1),
                                },
                                timeout=15,
                            )
                            if resp_p.status_code in [200, 201]:
                                id_pago_nuevo = resp_p.json().get("id_pago")
                                msg_ok = (
                                    f"Pago registrado (S/ {float(conc_obj['monto_base']):.2f} | "
                                    f"Boleta: {codigo_boleta.strip().upper()})."
                                )
                                if comprobante_up is not None and id_pago_nuevo:
                                    nombre_env, bytes_env, mime_env = preparar_archivo_para_envio(
                                        comprobante_up,
                                        es_camara=es_camara_pago,
                                        prefijo_camara="boleta",
                                    )
                                    try:
                                        with st.spinner("Optimizando y subiendo comprobante a Cloudflare R2..."):
                                            r_up = get_http_session().post(
                                                f"{API_URL}/api/v1/tesoreria/pagos/{id_pago_nuevo}/archivo",
                                                files={"archivo": (nombre_env, bytes_env, mime_env)},
                                                headers=auth_headers(),
                                                timeout=60,
                                            )
                                        if r_up.status_code in (200, 201):
                                            st.session_state.get("r2_links_activos", {}).pop(
                                                ("pago", int(id_pago_nuevo)), None
                                            )
                                            st.session_state["flash_tesoreria"] = (
                                                "success",
                                                f"{msg_ok} Comprobante adjuntado correctamente.",
                                            )
                                        else:
                                            st.session_state["flash_tesoreria"] = (
                                                "warning",
                                                f"{msg_ok} Sin embargo, el comprobante no se pudo subir: "
                                                f"{extraer_error_api(r_up)} "
                                                "Puedes subirlo abajo en Comprobante Digital Privado.",
                                            )
                                    except Exception as exc:
                                        st.session_state["flash_tesoreria"] = (
                                            "warning",
                                            f"{msg_ok} Sin embargo, falló la subida del comprobante: "
                                            f"{extraer_error_api(exc, 'Error de conexión.')} "
                                            "Puedes intentarlo abajo en Comprobante Digital Privado.",
                                        )
                                else:
                                    st.session_state["flash_tesoreria"] = ("success", msg_ok)
                                st.session_state["tes_form_ver"] = tes_ver + 1
                                st.cache_data.clear()
                                st.rerun()
                            else:
                                st.error(extraer_error_api(resp_p, "No se pudo registrar el pago."))
                else:
                    st.warning("Necesitas tener al menos un catequizando y un concepto de pago en el catálogo.")

        st.subheader("Historial de Pagos")
        data_pagos = api_get("/api/v1/tesoreria/pagos")
        if data_pagos is not None:
            lista_pagos = data_pagos.get("pagos", [])
            if lista_pagos:
                df_pagos = pd.DataFrame(lista_pagos)
                df_pagos["Comprobante"] = [etiqueta_adjunto(p) for p in lista_pagos]
                cols_ocultar = {"tiene_archivo", "archivo_nombre", "archivo_mime", "archivo_tamano"}
                df_pagos = df_pagos[[c for c in df_pagos.columns if c not in cols_ocultar]]

                p1, p2, p3, p4 = st.columns(4)
                conc_pagos = ["Todos"] + sorted(df_pagos["concepto"].unique().tolist())
                f_conc_p = p1.selectbox("Filtrar por Concepto:", conc_pagos, key="hist_p_conc")
                f_col_p = p2.selectbox("Filtrar por Colegio:", ["Todos"] + COLEGIOS_PARROQUIA, key="hist_p_col")
                f_grp_p = p3.selectbox("Filtrar por Grupo:", ["Todos"] + GRUPOS_OPCIONES, key="hist_p_grp")
                busq_pagos = p4.text_input("🔍 DNI, alumno o boleta:", key="busq_tabla_pagos")

                if f_conc_p != "Todos":
                    df_pagos = df_pagos[df_pagos["concepto"] == f_conc_p]
                if f_col_p != "Todos" and "colegio" in df_pagos.columns:
                    df_pagos = df_pagos[df_pagos["colegio"] == f_col_p]
                if f_grp_p != "Todos" and "grupo" in df_pagos.columns:
                    df_pagos = df_pagos[df_pagos["grupo"] == f_grp_p]
                if busq_pagos.strip():
                    q = busq_pagos.strip().lower()
                    df_pagos = df_pagos[df_pagos.apply(lambda row: _coincide_busqueda(row, q), axis=1)]

                st.metric("Total Recaudado (filtrado)", f"S/ {df_pagos['monto'].sum():.2f}")
                st.dataframe(df_pagos, use_container_width=True, hide_index=True)
                mostrar_botones_exportacion(df_pagos, "reporte_pagos", "Reporte de Tesoreria - Pagos")

                # --- COMPROBANTES DIGITALES SEPARADOS POR CATEQUIZANDO (COMO EN SECRETARÍA) ---
                st.divider()
                st.subheader("Consultar Pagos y Comprobante Digital por Catequizando")

                pagos_por_dni: dict[str, list[dict]] = {}
                for p in lista_pagos:
                    pagos_por_dni.setdefault(p["dni"], []).append(p)

                opciones_cat_comp = {}
                if lista_jovenes:
                    for j in lista_jovenes:
                        n_p = len(pagos_por_dni.get(j["DNI"], []))
                        etiq_n = f"{n_p} pago(s)" if n_p else "Sin pagos"
                        opciones_cat_comp[f"{j['Nombres']} {j['Apellidos']} (DNI: {j['DNI']}) — {etiq_n}"] = {
                            "dni": j["DNI"],
                            "nombre": f"{j['Nombres']} {j['Apellidos']}",
                        }
                else:
                    for dni_k, plist in pagos_por_dni.items():
                        nombre_k = plist[0].get("alumno", dni_k)
                        opciones_cat_comp[f"{nombre_k} (DNI: {dni_k}) — {len(plist)} pago(s)"] = {
                            "dni": dni_k,
                            "nombre": nombre_k,
                        }

                cat_pago_sel = selector_con_buscador(
                    "Catequizando a consultar",
                    opciones_cat_comp,
                    "consulta_pago_cat",
                    placeholder="Buscar por DNI, nombre o apellido...",
                )

                if cat_pago_sel:
                    dni_sel_p = cat_pago_sel["dni"]
                    pagos_alumno = pagos_por_dni.get(dni_sel_p, [])
                    if not pagos_alumno:
                        st.info("Este catequizando aún no tiene pagos registrados. Registra un pago arriba para adjuntar su comprobante.")
                    else:
                        df_p_alum = pd.DataFrame([
                            {
                                "ID": p["id_pago"],
                                "Concepto": p["concepto"],
                                "Boleta": p.get("codigo_boleta", "-"),
                                "Monto (S/)": p["monto"],
                                "Método": p["metodo_pago"],
                                "Comprobante": etiqueta_adjunto(p),
                                "Fecha y Hora": p.get("fecha_hora", "-"),
                                "Registrado por": p.get("registrado_por", "-"),
                            }
                            for p in pagos_alumno
                        ])
                        st.dataframe(df_p_alum, use_container_width=True, hide_index=True)

                        st.markdown("#### 📎 Comprobante Digital Privado (Cloudflare R2)")
                        opciones_comp_alum = {
                            f"{p['concepto']} | Boleta: {p.get('codigo_boleta', '-')} (S/ {float(p['monto']):.2f}) — "
                            f"{'Con archivo' if p.get('tiene_archivo') else 'Sin adjunto'}": p
                            for p in pagos_alumno
                        }
                        comp_lbl = st.selectbox(
                            "Selecciona el pago:",
                            list(opciones_comp_alum.keys()),
                            key=f"sel_comp_pago_{dni_sel_p}",
                        )
                        pago_arch_sel = opciones_comp_alum[comp_lbl]
                        mostrar_visor_adjunto_r2(
                            tipo_recurso="pago",
                            id_registro=pago_arch_sel["id_pago"],
                            meta_archivo=pago_arch_sel,
                            r2_ok=r2_ok,
                            puede_ed=puede_ed,
                            puede_del=puede_del,
                            key_prefix="tes",
                            bloqueado_cuota=r2_bloqueado,
                        )

                if puede_del:
                    st.divider()
                    with st.expander("🗑️ Anular / Eliminar un Pago"):
                        opciones_pagos = {
                            f"ID {p['id_pago']} - {p['alumno']} (DNI: {p['dni']}) | {p['concepto']} | Boleta: {p.get('codigo_boleta', '-')} (S/ {p['monto']})": p["id_pago"]
                            for p in lista_pagos
                        }
                        id_pago_sel = selector_con_buscador(
                            "Pago a anular",
                            opciones_pagos,
                            "del_pago",
                            placeholder="Buscar por DNI, alumno, concepto, boleta o ID...",
                        )
                        if id_pago_sel:
                            conf_del = st.checkbox(
                                "Confirmo que deseo anular definitivamente este pago (y su comprobante digital, si existe).",
                                key=f"chk_del_pago_{id_pago_sel}",
                            )
                            if conf_del and st.button("Anular Pago Seleccionado", key="btn_del_pago"):
                                r_del = api_delete(f"/api/v1/tesoreria/pagos/{id_pago_sel}", timeout=15)
                                if r_del.status_code == 200:
                                    st.session_state.get("r2_links_activos", {}).pop(
                                        ("pago", int(id_pago_sel)), None
                                    )
                                    st.cache_data.clear()
                                    st.session_state["flash_tesoreria"] = ("success", "Pago anulado correctamente.")
                                    st.rerun()
                                else:
                                    st.error(extraer_error_api(r_del, "No se pudo anular el pago."))
            else:
                st.info("Aún no hay pagos registrados.")
        else:
            st.error("No se pudo cargar el historial de pagos.")