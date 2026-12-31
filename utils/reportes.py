from io import BytesIO
import pandas as pd
import qrcode
import streamlit as st
from fpdf import FPDF
from utils.api import ahora_peru

_REEMPLAZOS_PDF = {
    "—": "-",
    "–": "-",
    "•": "|",
    "“": '"',
    "”": '"',
    "‘": "'",
    "’": "'",
    "…": "...",
    "✅": "[OK]",
    "⏰": "[T]",
    "❌": "[X]",
    "📎": "[Adj]",
    "\u00a0": " ",
}

_COLS_TEXTO_EXCEL = {
    "dni",
    "boleta",
    "codigo_boleta",
    "celular",
    "celular joven",
    "celular_joven",
    "celular apoderado 1",
    "celular_apoderado_1",
    "celular apoderado 2",
    "celular_apoderado_2",
}


def _limpiar_texto_pdf(texto) -> str:
    if texto is None or (isinstance(texto, float) and texto != texto):
        return ""
    s = str(texto)
    for orig, rep in _REEMPLAZOS_PDF.items():
        if orig in s:
            s = s.replace(orig, rep)
    return s.encode("latin-1", "replace").decode("latin-1")


def _ajustar_texto_ancho(pdf: FPDF, texto, ancho_max_mm: float) -> str:
    limpio = _limpiar_texto_pdf(texto).replace("\n", " ").replace("\r", " ")
    if pdf.get_string_width(limpio) <= ancho_max_mm:
        return limpio
    recortado = limpio
    while recortado and pdf.get_string_width(recortado + "..") > ancho_max_mm:
        recortado = recortado[:-1]
    return (recortado + "..") if recortado else ""


@st.cache_data(ttl=60, show_spinner=False)
def generar_excel(df: pd.DataFrame) -> bytes:
    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Reporte")
        if not df.empty:
            ws = writer.sheets["Reporte"]
            for idx_col, nombre_col in enumerate(df.columns, start=1):
                if str(nombre_col).strip().lower() in _COLS_TEXTO_EXCEL:
                    for row_idx in range(2, len(df) + 2):
                        cell = ws.cell(row=row_idx, column=idx_col)
                        if cell.value is not None:
                            cell.value = str(cell.value)
                        cell.number_format = "@"
    return output.getvalue()


@st.cache_data(ttl=60, show_spinner=False)
def generar_pdf(df: pd.DataFrame, titulo: str) -> bytes:
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=False)
    margen_x = 10
    margen_inf = 12
    pdf.set_margins(margen_x, 10, margen_x)
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 9, _limpiar_texto_pdf(f"ERP Parroquial - {titulo}"), align="C")
    pdf.ln(9)

    pdf.set_font("Helvetica", "", 8.5)
    pdf.cell(0, 5.5, f"Generado el: {ahora_peru().strftime('%d/%m/%Y %H:%M')}", align="C")
    pdf.ln(8)

    columnas = list(df.columns)
    if not columnas:
        pdf.set_font("Helvetica", "I", 9)
        pdf.cell(0, 8, "Sin columnas para mostrar.", align="C")
        return bytes(pdf.output())

    n_cols = len(columnas)
    ancho_util = 297 - (margen_x * 2)
    ancho_col = ancho_util / n_cols

    if n_cols >= 12:
        tam_fuente = 5.8
    elif n_cols >= 9:
        tam_fuente = 6.6
    elif n_cols >= 7:
        tam_fuente = 7.2
    else:
        tam_fuente = 8.0

    alto_header = 7.0
    alto_fila = 5.8
    ancho_texto = max(ancho_col - 2.0, 2.0)

    def _dibujar_encabezado():
        pdf.set_font("Helvetica", "B", tam_fuente)
        pdf.set_fill_color(230, 230, 230)
        for col in columnas:
            txt = _ajustar_texto_ancho(pdf, col, ancho_texto)
            pdf.cell(ancho_col, alto_header, txt, border=1, fill=True, align="C")
        pdf.ln(alto_header)

    _dibujar_encabezado()

    if df.empty:
        pdf.set_font("Helvetica", "I", 8.5)
        pdf.cell(ancho_util, 8, "Sin registros para mostrar.", border=1, align="C")
        return bytes(pdf.output())

    pdf.set_font("Helvetica", "", tam_fuente)
    for _, fila in df.iterrows():
        if pdf.get_y() + alto_fila > pdf.h - margen_inf:
            pdf.add_page()
            _dibujar_encabezado()
            pdf.set_font("Helvetica", "", tam_fuente)
        for col in columnas:
            valor = _ajustar_texto_ancho(pdf, fila[col], ancho_texto)
            pdf.cell(ancho_col, alto_fila, valor, border=1, align="L")
        pdf.ln(alto_fila)

    return bytes(pdf.output())


def mostrar_botones_exportacion(df: pd.DataFrame, nombre_base: str, titulo_pdf: str):
    c1, c2, _ = st.columns([1, 1, 3])
    fecha = ahora_peru().strftime("%Y%m%d")
    with c1:
        st.download_button(
            label="📊 Descargar Excel",
            data=generar_excel(df),
            file_name=f"{nombre_base}_{fecha}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key=f"xlsx_{nombre_base}",
        )
    with c2:
        st.download_button(
            label="📄 Descargar PDF",
            data=generar_pdf(df, titulo_pdf),
            file_name=f"{nombre_base}_{fecha}.pdf",
            mime="application/pdf",
            key=f"pdf_{nombre_base}",
        )


def _tam_fuente_nombre(texto: str) -> float:
    largo = len(texto)
    if largo > 30:
        return 6.2
    if largo > 20:
        return 7.0
    return 8.0


def _dibujar_carnet(pdf: FPDF, x: float, y: float, alumno: dict):
    ancho, alto = 85, 54

    pdf.set_draw_color(160, 160, 160)
    pdf.set_line_width(0.3)
    pdf.rect(x, y, ancho, alto)

    # Franja superior roja
    pdf.set_fill_color(170, 24, 24)
    pdf.rect(x, y, ancho, 11, style="F")

    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.set_xy(x, y + 2.5)
    pdf.cell(ancho, 6, _limpiar_texto_pdf("PARROQUIA - CONFIRMACION"), align="C")

    qr_token = str(alumno.get("QR Token") or f"CAT-{alumno.get('DNI', '')}").strip()
    img_qr = qrcode.make(qr_token)
    buf_qr = BytesIO()
    img_qr.save(buf_qr, format="PNG")
    buf_qr.seek(0)
    pdf.image(buf_qr, x=x + 3, y=y + 14, w=34, h=34)

    nombres = _limpiar_texto_pdf(str(alumno.get("Nombres") or "").upper().strip())
    apellidos = _limpiar_texto_pdf(str(alumno.get("Apellidos") or "").upper().strip())
    dni_txt = _limpiar_texto_pdf(str(alumno.get("DNI") or "-").strip())

    # Nombres y Apellidos avanzan dinámicamente en Y para evitar superposición
    pdf.set_text_color(20, 20, 20)
    pdf.set_xy(x + 39, y + 15)
    pdf.set_font("Helvetica", "B", _tam_fuente_nombre(nombres))
    pdf.multi_cell(43, 3.8, nombres)

    y_ape = max(pdf.get_y() + 1.2, y + 24)
    y_ape = min(y_ape, y + 30)
    pdf.set_xy(x + 39, y_ape)
    pdf.set_font("Helvetica", "", _tam_fuente_nombre(apellidos))
    pdf.multi_cell(43, 3.8, apellidos)

    y_dni = max(pdf.get_y() + 1.5, y + 37)
    y_dni = min(y_dni, y + 40)
    pdf.set_xy(x + 39, y_dni)
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(43, 4.5, f"DNI: {dni_txt}")

    pdf.set_xy(x + 39, y_dni + 4.8)
    pdf.set_font("Helvetica", "", 7)
    pdf.set_text_color(100, 100, 100)
    pdf.cell(43, 4, _ajustar_texto_ancho(pdf, qr_token, 42))


def generar_carnet_individual_pdf(alumno: dict) -> bytes:
    pdf = FPDF(orientation="P", unit="mm", format=(85, 54))
    pdf.set_auto_page_break(False)
    pdf.add_page()
    _dibujar_carnet(pdf, 0, 0, alumno)
    return bytes(pdf.output())


def generar_carnets_bloque_pdf(lista_alumnos: list) -> bytes:
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(False)

    pos_x = [15, 110]
    pos_y = [11, 67, 123, 179, 235]

    for idx, alumno in enumerate(lista_alumnos):
        pos_en_hoja = idx % 10
        if pos_en_hoja == 0:
            pdf.add_page()
        col = pos_en_hoja % 2
        fila = pos_en_hoja // 2
        _dibujar_carnet(pdf, pos_x[col], pos_y[fila], alumno)

    return bytes(pdf.output())