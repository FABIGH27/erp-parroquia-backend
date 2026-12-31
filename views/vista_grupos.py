import pandas as pd
import streamlit as st
from utils.api import (
    COLEGIOS_PARROQUIA,
    GRUPOS_OPCIONES,
    LETRAS_AZ,
    SALONES_OPCIONES,
    api_get,
    api_put,
    aviso_solo_lectura,
    es_anio_historico,
    extraer_error_api,
    puede_escribir,
)
from utils.estilos import mostrar_encabezado_modulo
from utils.reportes import mostrar_botones_exportacion


def _letra_inicial(apellido: str) -> str:
    limpio = (apellido or "").strip().upper()
    if not limpio:
        return "A"
    c = limpio[0]
    reemplazos = {"Á": "A", "É": "E", "Í": "I", "Ó": "O", "Ú": "U", "Ü": "U", "Ñ": "N"}
    return reemplazos.get(c, c)


def mostrar_grupos():
    mostrar_encabezado_modulo(
        "Asignación de Grupos y Salones",
        "Organiza a los catequizandos por rangos de letras (A–Z) según su apellido o ajústalos manualmente.",
        "assets/paloma.jpg",
    )

    flash = st.session_state.pop("flash_grupos", None)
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
        aviso_solo_lectura("Grupos y Salones")

    puede_ed = puede_escribir("grupos") and not solo_lectura_hist

    lista_j = api_get("/api/v1/catequizandos") or []

    if not lista_j:
        st.info("Aún no hay catequizandos registrados.")
        return

    colegio_sel = st.selectbox("1. Selecciona el Colegio:", COLEGIOS_PARROQUIA, key="asig_colegio")
    alumnos_col = [j for j in lista_j if j.get("Colegio") == colegio_sel]
    alumnos_col.sort(key=lambda x: (x.get("Apellidos", "").upper(), x.get("Nombres", "").upper()))

    st.info(f"**{colegio_sel}** tiene actualmente **{len(alumnos_col)}** catequizandos registrados.")

    if not alumnos_col:
        return

    df_ed = pd.DataFrame([
        {
            "ID": a["ID"],
            "DNI": a["DNI"],
            "Apellidos": a["Apellidos"],
            "Nombres": a["Nombres"],
            "Grupo": a.get("Grupo") if a.get("Grupo") in GRUPOS_OPCIONES else "Sin asignar",
            "Salón": a.get("Salón") if a.get("Salón") in SALONES_OPCIONES else "Sin asignar",
        }
        for a in alumnos_col
    ])

    if not puede_ed:
        st.dataframe(df_ed, use_container_width=True, hide_index=True)
        mostrar_botones_exportacion(
            df_ed,
            f"grupos_salones_{colegio_sel.lower().replace(' ', '_')}",
            f"Grupos y Salones - {colegio_sel}",
        )
        return

    tab_az, tab_manual = st.tabs([
        "🔤 Asignación por Rangos de Letras (A–Z)",
        "✏️ Ajuste Manual Rápido (Tabla)",
    ])

    # --- PESTAÑA 1: POR RANGOS DE LETRAS (A-Z) ---
    with tab_az:
        c_modo, c_cant = st.columns(2)
        tipo_asig = c_modo.radio(
            "¿Qué deseas asignar?",
            ["Grupo (A, B, C, D)", "Salón (1, 2, 3, 4)"],
            horizontal=True,
            key="asig_tipo_az",
        )
        cant_bloques = c_cant.selectbox(
            "¿En cuántos bloques dividir?",
            [1, 2, 3, 4],
            index=0,
            key="asig_cant_az",
        )

        es_grupo = tipo_asig.startswith("Grupo")
        lista_etiquetas = (
            ["Grupo A", "Grupo B", "Grupo C", "Grupo D", "Grupo Único"]
            if es_grupo
            else ["Salón 1", "Salón 2", "Salón 3", "Salón 4"]
        )

        cortes_default = {
            1: [("A", "Z")],
            2: [("A", "M"), ("N", "Z")],
            3: [("A", "G"), ("H", "P"), ("Q", "Z")],
            4: [("A", "F"), ("G", "L"), ("M", "R"), ("S", "Z")],
        }[cant_bloques]

        st.markdown("**Define el grupo/salón y el rango de letras (según la inicial del Apellido):**")
        rangos_config = []
        rango_invalido = False
        letras_usadas: set[str] = set()
        hay_cruce = False

        for idx in range(cant_bloques):
            r1, r2, r3, r4 = st.columns([1.4, 1, 1, 1.4])
            etiq = r1.selectbox(
                "Grupo" if es_grupo else "Salón",
                lista_etiquetas,
                index=4 if (es_grupo and cant_bloques == 1) else idx,
                key=f"az_etiq_{es_grupo}_{cant_bloques}_{idx}",
            )
            ini_def, fin_def = cortes_default[idx]
            l_ini = r2.selectbox(
                "Desde",
                LETRAS_AZ,
                index=LETRAS_AZ.index(ini_def),
                key=f"az_ini_{cant_bloques}_{idx}",
            )
            l_fin = r3.selectbox(
                "Hasta",
                LETRAS_AZ,
                index=LETRAS_AZ.index(fin_def),
                key=f"az_fin_{cant_bloques}_{idx}",
            )

            idx_ini = LETRAS_AZ.index(l_ini)
            idx_fin = LETRAS_AZ.index(l_fin)
            if idx_ini > idx_fin:
                rango_invalido = True
                coinciden = []
            else:
                letras_bloque = set(LETRAS_AZ[idx_ini : idx_fin + 1])
                if letras_usadas & letras_bloque:
                    hay_cruce = True
                letras_usadas |= letras_bloque
                coinciden = [
                    a for a in alumnos_col
                    if l_ini <= _letra_inicial(a.get("Apellidos", "")) <= l_fin
                ]

            r4.metric("Jóvenes en rango", len(coinciden))
            rangos_config.append((etiq, l_ini, l_fin, coinciden))

        if rango_invalido:
            st.warning("En uno de los bloques la letra 'Desde' es posterior a 'Hasta'. Ajusta el rango antes de aplicar.")
        elif hay_cruce:
            st.warning("Hay letras repetidas entre dos o más bloques. Ajústalos para que no se pisen entre sí.")

        if st.button(
            "💾 Aplicar Asignación por Letras",
            type="primary",
            key="btn_aplicar_az",
            disabled=(rango_invalido or hay_cruce),
        ):
            payload = []
            for etiq, _, _, lista_rango in rangos_config:
                for a in lista_rango:
                    item = {"id_cateq": a["ID"]}
                    if es_grupo:
                        item["grupo"] = etiq
                    else:
                        item["salon"] = etiq
                    payload.append(item)

            if not payload:
                st.warning("No hay jóvenes dentro de los rangos seleccionados.")
            else:
                r_mas = api_put(
                    "/api/v1/admin/catequizandos/asignar-masivo",
                    json=payload,
                    timeout=30,
                )
                if r_mas.status_code == 200:
                    st.cache_data.clear()
                    st.session_state["flash_grupos"] = (
                        "success",
                        r_mas.json().get("mensaje", "Asignación aplicada correctamente."),
                    )
                    st.rerun()
                else:
                    st.error(extraer_error_api(r_mas, "No se pudo aplicar la asignación."))

    # --- PESTAÑA 2: AJUSTE MANUAL TIPO EXCEL ---
    with tab_manual:
        st.caption("Cambia directamente el Grupo o Salón de cualquier joven y presiona Guardar.")
        df_editado = st.data_editor(
            df_ed,
            use_container_width=True,
            hide_index=True,
            disabled=["ID", "DNI", "Apellidos", "Nombres"],
            column_config={
                "Grupo": st.column_config.SelectboxColumn("Grupo", options=GRUPOS_OPCIONES, required=True),
                "Salón": st.column_config.SelectboxColumn("Salón", options=SALONES_OPCIONES, required=True),
            },
            key=f"editor_gs_{colegio_sel}",
        )

        if st.button("💾 Guardar Cambios Manuales", type="primary", key="btn_guardar_gs_manual"):
            orig_map = {
                int(row["ID"]): (row["Grupo"], row["Salón"])
                for _, row in df_ed.iterrows()
            }
            payload_man = [
                {
                    "id_cateq": int(row["ID"]),
                    "grupo": row["Grupo"],
                    "salon": row["Salón"],
                }
                for _, row in df_editado.iterrows()
                if orig_map.get(int(row["ID"])) != (row["Grupo"], row["Salón"])
            ]
            if not payload_man:
                st.info("No se detectaron cambios para guardar.")
            else:
                r_man = api_put(
                    "/api/v1/admin/catequizandos/asignar-masivo",
                    json=payload_man,
                    timeout=30,
                )
                if r_man.status_code == 200:
                    st.cache_data.clear()
                    st.session_state["flash_grupos"] = (
                        "success",
                        r_man.json().get("mensaje", "Cambios guardados correctamente."),
                    )
                    st.rerun()
                else:
                    st.error(extraer_error_api(r_man, "No se pudieron guardar los cambios."))