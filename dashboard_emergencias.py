import io
import os
import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import A3, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
)

def generar_pdf_a3_institucional(
    k, kp, cur, f_ini, f_fin, p_ini, p_fin, nombre_periodo,
    meta, var_n, alertas, top_proc, top_share, par, gp, det_alertas,
    instituciones, cols_def, total_cargados
) -> bytes:
    
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A3),          # A3 Horizontal
        leftMargin=12 * mm, rightMargin=12 * mm,
        topMargin=12 * mm, bottomMargin=12 * mm,
        title="Informe Ejecutivo Emergencias GRRD",
        author="Sistema de Despacho GRRD",
    )

    # Paleta de colores basada en index.html
    C_BG = colors.HexColor("#0f172a")       # Fondo oscuro
    C_CARD = colors.HexColor("#1e293b")     # Tarjetas
    C_BORDER = colors.HexColor("#334155")   # Bordes
    C_ACCENT = colors.HexColor("#38bdf8")   # Azul cielo
    C_TEXT = colors.HexColor("#f8fafc")     # Blanco humo
    C_MUTED = colors.HexColor("#94a3b8")    # Gris texto secundario
    C_RED = colors.HexColor("#ef4444")      # Rojo alerta

    styles = getSampleStyleSheet()
    
    # Estilos personalizados
    title_style = ParagraphStyle(
        "TitleDark", parent=styles["Heading1"], 
        fontName="Helvetica-Bold", fontSize=18, 
        textColor=C_ACCENT, spaceAfter=2
    )
    subtitle_style = ParagraphStyle(
        "SubtitleDark", parent=styles["Normal"], 
        fontName="Helvetica", fontSize=9, 
        textColor=C_MUTED
    )
    h2_style = ParagraphStyle(
        "H2Dark", parent=styles["Heading2"], 
        fontName="Helvetica-Bold", fontSize=12, 
        textColor=C_TEXT, spaceBefore=10, spaceAfter=6,
        borderPadding=4, borderColor=C_BORDER, borderWidth=1
    )
    body_style = ParagraphStyle(
        "BodyDark", parent=styles["Normal"], 
        fontName="Helvetica", fontSize=8.5, 
        textColor=C_TEXT, leading=11
    )

    story = []

    # --- 1. Encabezado y Logo ---
    logo_element = ""
    if os.path.exists("logo_municipal.png"):
        logo_element = Image("logo_municipal.png", width=20*mm, height=20*mm)
    else:
        # SVG simulado en texto si no hay imagen
        logo_element = Paragraph("<b>🚨 GRRD</b>", ParagraphStyle("logo", fontSize=20, textColor=C_RED, alignment=2))

    header_data = [
        [
            Paragraph("🚨 EMERGENCIAS LAS CONDES — INFORME EJECUTIVO", title_style),
            logo_element
        ],
        [
            Paragraph(f"Período: <b>{f_ini:%d/%m/%Y}</b> → <b>{f_fin:%d/%m/%Y}</b> ({nombre_periodo}) | Comparación: {p_ini:%d/%m/%Y} → {p_fin:%d/%m/%Y} | Meta: {meta:g} min", subtitle_style),
            ""
        ]
    ]
    header_table = Table(header_data, colWidths=[250*mm, 30*mm])
    header_table.setStyle(TableStyle([
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        ('ALIGN', (1,0), (1,0), 'RIGHT'),
        ('LINEBELOW', (0,1), (-1,1), 2, C_ACCENT),
        ('BOTTOMPADDING', (0,1), (-1,1), 8),
    ]))
    story.append(header_table)
    story.append(Spacer(1, 5 * mm))

    # --- 2. Resumen Ejecutivo ---
    delta_str = f"{var_n:+.0f}% vs. anterior" if not pd.isna(var_n) else "Sin período anterior"
    resumen_text = (
        f"<b>{k['n']} informes</b> ({delta_str}). "
        f"Respuesta mediana <b>{fmt(k['med'], ' min', 1)}</b> (p90 {fmt(k['p90'], ' min', 1)}); "
        f"<b>{fmt(k['dentro'], '%', 0)}</b> dentro de meta; "
        f"datos completos <b>{fmt(k['comp'], '%', 0)}</b>. "
        f"Procedimiento dominante: <b>{top_proc}</b> ({top_share:.0f}%)."
    )
    
    resumen_table = Table([[Paragraph(resumen_text, body_style)]], colWidths=[280*mm])
    resumen_table.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,-1), C_CARD),
        ('BOX', (0,0), (-1,-1), 1, C_BORDER),
        ('LINEBEFORE', (0,0), (0,-1), 4, C_ACCENT), # Línea azul a la izquierda
        ('TOPPADDING', (0,0), (-1,-1), 10),
        ('BOTTOMPADDING', (0,0), (-1,-1), 10),
        ('LEFTPADDING', (0,0), (-1,-1), 12),
    ]))
    story.append(resumen_table)
    story.append(Spacer(1, 4 * mm))

    # --- 3. Alertas ---
    story.append(Paragraph("Alertas Operativas", h2_style))
    for nivel, texto in alertas:
        bg_color = {1: "#451a03", 2: "#431407", 3: "#422006", 0: "#14532d"}.get(nivel, "#1e293b")
        border_color = {1: C_RED, 2: colors.HexColor("#f97316"), 3: colors.HexColor("#eab308"), 0: colors.HexColor("#22c55e")}.get(nivel, C_BORDER)
        txt_color = {1: colors.HexColor("#fca5a5"), 2: colors.HexColor("#fdba74"), 3: colors.HexColor("#fde047"), 0: colors.HexColor("#86efac")}.get(nivel, C_TEXT)
        
        # Limpiar emojis para reportlab y aplicar color
        limpio = _alerta_a_texto(nivel, texto)
        p = Paragraph(f'<font color="{txt_color.hexval()}">{limpio}</font>', body_style)
        t = Table([[p]], colWidths=[280*mm])
        t.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,-1), colors.HexColor(bg_color)),
            ('BOX', (0,0), (-1,-1), 1, border_color),
            ('TOPPADDING', (0,0), (-1,-1), 6),
            ('BOTTOMPADDING', (0,0), (-1,-1), 6),
            ('LEFTPADDING', (0,0), (-1,-1), 10),
        ]))
        story.append(t)
        story.append(Spacer(1, 2 * mm))

    story.append(Spacer(1, 2 * mm))

    # --- 4. KPIs ---
    story.append(Paragraph("Indicadores Clave (KPIs)", h2_style))
    
    kpi_data = [
        ["Informes", "Respuesta mediana", "Dentro de meta", "Duración mediana", "Datos completos"],
        [
            f"{k['n']}\n({delta_txt(var_n, '%')})",
            f"{fmt(k['med'], ' min', 1)}\n(Meta: ≤ {meta:g})",
            f"{fmt(k['dentro'], '%')}\n(Meta: ≥ 90%)",
            f"{fmt(k['dur'], ' min')}\n(Llegada → Término)",
            f"{fmt(k['comp'], '%')}\n(Meta: ≥ 90%)"
        ]
    ]
    
    kpi_table = Table(kpi_data, colWidths=[56*mm]*5)
    kpi_style = [
        ('BACKGROUND', (0,0), (-1,0), C_CARD),
        ('TEXTCOLOR', (0,0), (-1,0), C_ACCENT),
        ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
        ('FONTSIZE', (0,0), (-1,0), 9),
        ('ALIGN', (0,0), (-1,-1), 'CENTER'),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        
        ('BACKGROUND', (0,1), (-1,1), C_BG),
        ('TEXTCOLOR', (0,1), (-1,1), C_TEXT),
        ('FONTNAME', (0,1), (-1,1), 'Helvetica-Bold'),
        ('FONTSIZE', (0,1), (-1,1), 14),
        ('TOPPADDING', (0,1), (-1,1), 12),
        ('BOTTOMPADDING', (0,1), (-1,1), 12),
        
        ('BOX', (0,0), (-1,-1), 1, C_BORDER),
        ('INNERGRID', (0,0), (-1,-1), 1, C_BORDER),
    ]
    # Pintar de rojo el KPI de datos completos si es bajo
    if k['comp'] < 90:
        kpi_style.append(('TEXTCOLOR', (4,1), (4,1), C_RED))
        
    kpi_table.setStyle(TableStyle(kpi_style))
    story.append(kpi_table)
    story.append(Spacer(1, 4 * mm))

    # --- 5. Tablas (Top Procedimientos y Tiempos) ---
    story.append(Paragraph("Análisis por Procedimiento", h2_style))
    
    def build_table_data(df, headers, aligns):
        data = [[Paragraph(f"<b>{h}</b>", body_style) for h in headers]]
        for _, row in df.iterrows():
            fila = []
            for i, col in enumerate(df.columns):
                val = row[col]
                if isinstance(val, float): val = f"{val:.1f}"
                fila.append(Paragraph(str(val), body_style))
            data.append(fila)
        return data

    def get_table_style():
        return TableStyle([
            ('BACKGROUND', (0,0), (-1,0), C_CARD),
            ('TEXTCOLOR', (0,0), (-1,0), C_ACCENT),
            ('ALIGN', (0,0), (-1,-1), 'CENTER'),
            ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
            ('INNERGRID', (0,0), (-1,-1), 0.5, C_BORDER),
            ('BOX', (0,0), (-1,-1), 1, C_BORDER),
            ('TOPPADDING', (0,0), (-1,-1), 5),
            ('BOTTOMPADDING', (0,0), (-1,-1), 5),
            ('ROWBACKGROUNDS', (0,1), (-1,-1), [C_BG, C_CARD]),
            ('TEXTCOLOR', (0,1), (-1,-1), C_TEXT),
        ])

    # Preparar data
    par_df = par[['proc', 'n', 'acum']].copy()
    par_data = build_table_data(par_df, ["#", "Procedimiento", "Informes", "% Acum"], [0,0,1,1])

    gp_df = gp[['procedimiento_limpio', 'mediana', 'casos']].copy()
    gp_df['alerta'] = gp_df['mediana'].apply(lambda x: "SÍ" if x > meta else "NO")
    gp_data = build_table_data(gp_df, ["Procedimiento", "Mediana (min)", "Casos", "> Meta"], [0,1,1,1])

    # Crear tablas lado a lado
    t_par = Table(par_data, colWidths=[10*mm, 85*mm, 20*mm, 20*mm])
    t_par.setStyle(get_table_style())
    
    t_gp = Table(gp_data, colWidths=[85*mm, 25*mm, 15*mm, 15*mm])
    t_gp.setStyle(get_table_style())

    # Grid para ponerlas lado a lado
    grid_tables = Table([[t_par, t_gp]], colWidths=[140*mm, 140*mm])
    grid_tables.setStyle(TableStyle([('VALIGN', (0,0), (-1,-1), 'TOP'), ('LEFTPADDING', (1,0), (1,0), 10)]))
    story.append(grid_tables)
    story.append(Spacer(1, 4 * mm))

    # --- 6. Top 10 Casos Fuera de Meta ---
    story.append(Paragraph("Top 10 Casos Fuera de Meta", h2_style))
    if not det_alertas.empty:
        det_df = det_alertas[['fecha_informe', 'procedimiento_limpio', 'direccion', 'hora_inicio', 'hora_llegada', 'resp_min', 'turno']].copy()
        det_data = build_table_data(det_df, ["Fecha", "Procedimiento", "Dirección", "Inicio", "Llegada", "Resp (min)", "Turno"], [1,0,0,1,1,1,1])
        t_det = Table(det_data, colWidths=[22*mm, 55*mm, 75*mm, 20*mm, 20*mm, 22*mm, 32*mm])
        t_det.setStyle(get_table_style())
        story.append(t_det)
    else:
        story.append(Paragraph("No hay casos fuera de meta en el período.", body_style))
        
    story.append(Spacer(1, 4 * mm))

    # --- 7. Instituciones y Notas ---
    inst_data = build_table_data(instituciones, ["Institución", "% de informes"], [0,1]) if not instituciones.empty else [["Sin datos"]]
    t_inst = Table(inst_data, colWidths=[80*mm, 40*mm])
    t_inst.setStyle(get_table_style())

    notas_text = (
        f"<b>Respuesta:</b> {cols_def['ini']} → {cols_def['lle']}. "
        f"<b>Duración:</b> {cols_def['lle']} → {cols_def['fin']}. "
        f"00:00, vacíos y 'Sin Datos' cuentan como faltante. "
        f"Se excluyen respuestas > {MAX_RESP_MIN} min y duraciones > {MAX_DUR_MIN} min. "
        f"Medianas y p90 en lugar de promedios. "
        f"Período anterior = mismos {len(cur)} días inmediatamente antes. "
        f"{total_cargados:,} informes cargados desde Supabase."
    )
    t_notas = Table([[Paragraph(notas_text, body_style)]], colWidths=[140*mm])
    t_notas.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,-1), C_CARD),
        ('BOX', (0,0), (-1,-1), 1, C_BORDER),
        ('TOPPADDING', (0,0), (-1,-1), 8),
        ('BOTTOMPADDING', (0,0), (-1,-1), 8),
        ('LEFTPADDING', (0,0), (-1,-1), 8),
    ]))

    grid_footer = Table([[t_inst, t_notas]], colWidths=[140*mm, 140*mm])
    grid_footer.setStyle(TableStyle([('VALIGN', (0,0), (-1,-1), 'TOP'), ('LEFTPADDING', (1,0), (1,0), 10)]))
    story.append(grid_footer)

    # --- Generar PDF ---
    def add_bg(canvas, doc):
        canvas.saveState()
        canvas.setFillColor(C_BG)
        canvas.rect(0, 0, landscape(A3)[0], landscape(A3)[1], fill=1, stroke=0)
        canvas.setFont('Helvetica', 7)
        canvas.setFillColor(C_MUTED)
        canvas.drawString(12*mm, 6*mm, "Generado por el Sistema de Despacho GRRD")
        canvas.drawRightString(landscape(A3)[0] - 12*mm, 6*mm, f"Página {doc.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=add_bg, onLaterPages=add_bg)
    return buffer.getvalue()