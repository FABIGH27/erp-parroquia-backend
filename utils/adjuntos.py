import streamlit as st
from utils.api import (
    API_URL,
    ahora_peru,
    api_delete,
    api_get_raw,
    auth_headers,
    extraer_error_api,
    get_http_session,
)

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_PREVIEWS_SESION = 3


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


def _detectar_ext_y_mime_bytes(contenido: bytes) -> tuple[str, str]:
    if contenido.startswith(b"%PDF-"):
        return "pdf", "application/pdf"
    if contenido.startswith(b"\xff\xd8\xff"):
        return "jpg", "image/jpeg"
    if contenido.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "image/png"
    if len(contenido) >= 12 and contenido[:4] == b"RIFF" and contenido[8:12] == b"WEBP":
        return "webp", "image/webp"
    return "bin", "application/octet-stream"


def preparar_archivo_para_envio(
    archivo_obj,
    *,
    es_camara: bool = False,
    prefijo_camara: str = "foto",
) -> tuple[str, bytes, str]:
    contenido = archivo_obj.getvalue()
    ext_real, mime_real = _detectar_ext_y_mime_bytes(contenido)
    if es_camara:
        stamp = ahora_peru().strftime("%Y%m%d_%H%M%S")
        ext_final = ext_real if ext_real != "bin" else "jpg"
        mime_final = mime_real if mime_real != "application/octet-stream" else "image/jpeg"
        return f"{prefijo_camara}_{stamp}.{ext_final}", contenido, mime_final
    nombre = getattr(archivo_obj, "name", None) or f"archivo.{ext_real}"
    mime = getattr(archivo_obj, "type", None) or mime_real
    return nombre, contenido, mime


def selector_captura_adjunto(
    *,
    key_prefix: str,
    etiqueta_archivo: str = "Archivo digital (máx. 5 MB: PDF, JPG, PNG o WEBP)",
    etiqueta_camara: str = "Tomar foto del documento / boleta",
    prefijo_camara: str = "foto",
):
    modo = st.radio(
        "Origen del archivo digital:",
        ["📁 Subir archivo", "📷 Tomar foto ahora"],
        horizontal=True,
        key=f"modo_cap_{key_prefix}",
    )
    if modo == "📷 Tomar foto ahora":
        st.caption("Usa la cámara del celular o computadora para fotografiar el documento al instante.")
        foto = st.camera_input(etiqueta_camara, key=f"cam_{key_prefix}")
        if foto is not None:
            return foto, True
        return None, True

    archivo = st.file_uploader(
        etiqueta_archivo,
        type=["pdf", "jpg", "jpeg", "png", "webp"],
        key=f"file_{key_prefix}",
    )
    return archivo, False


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
            f"/api/v1/tesoreria/pagos/{id_registro}/archivo-contenido",
        )
    return (
        f"/api/v1/secretaria/expedientes/{id_registro}/archivo",
        f"/api/v1/secretaria/expedientes/{id_registro}/archivo-contenido",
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
    ruta_archivo, ruta_contenido = _rutas_recurso(tipo_recurso, id_registro)
    cache_previews = st.session_state.setdefault("r2_links_activos", {})
    clave_preview = (tipo_recurso, int(id_registro))
    sustantivo = "comprobante" if tipo_recurso == "pago" else "archivo"
    etq_boton_ver = (
        "👁️ Ver / descargar comprobante"
        if tipo_recurso == "pago"
        else "👁️ Ver / descargar archivo"
    )
    flash_key = f"flash_adjunto_{key_prefix}_{tipo_recurso}_{id_registro}"
    confirm_key = f"confirm_del_{key_prefix}_{tipo_recurso}_{id_registro}"
    ver_up_key = f"ver_up_{key_prefix}_{tipo_recurso}_{id_registro}"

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
        preview_activo = cache_previews.get(clave_preview)

        c1, c2, c3 = st.columns([1.8, 1.3, 1.2])
        if c1.button(
            etq_boton_ver,
            type="primary",
            key=f"btn_ver_{key_prefix}_{tipo_recurso}_{id_registro}",
            disabled=not r2_ok,
        ):
            try:
                with st.spinner("Cargando archivo desde almacenamiento privado..."):
                    r_bin = api_get_raw(ruta_contenido, timeout=30)
                if r_bin.status_code == 200:
                    while len(cache_previews) >= MAX_PREVIEWS_SESION:
                        clave_vieja = next(iter(cache_previews))
                        cache_previews.pop(clave_vieja, None)
                    mime_resp = (
                        r_bin.headers.get("content-type", "").split(";")[0].strip()
                        or meta_archivo.get("archivo_mime")
                        or "application/octet-stream"
                    )
                    cache_previews[clave_preview] = {
                        "bytes": r_bin.content,
                        "mime": mime_resp,
                        "nombre": meta_archivo.get("archivo_nombre") or sustantivo,
                    }
                    preview_activo = cache_previews[clave_preview]
                else:
                    st.error(extraer_error_api(r_bin, f"No se pudo cargar el {sustantivo}."))
            except Exception as exc:
                st.error(
                    extraer_error_api(
                        exc,
                        f"No se pudo conectar con el servidor para cargar el {sustantivo}.",
                    )
                )

        if preview_activo and c2.button(
            "🙈 Ocultar vista previa",
            key=f"btn_ocultar_{key_prefix}_{tipo_recurso}_{id_registro}",
        ):
            cache_previews.pop(clave_preview, None)
            st.rerun()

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
                        cache_previews.pop(clave_preview, None)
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

        if preview_activo and preview_activo.get("bytes"):
            mime_prev = (preview_activo.get("mime") or "").lower()
            nombre_prev = preview_activo.get("nombre") or sustantivo
            if mime_prev.startswith("image/"):
                st.image(
                    preview_activo["bytes"],
                    caption=nombre_prev,
                    use_container_width=True,
                )
            else:
                st.info(f"Documento PDF listo para descargar: **{nombre_prev}**")

            st.download_button(
                label=f"⬇️ Descargar {nombre_prev}",
                data=preview_activo["bytes"],
                file_name=nombre_prev,
                mime=mime_prev or "application/octet-stream",
                use_container_width=True,
                key=f"dl_priv_{key_prefix}_{tipo_recurso}_{id_registro}",
            )
            st.caption(
                "🔒 Acceso privado autenticado (sin enlaces externos compartibles). "
                "Al ocultar la vista previa o cerrar sesión se elimina de memoria."
            )
    else:
        st.caption(f"Sin {sustantivo} digital adjunto.")

    if puede_ed and r2_ok:
        if bloqueado_cuota:
            st.caption("Subida deshabilitada temporalmente: se alcanzó el límite de seguridad de almacenamiento.")
        else:
            st.markdown("**Subir, reemplazar o tomar foto ahora (máx. 5 MB)**")
            ver_up = st.session_state.get(ver_up_key, 0)
            archivo_up, es_cam = selector_captura_adjunto(
                key_prefix=f"visor_{key_prefix}_{tipo_recurso}_{id_registro}_{ver_up}",
                etiqueta_archivo="Formatos: PDF, JPG, PNG o WEBP (las imágenes grandes se optimizan sin afectar texto)",
                etiqueta_camara=f"Tomar foto del {sustantivo}",
                prefijo_camara="boleta" if tipo_recurso == "pago" else "expediente",
            )
            marcar_ent = False
            if tipo_recurso == "expediente":
                marcar_ent = st.checkbox(
                    "Marcar documento como 'Entregado' al subir",
                    value=(estado_doc_actual != "Entregado"),
                    key=f"mark_{key_prefix}_{id_registro}",
                )
            if archivo_up is not None and st.button(
                f"☁️ Guardar {sustantivo} privado",
                type="primary",
                key=f"btn_up_{key_prefix}_{tipo_recurso}_{id_registro}",
            ):
                if getattr(archivo_up, "size", 0) > MAX_UPLOAD_BYTES:
                    st.error("El archivo supera el tamaño máximo permitido (5 MB).")
                else:
                    nombre_env, bytes_env, mime_env = preparar_archivo_para_envio(
                        archivo_up,
                        es_camara=es_cam,
                        prefijo_camara="boleta" if tipo_recurso == "pago" else "expediente",
                    )
                    data_form = (
                        {"marcar_entregado": str(marcar_ent).lower()}
                        if tipo_recurso == "expediente"
                        else None
                    )
                    try:
                        with st.spinner("Optimizando y subiendo a Cloudflare R2..."):
                            r_up = get_http_session().post(
                                f"{API_URL}{ruta_archivo}",
                                files={"archivo": (nombre_env, bytes_env, mime_env)},
                                data=data_form,
                                headers=auth_headers(),
                                timeout=60,
                            )
                        if r_up.status_code in (200, 201):
                            st.session_state.pop(confirm_key, None)
                            cache_previews.pop(clave_preview, None)
                            st.session_state[ver_up_key] = ver_up + 1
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