import io
import os
import base64
from weasyprint import HTML

def generar_pdf_a3_institucional(
    k, kp, cur, f_ini, f_fin, p_ini, p_fin, nombre_periodo,
    meta, var_n, alertas, top_proc, top_share, par, gp, det_alertas,
    instituciones, cols_def, total_cargados
) -> bytes:
    
    # --- 1. Cargar Logo (SVG por defecto o PNG si existe) ---
    logo_tag = """
    <svg width="60" height="60" viewBox="0 0 100 100" xmlns="http://www.w3.org/2000/svg">
        <rect width="100" height="100" rx="20" fill="#1e293b" stroke="#38bdf8" stroke-width="4"/>
        <path d="M50 20 L20 80 L80 80 Z" fill="#ef4444" />
        <circle cx="50" cy="55" r="8" fill="#f8fafc" />
        <rect x="46" y="65" width="8" height="10" fill="#f8fafc" />
    </svg>
    """
    if os.path.exists("logo_municipal.png"):
        with open("logo_municipal.png", "rb") as image_file:
            logo_base64 = base64.b64encode(image_file.read()).decode('utf-8')
            logo_tag = f'<img src="data:image/png;base64,{logo_base64}" style="height: 60px; object-fit: contain;">'

    # --- 2. Helper para Tablas estilo Dashboard Oscuro ---
    def crear_tabla_html(df, columnas, alineaciones):
        if df.empty: return "<p>Sin datos</p>"
        html = "<table class='data-table'><thead><tr>"
        for col in columnas:
            html += f"<th>{col}</th>"
        html += "</tr></thead><tbody>"
        for _, row in df.iterrows():
            html += "<tr>"
            for i, col in enumerate(columnas):
                val = row[col]
                if isinstance(val, float):
                    val = f"{val:.1f}"
                html += f"<td style='text-align: {alineaciones[i]};'>{val}</td>"
            html += "</tr>"
        html += "</tbody></table>"
        return html

    # --- 3. Preparar Datos ---
    def _delta(actual, previo, sufijo, dec=0):
        if kp is None or pd.isna(actual) or pd.isna(previo):
            return "—"
        return f"{actual - previo:+.{dec}f}{sufijo}"

    # KPIs
    kpi_html = f"""
    <table class="kpi-table">
        <thead>
            <tr>
                <th>Informes</th>
                <th>Respuesta mediana</th>
                <th>Dentro de meta</th>
                <th>Duración mediana</th>
                <th>Datos completos</th>
            </tr>
        </thead>
        <tbody>
            <tr>
                <td><strong>{k['n']}</strong><br><small>{delta_txt(var_n, '%')}</small></td>
                <td><strong>{fmt(k['med'], ' min', 1)}</strong><br><small>Meta: ≤ {meta:g} min</small></td>
                <td><strong>{fmt(k['dentro'], '%')}</strong><br><small>Meta: ≥ 90%</small></td>
                <td><strong>{fmt(k['dur'], ' min')}</strong><br><small>Llegada → Término</small></td>
                <td class="{'text-alert' if k['comp'] < 90 else ''}"><strong>{fmt(k['comp'], '%')}</strong><br><small>Meta: ≥ 90%</small></td>
            </tr>
        </tbody>
    </table>
    """

    # Alertas
    alertas_html = ""
    for nivel, texto in alertas:
        clase = {1: "alerta-rojo", 2: "alerta-naranja", 3: "alerta-amarillo", 0: "alerta-verde"}.get(nivel, "")
        alertas_html += f'<div class="alerta-item {clase}">{_alerta_a_texto(nivel, texto)}</div>'

    # Tablas
    par.columns = ["Procedimiento", "Informes", "Acumulado %", "Etiqueta"]
    par_html = crear_tabla_html(par, ["Procedimiento", "Informes", "Acumulado %"], ["left", "center", "center"])

    gp.columns = ["Procedimiento", "Mediana (min)", "Casos", "Sobre Meta"]
    gp["Sobre Meta"] = gp["Mediana (min)"].apply(lambda x: "Sí" if x > meta else "No")
    gp_html = crear_tabla_html(gp, ["Procedimiento", "Mediana (min)", "Casos", "Sobre Meta"], ["left", "center", "center", "center"])

    det_alertas_html = ""
    if not det_alertas.empty:
        det_alertas_html = det_alertas[['fecha_informe', 'procedimiento_limpio', 'direccion', 'hora_inicio', 'hora_llegada', 'resp_min', 'turno']].copy()
        det_alertas_html.columns = ["Fecha", "Procedimiento", "Dirección", "Inicio", "Llegada", "Resp (min)", "Turno"]
        det_alertas_html = crear_tabla_html(det_alertas_html, list(det_alertas_html.columns), ["center", "left", "left", "center", "center", "center", "center"])

    inst_html = ""
    if instituciones is not None and not instituciones.empty:
        inst_html = crear_tabla_html(instituciones, ["inst", "pct"], ["left", "center"])

    # --- 4. Armar HTML con la Identidad Visual del Index.html ---
    html = f"""
    <!DOCTYPE html>
    <html lang="es">
    <head>
        <meta charset="UTF-8">
        <style>
            @page {{
                size: A3 landscape;
                margin: 12mm;
                background-color: #0f172a; /* Fondo oscuro del index */
                @bottom-right {{
                    content: "Generado por el Sistema de Despacho GRRD";
                    font-family: 'Segoe UI', sans-serif;
                    font-size: 8pt;
                    color: #64748b;
                }}
                @bottom-left {{
                    content: "Página " counter(page) " de " counter(pages);
                    font-family: 'Segoe UI', sans-serif;
                    font-size: 8pt;
                    color: #64748b;
                }}
            }}
            body {{
                font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
                color: #f8fafc;
                font-size: 9pt;
                line-height: 1.4;
                margin: 0;
                padding: 0;
            }}
            .header {{
                display: flex;
                justify-content: space-between;
                align-items: center;
                background: #020617;
                border: 1px solid #334155;
                border-radius: 8px;
                padding: 12px 16px;
                margin-bottom: 16px;
            }}
            .header h1 {{
                color: #38bdf8; /* Azul cielo del index */
                margin: 0;
                font-size: 18pt;
                letter-spacing: 0.5px;
            }}
            .header p {{
                margin: 4px 0 0 0;
                color: #94a3b8;
                font-size: 9pt;
            }}
            h2 {{
                color: #f8fafc;
                font-size: 13pt;
                border-bottom: 1px solid #334155;
                padding-bottom: 4px;
                margin-top: 16px;
                margin-bottom: 10px;
            }}
            .resumen {{
                background: #1e293b;
                border-left: 4px solid #38bdf8;
                border-radius: 6px;
                padding: 10px 14px;
                margin-bottom: 16px;
                font-size: 10pt;
                color: #cbd5e1;
            }}
            
            /* Alertas tipo tarjeta */
            .alerta-item {{
                padding: 8px 12px;
                margin-bottom: 6px;
                border-radius: 6px;
                font-weight: 600;
                font-size: 9.5pt;
            }}
            .alerta-rojo {{ background: #451a03; color: #fca5a5; border: 1px solid #ef4444; }}
            .alerta-naranja {{ background: #431407; color: #fdba74; border: 1px solid #f97316; }}
            .alerta-amarillo {{ background: #422006; color: #fde047; border: 1px solid #eab308; }}
            .alerta-verde {{ background: #14532d; color: #86efac; border: 1px solid #22c55e; }}

            /* Tablas estilo index.html */
            table.kpi-table {{
                width: 100%;
                border-collapse: collapse;
                text-align: center;
                margin-bottom: 16px;
                border-radius: 6px;
                overflow: hidden;
            }}
            table.kpi-table th {{
                background: #1e293b;
                color: #38bdf8;
                padding: 10px;
                font-size: 10pt;
                border-bottom: 2px solid #334155;
            }}
            table.kpi-table td {{
                background: #0f172a;
                border: 1px solid #334155;
                padding: 12px;
            }}
            table.kpi-table td strong {{
                font-size: 18pt;
                color: #f8fafc;
            }}
            table.kpi-table td small {{
                color: #94a3b8;
                font-size: 8pt;
            }}
            table.kpi-table td.text-alert strong {{
                color: #ef4444;
            }}
            
            table.data-table {{
                width: 100%;
                border-collapse: collapse;
                margin-bottom: 16px;
                border-radius: 6px;
                overflow: hidden;
                border: 1px solid #334155;
            }}
            table.data-table th {{
                background: #1e293b;
                color: #38bdf8;
                padding: 8px;
                font-size: 8.5pt;
                text-align: left;
                border-bottom: 1px solid #334155;
            }}
            table.data-table td {{
                padding: 6px 8px;
                font-size: 8.5pt;
                background: #0f172a;
                border-bottom: 1px solid #1e293b;
                color: #cbd5e1;
            }}
            table.data-table tr:nth-child(even) td {{
                background: #020617;
            }}

            /* Grid para las tablas lado a lado */
            .grid-2 {{
                display: grid;
                grid-template-columns: 1fr 1fr;
                gap: 20px;
            }}
            .footer {{
                background: #1e293b;
                border: 1px solid #334155;
                border-radius: 6px;
                padding: 12px;
                font-size: 8pt;
                color: #94a3b8;
            }}
            .footer h2 {{
                color: #38bdf8;
                border-bottom: none;
                margin-top: 0;
                font-size: 11pt;
            }}
        </style>
    </head>
    <body>
        <!-- HEADER -->
        <div class="header">
            <div>
                <h1>🚨 EMERGENCIAS LAS CONDES — INFORME EJECUTIVO</h1>
                <p>Período: <strong>{f_ini:%d/%m/%Y}</strong> → <strong>{f_fin:%d/%m/%Y}</strong> ({nombre_periodo}) &nbsp;|&nbsp; Comparación: {p_ini:%d/%m/%Y} → {p_fin:%d/%m/%Y} &nbsp;|&nbsp; Meta: {meta:g} min</p>
            </div>
            <div>
                {logo_tag}
            </div>
        </div>

        <!-- RESUMEN -->
        <div class="resumen">
            <strong>{k['n']} informes</strong> ({delta_txt(var_n, '% vs. anterior') or 'Sin período anterior'}). 
            Respuesta mediana <strong>{fmt(k['med'], ' min', 1)}</strong> (p90 {fmt(k['p90'], ' min', 1)}); 
            <strong>{fmt(k['dentro'], '%', 0)}</strong> dentro de meta; 
            datos completos <strong>{fmt(k['comp'], '%', 0)}</strong>. 
            Procedimiento dominante: <strong>{top_proc}</strong> ({top_share:.0f}%).
        </div>

        <!-- ALERTAS -->
        <h2>Alertas Operativas</h2>
        {alertas_html}

        <!-- KPIs -->
        <h2>Indicadores Clave (KPIs)</h2>
        {kpi_html}

        <!-- TABLAS EN GRID -->
        <div class="grid-2">
            <div>
                <h2>Top Procedimientos por Volumen</h2>
                {par_html}
            </div>
            <div>
                <h2>Tiempos de Respuesta por Procedimiento</h2>
                {gp_html}
            </div>
        </div>

        <h2>Top 10 Casos Fuera de Meta</h2>
        {det_alertas_html}

        <div class="grid-2">
            <div>
                <h2>Participación Institucional</h2>
                {inst_html}
            </div>
            <div class="footer">
                <h2>Notas Metodológicas</h2>
                <p>
                    <strong>Respuesta:</strong> {cols_def['ini']} → {cols_def['lle']}. <br>
                    <strong>Duración:</strong> {cols_def['lle']} → {cols_def['fin']}. <br>
                    `00:00`, vacíos y "Sin Datos" cuentan como faltante. <br>
                    Se excluyen respuestas > {MAX_RESP_MIN} min y duraciones > {MAX_DUR_MIN} min. <br>
                    Medianas y p90 en lugar de promedios. <br>
                    {total_cargados:,} informes cargados desde Supabase.
                </p>
            </div>
        </div>
    </body>
    </html>
    """

    # --- 5. Convertir a PDF ---
    pdf_bytes = HTML(string=html).write_pdf()
    return pdf_bytes