import streamlit as st
from utils.api import (
    API_URL,
    api_delete,
    api_get_raw,
    auth_headers,
    extraer_error_api,
    get_http_session,
)

MAX_UPLOAD_BYTES = 5 * 1024 * 1024


def formatear_tamano(num_bytes) -> str:
    if not num_bytes:
        return "-"
    kb = float(num_bytes) / 1024.0
    if kb < 1024:
        return f"{kb:.1f} KB"
    return f"{kb / 1024.0:.2f} MB"


def etiqueta_adjunto(meta: dict) -> str:
    if meta.get("tiene_archivo"):
        nombre = meta.get("archivo_nombre") or "archivo"
        return f"📎 {nombre} ({formatear_tamano(meta.get('archivo_tamano'))})"
    return "Sin adjunto"


def mostrar_barra_cuota_r2(r2_estado: dict | None):
    if not r2_estado:
        return
    if not r2_estado.get("configurado", False):
        st.warning(
            "☁️ El almacenamiento privado **Cloudflare R2** aún no tiene sus variables cargadas en Render."
        )
        return

    usado = float(r2_estado.get("usado_gb", 0.0))
    limite = float(r2_estado.get("limite_gb", 8.0))
    pct = max(0.0, min(100.0, float(r2_estado.get("porcentaje", 0.0))))

    st.progress(
        pct / 100.0,
        text=(
            f"☁️ Almacenamiento privado R2: {usado:.3f} GB / {limite:.1f} GB "
            f"({pct:.1f}%) — compresión segura activa"
        ),
    )
    if r2_estado.get("bloqueado"):
        st.error(
            f"Se alcanzó el tope de seguridad de {limite:.1f} GB. "
            "No se admitirán nuevas subidas hasta archivar o eliminar archivos antiguos."
        )
    elif r2_estado.get("en_aviso"):
        st.warning(
            f"Uso elevado de almacenamiento ({usado:.2f} GB de {limite:.1f} GB). "
            "Conviene respaldar y depurar promociones antiguas pronto."
        )


def _rutas_recurso(tipo_recurso: str, id_registro: int) -> tuple[str, str]:
    if tipo_recurso == "pago":
        return (
            f"/api/v1/tesoreria/pagos/{id_registro}/archivo",
            f"/api/v1/tesoreria/pagos/{id_registro}/archivo-url",
        )
    return (
        f"/api/v1/secretaria/expedientes/{id_registro}/archivo",
        f"/api/v1/secretaria/expedientes/{id_registro}/archivo-url",
    )


def mostrar_visor_adjunto_r2(
    *,
    tipo_recurso: str,  # "expediente" o "pago"
    id_registro: int,
    meta_archivo: dict,
    r2_ok: bool,
    puede_ed: bool = False,
    puede_del: bool = False,
    key_prefix: str = "r2",
    estado_doc_actual: str | None = None,
    bloqueado_cuota: bool = False,
):
    ruta_archivo, ruta_url = _rutas_recurso(tipo_recurso, id_registro)
    cache_links = st.session_state.setdefault("r2_links_activos", {})
    clave_link = (tipo_recurso, int(id_registro))
    sustantivo = "comprobante" if tipo_recurso == "pago" else "archivo"
    etq_boton_ver = (
        "🔗 Ver / descargar comprobante"
        if tipo_recurso == "pago"
        else "🔗 Generar enlace temporal"
    )
    flash_key = f"flash_adjunto_{key_prefix}_{tipo_recurso}_{id_registro}"
    confirm_key = f"confirm_del_{key_prefix}_{tipo_recurso}_{id_registro}"

    flash = st.session_state.pop(flash_key, None)
    if flash:
        nivel, texto = flash
        if nivel == "success":
            st.success(texto)
        elif nivel == "warning":
            st.warning(texto)
        else:
            st.error(texto)

    if meta_archivo.get("tiene_archivo"):
        st.caption(
            f"Archivo actual: **{meta_archivo.get('archivo_nombre') or sustantivo}** • "
            f"{formatear_tamano(meta_archivo.get('archivo_tamano'))} • "
            f"`{meta_archivo.get('archivo_mime') or '-'}`"
        )
        c1, c2, c3 = st.columns([1.2, 1.6, 1.2])
        forzar_dl = c1.checkbox(
            "Forzar descarga",
            value=False,
            key=f"chk_dl_{key_prefix}_{tipo_recurso}_{id_registro}",
        )
        if c2.button(
            etq_boton_ver,
            type="primary",
            key=f"btn_url_{key_prefix}_{tipo_recurso}_{id_registro}",
            disabled=not r2_ok,
        ):
            try:
                r_url = api_get_raw(
                    ruta_url,
                    params={"descargar": str(forzar_dl).lower()},
                    timeout=15,
                )
                if r_url.status_code == 200:
                    data_url = r_url.json()
                    if isinstance(data_url, dict) and data_url.get("url"):
                        data_url["forzar_dl"] = forzar_dl
                        cache_links[clave_link] = data_url
                    else:
                        st.error("El servidor no devolvió un enlace válido.")
                else:
                    st.error(extraer_error_api(r_url, "No se pudo generar el enlace temporal."))
            except Exception as exc:
                st.error(
                    extraer_error_api(
                        exc,
                        "No se pudo conectar con el servidor para generar el enlace.",
                    )
                )

        if puede_del and c3.button(
            f"🗑️ Quitar {sustantivo}",
            key=f"btn_del_{key_prefix}_{tipo_recurso}_{id_registro}",
        ):
            st.session_state[confirm_key] = True

        if puede_del and st.session_state.get(confirm_key):
            st.warning(f"¿Confirmas eliminar definitivamente este {sustantivo} del almacenamiento privado?")
            cd1, cd2, _ = st.columns([1.2, 1.2, 2.6])
            if cd1.button(
                "Sí, eliminar",
                type="primary",
                key=f"btn_del_si_{key_prefix}_{tipo_recurso}_{id_registro}",
            ):
                try:
                    r_da = api_delete(ruta_archivo, timeout=20)
                    if r_da.status_code == 200:
                        st.session_state.pop(confirm_key, None)
                        cache_links.pop(clave_link, None)
                        st.cache_data.clear()
                        st.session_state[flash_key] = (
                            "success",
                            f"{sustantivo.capitalize()} eliminado correctamente.",
                        )
                        st.rerun()
                    else:
                        st.error(extraer_error_api(r_da, f"No se pudo eliminar el {sustantivo}."))
                except Exception as exc:
                    st.error(
                        extraer_error_api(
                            exc,
                            f"No se pudo conectar con el servidor para eliminar el {sustantivo}.",
                        )
                    )
            if cd2.button(
                "Cancelar",
                key=f"btn_del_no_{key_prefix}_{tipo_recurso}_{id_registro}",
            ):
                st.session_state.pop(confirm_key, None)
                st.rerun()

        link_activo = cache_links.get(clave_link)
        if link_activo:
            mime_link = (link_activo.get("archivo_mime") or "").lower()
            mins = max(1, int(link_activo.get("expira_en_seg", 600)) // 60)
            if mime_link.startswith("image/") and not link_activo.get("forzar_dl"):
                st.image(
                    link_activo["url"],
                    caption=link_activo.get("archivo_nombre", sustantivo),
                    use_container_width=True,
                )
            st.link_button(
                f"📄 Abrir / Descargar: {link_activo.get('archivo_nombre', sustantivo)}",
                link_activo["url"],
                use_container_width=True,
            )
            st.caption(
                f"🔒 Enlace privado temporal (vigente ~{mins} min). "
                "No lo compartas fuera del equipo autorizado."
            )
    else:
        st.caption(f"Sin {sustantivo} digital adjunto.")

    if puede_ed and r2_ok:
        if bloqueado_cuota:
            st.caption("Subida deshabilitada temporalmente: se alcanzó el límite de seguridad de almacenamiento.")
        else:
            st.markdown("**Subir o reemplazar foto / PDF (máx. 5 MB)**")
            archivo_up = st.file_uploader(
                "Formatos: PDF, JPG, PNG o WEBP (las imágenes grandes se optimizan sin afectar texto)",
                type=["pdf", "jpg", "jpeg", "png", "webp"],
                key=f"up_{key_prefix}_{tipo_recurso}_{id_registro}",
            )
            marcar_ent = False
            if tipo_recurso == "expediente":
                marcar_ent = st.checkbox(
                    "Marcar documento como 'Entregado' al subir",
                    value=(estado_doc_actual != "Entregado"),
                    key=f"mark_{key_prefix}_{id_registro}",
                )
            if archivo_up is not None and st.button(
                f"☁️ Subir {sustantivo} privado",
                type="primary",
                key=f"btn_up_{key_prefix}_{tipo_recurso}_{id_registro}",
            ):
                if getattr(archivo_up, "size", 0) > MAX_UPLOAD_BYTES:
                    st.error("El archivo supera el tamaño máximo permitido (5 MB).")
                else:
                    data_form = (
                        {"marcar_entregado": str(marcar_ent).lower()}
                        if tipo_recurso == "expediente"
                        else None
                    )
                    try:
                        with st.spinner("Optimizando y subiendo a Cloudflare R2..."):
                            r_up = get_http_session().post(
                                f"{API_URL}{ruta_archivo}",
                                files={
                                    "archivo": (
                                        archivo_up.name,
                                        archivo_up.getvalue(),
                                        archivo_up.type or "application/octet-stream",
                                    )
                                },
                                data=data_form,
                                headers=auth_headers(),
                                timeout=60,
                            )
                        if r_up.status_code in (200, 201):
                            st.session_state.pop(confirm_key, None)
                            cache_links.pop(clave_link, None)
                            st.cache_data.clear()
                            st.session_state[flash_key] = (
                                "success",
                                f"{sustantivo.capitalize()} guardado correctamente.",
                            )
                            st.rerun()
                        else:
                            st.error(extraer_error_api(r_up, f"No se pudo subir el {sustantivo}."))
                    except Exception as exc:
                        st.error(
                            extraer_error_api(
                                exc,
                                f"No se pudo conectar con el servidor para subir el {sustantivo}.",
                            )
                        )