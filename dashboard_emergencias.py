"""
Dashboard Operativo — Informes de Emergencia (GRRD / CMU)

Fuente : Supabase, tabla `inf-emergencias`
Lectura: arriba semáforo + KPIs · centro tendencias · abajo detalle.

Definiciones (configurables en la barra lateral > Avanzado):
  Respuesta = hora_inicio  -> hora_llegada
  Duración  = hora_llegada -> hora_termino
  "00:00" y "Sin Datos" se tratan como dato faltante.

Credenciales: define SUPABASE_URL y SUPABASE_KEY en .streamlit/secrets.toml
(o como variables de entorno). Los valores por defecto del final de la sección
de configuración mantienen la app funcionando, pero conviene retirarlos del código.
"""
import io
import json
import os
import re
import urllib.error
import urllib.request
from datetime import timedelta

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

# --- Exportación PDF ---
from reportlab.lib import colors
from reportlab.lib.pagesizes import A3, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

st.set_page_config(
    page_title="Dashboard Emergencias GRRD",
    page_icon="🚨",
    layout="wide",
)

# ───────────────────────── Configuración ─────────────────────────
def _secreto(nombre: str, defecto: str) -> str:
    try:
        return st.secrets[nombre]
    except Exception:
        return os.environ.get(nombre, defecto)


SUPABASE_URL = _secreto("SUPABASE_URL", "https://pmcmcbyxqynzhkachyiz.supabase.co")
SUPABASE_KEY = _secreto(
    "SUPABASE_KEY",
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6"
    "InBtY21jYnl4cXluemhrYWNoeWl6Iiwicm9sZSI6ImFub24iLCJpYXQiOjE3ODUzNTMw"
    "NjEsImV4cCI6MjEwMDkyOTA2MX0.NRLgNctjDGHY71FcZK3gWU576xzRxV10qx_FuQm_jrw",
)

TABLA = "inf-emergencias"
PAGINA = 1000          # tope por request de Supabase
MAX_PAGINAS = 100      # 100.000 filas como máximo
ORDENES = [            # orden determinista para que la paginación no repita ni pierda filas
    "fecha_informe.desc,id.desc",
    "fecha_informe.desc,n_procedimiento.desc",
    "fecha_informe.desc",
]

SIN_DATO = ("Sin Datos", "00:00", "No")
DIAS = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
INSTITUCIONES = {
    "bomberos": "Bomberos",
    "carabineros": "Carabineros",
    "ambulancia": "Ambulancia",
    "emergencias": "Equipos de emergencia",
    "seguridad_publica": "Seguridad pública",
    "transito_recursos": "Tránsito",
}
PERIODOS = [
    "Últimos 7 días",
    "Últimos 30 días",
    "Últimos 90 días",
    "Mes actual",
    "Todo el historial",
    "Personalizado",
]
MIN_CASOS_PROC = 3     # mínimo de casos para comparar tiempos por procedimiento
MAX_RESP_MIN = 180     # respuestas mayores se consideran error de digitación
MAX_DUR_MIN = 720

# Paleta ejecutiva (tema oscuro GRRD)
AMBAR = "#f2a541"
TEAL = "#3bc9a8"
ROJO = "#ef5350"
GRIS = "#8a94a6"

COLS_TEXTO = [
    "direccion", "calzada", "transito", "pistas",
    "hora_inicio", "hora_llegada", "hora_creacion", "hora_termino",
    "t1", "t2", "seguridad_publica", "transito_recursos",
    "carabineros", "bomberos", "emergencias", "operador_cmu",
    "ambulancia", "profesional_medico", "direcciones_participantes",
    "descripcion", "nombre_archivo_pdf", "ruta_storage_pdf",
]

# --- Parámetros de exportación PDF ---
PDF_MARGEN_MM = 14
PDF_FONT_KPI = 9
PDF_FONT_TABLA = 7.5


# ───────────────────────── Datos ─────────────────────────
def _pedir(orden: str, offset: int) -> list:
    url = (
        f"{SUPABASE_URL}/rest/v1/{TABLA}?select=*&order={orden}"
        f"&limit={PAGINA}&offset={offset}"
    )
    req = urllib.request.Request(
        url,
        headers={
            "apikey": SUPABASE_KEY,
            "Authorization": f"Bearer {SUPABASE_KEY}",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


@st.cache_data(ttl=120, show_spinner="Consultando Supabase…")
def cargar_datos_supabase():
    """Descarga TODAS las filas paginando de a 1.000. Devuelve (df, truncado)."""
    lote, orden_ok = None, None
    for orden in ORDENES:
        try:
            lote = _pedir(orden, 0)
            orden_ok = orden
            break
        except urllib.error.HTTPError as e:
            if e.code != 400:      # 400 = columna de desempate inexistente
                raise
    if lote is None:
        raise RuntimeError("Supabase rechazó todas las variantes de ordenamiento.")

    filas = list(lote)
    pagina = 1
    while len(lote) == PAGINA and pagina < MAX_PAGINAS:
        lote = _pedir(orden_ok, pagina * PAGINA)
        filas.extend(lote)
        pagina += 1
    truncado = len(lote) == PAGINA
    return pd.DataFrame(filas), truncado


_HM = re.compile(r"(\d{1,2}):(\d{2})")


def a_minutos(serie: pd.Series) -> pd.Series:
    """'HH:MM' (o timestamp con hora) -> minutos desde medianoche. 00:00/inválido -> NaN."""
    ext = serie.astype(str).str.extract(_HM)
    h = pd.to_numeric(ext[0], errors="coerce")
    m = pd.to_numeric(ext[1], errors="coerce")
    mins = (h * 60 + m).where((h < 24) & (m < 60))
    return mins.where(mins > 0)


def diferencia(ini: pd.Series, fin: pd.Series, tope: int) -> pd.Series:
    d = fin - ini
    d = d.where(d >= 0, d + 1440)          # cruce de medianoche
    return d.where(d <= tope)


def turno(mins: pd.Series) -> pd.Series:
    h = mins // 60
    out = pd.Series("Sin hora", index=mins.index, dtype=object)
    out[(h >= 6) & (h < 14)] = "Mañana (06-14)"
    out[(h >= 14) & (h < 22)] = "Tarde (14-22)"
    out[(h >= 22) | (h < 6)] = "Noche (22-06)"
    out[mins.isna()] = "Sin hora"
    return out


def limpiar_df(df: pd.DataFrame, c_ini: str, c_lle: str, c_fin: str) -> pd.DataFrame:
    if df.empty:
        return df

    out = df.copy()
    fecha = pd.to_datetime(out.get("fecha_informe"), errors="coerce")
    if getattr(fecha.dt, "tz", None) is not None:
        fecha = fecha.dt.tz_localize(None)
    out["fecha_dt"] = fecha
    out["fecha_d"] = fecha.dt.normalize()

    if "procedimiento" not in out.columns:
        out["procedimiento"] = "Sin Datos"
    out["procedimiento_limpio"] = (
        out["procedimiento"]
        .fillna("Sin Datos")
        .astype(str)
        .str.replace(r"^Procedimiento\s*:\s*", "", regex=True)
        .str.strip()
    )

    for c in set(COLS_TEXTO + [c_ini, c_lle, c_fin]):
        if c not in out.columns:
            out[c] = "Sin Datos"
        else:
            out[c] = (
                out[c]
                .fillna("Sin Datos")
                .astype(str)
                .replace({"": "Sin Datos", "nan": "Sin Datos", "None": "Sin Datos"})
            )

    # Tiempos operativos
    m_ini, m_lle, m_fin = a_minutos(out[c_ini]), a_minutos(out[c_lle]), a_minutos(out[c_fin])
    out["ini_min"] = m_ini
    out["resp_min"] = diferencia(m_ini, m_lle, MAX_RESP_MIN)
    out["dur_min"] = diferencia(m_lle, m_fin, MAX_DUR_MIN)
    out["turno"] = turno(m_ini)
    return out


# ───────────────────────── Utilidades de presentación ─────────────────────────
def mostrar_grafico(chart):
    try:
        st.altair_chart(chart, width="stretch")
    except Exception:
        st.altair_chart(chart, use_container_width=True)


def mostrar_tabla(df, **kw):
    try:
        st.dataframe(df, width="stretch", hide_index=True, **kw)
    except Exception:
        st.dataframe(df, use_container_width=True, hide_index=True, **kw)


def titulo(texto: str):
    st.markdown(f"##### {texto}")


def pct_var(actual, previo):
    return (actual - previo) / previo * 100 if previo and previo > 0 else np.nan


def fmt(v, sufijo="", dec=0):
    return "s/d" if pd.isna(v) else f"{v:.{dec}f}{sufijo}"


def delta_txt(v, sufijo, dec=0):
    return None if pd.isna(v) else f"{v:+.{dec}f}{sufijo}"


def calcular_kpis(d: pd.DataFrame, meta: float) -> dict:
    n = len(d)
    r = d["resp_min"].dropna()
    return {
        "n": n,
        "med": r.median() if len(r) else np.nan,
        "p90": r.quantile(0.9) if len(r) else np.nan,
        "dentro": (r <= meta).mean() * 100 if len(r) else np.nan,
        "dur": d["dur_min"].median() if d["dur_min"].notna().any() else np.nan,
        "comp": (d["resp_min"].notna() & d["dur_min"].notna()).mean() * 100 if n else np.nan,
    }


def calcular_periodo(periodo, ref_ini, ref_fin, rango):
    if periodo.startswith("Últimos"):
        dias = int(periodo.split()[1])
        return ref_fin - timedelta(days=dias - 1), ref_fin
    if periodo == "Mes actual":
        return ref_fin.replace(day=1), ref_fin
    if periodo == "Todo el historial":
        return ref_ini, ref_fin
    return rango


def serie_bins(d: pd.DataFrame, freq: str, shift: pd.Timedelta, col=None) -> pd.Series:
    t = d.dropna(subset=["fecha_d"])
    if t.empty:
        return pd.Series(dtype=float)
    t = t.assign(f=t["fecha_d"] + shift).set_index("f").sort_index()
    r = t.resample(freq, closed="left", label="left")
    return r.size() if col is None else r[col].median()


def a_largo(s: pd.Series, nombre: str) -> pd.DataFrame:
    return s.rename("v").rename_axis("f").reset_index().assign(serie=nombre)


# ───────────────────────── Exportación PDF A3 ─────────────────────────
def _tabla_pdf(data, col_widths=None, header_bg="#1f3a5f", font_size=PDF_FONT_TABLA):
    """Tabla de reportlab con estilo corporativo."""
    t = Table(data, colWidths=col_widths, repeatRows=1)
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(header_bg)),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), font_size),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1),
                 [colors.white, colors.HexColor("#f4f6f8")]),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return t


def _alerta_a_texto(nivel: int, texto: str) -> str:
    """Quita emojis/markdown y antepone etiqueta de severidad."""
    etiqueta = {1: "CRÍTICO", 2: "ATENCIÓN", 3: "AVISO", 0: "OK"}.get(nivel, "INFO")
    limpio = (
        texto.replace("🔴", "").replace("🟠", "")
        .replace("🟡", "").replace("🟢", "")
        .replace("**", "").strip()
    )
    return f"[{etiqueta}] {limpio}"


def generar_pdf_a3(
    *,
    k: dict,
    kp: dict | None,
    cur: pd.DataFrame,
    prev: pd.DataFrame,
    f_ini,
    f_fin,
    p_ini,
    p_fin,
    nombre_periodo: str,
    meta: float,
    var_n: float,
    alertas: list,
    top_proc: str,
    top_share: float,
    par: pd.DataFrame,
    gp: pd.DataFrame,
    det_alertas: pd.DataFrame,
    instituciones: pd.DataFrame | None,
    cols_def: dict,
    total_cargados: int,
) -> bytes:
    """Construye el informe ejecutivo en PDF tamaño A3 horizontal."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A3),          # 420 x 297 mm horizontal
        leftMargin=PDF_MARGEN_MM * mm,
        rightMargin=PDF_MARGEN_MM * mm,
        topMargin=10 * mm,
        bottomMargin=10 * mm,
        title="Informe Ejecutivo Emergencias GRRD",
        author="Dashboard GRRD",
    )
    styles = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=styles["Heading1"], fontSize=18,
                        textColor=colors.HexColor("#1f3a5f"), spaceAfter=2)
    h2 = ParagraphStyle("h2", parent=styles["Heading2"], fontSize=12,
                        textColor=colors.HexColor("#1f3a5f"),
                        spaceBefore=6, spaceAfter=3)
    small = ParagraphStyle("small", parent=styles["Normal"], fontSize=7.5,
                           textColor=colors.HexColor("#555555"))
    body = ParagraphStyle("body", parent=styles["Normal"], fontSize=8.5, leading=10.5)

    story = []

    # --- Encabezado ---
    story.append(Paragraph("Informe Ejecutivo — Emergencias GRRD", h1))
    story.append(Paragraph(
        f"Período: <b>{f_ini:%d/%m/%Y}</b> → <b>{f_fin:%d/%m/%Y}</b> "
        f"({nombre_periodo}) &nbsp;|&nbsp; "
        f"Comparación: {p_ini:%d/%m/%Y} → {p_fin:%d/%m/%Y} &nbsp;|&nbsp; "
        f"Meta respuesta: {meta:g} min",
        small,
    ))
    story.append(Spacer(1, 3 * mm))

    # --- Resumen ejecutivo ---
    var_txt = f"{var_n:+.0f}% vs. anterior" if not pd.isna(var_n) else "sin período anterior"
    story.append(Paragraph(
        f"<b>{k['n']} informes</b> ({var_txt}). "
        f"Respuesta mediana <b>{fmt(k['med'], ' min', 1)}</b> "
        f"(p90 {fmt(k['p90'], ' min', 1)}); "
        f"<b>{fmt(k['dentro'], '%', 0)}</b> dentro de meta; "
        f"datos completos <b>{fmt(k['comp'], '%', 0)}</b>. "
        f"Procedimiento dominante: <b>{top_proc}</b> ({top_share:.0f}% de los casos).",
        body,
    ))
    story.append(Spacer(1, 2 * mm))

    # --- Alertas ---
    story.append(Paragraph("Alertas del período", h2))
    for nivel, texto in alertas:
        color = {1: "#c0392b", 2: "#e67e22", 3: "#b7950b", 0: "#27ae60"}.get(nivel, "#333333")
        story.append(Paragraph(
            f'<font color="{color}">●</font> {_alerta_a_texto(nivel, texto)}', body
        ))
    story.append(Spacer(1, 3 * mm))

    # --- KPIs ---
    story.append(Paragraph("KPIs clave", h2))
    filas = [["KPI", "Valor", "Δ vs. período previo", "Referencia"]]
    def _delta(actual, previo, sufijo, dec=0):
        if kp is None or pd.isna(actual) or pd.isna(previo):
            return "—"
        return f"{actual - previo:+.{dec}f}{sufijo}"
    filas += [
        ["Informes", f"{k['n']}", delta_txt(var_n, "%"), "—"],
        ["Respuesta mediana", fmt(k["med"], " min", 1), _delta(k["med"], kp and kp["med"], " min", 1), f"≤ {meta:g} min"],
        ["Dentro de meta", fmt(k["dentro"], "%"), _delta(k["dentro"], kp and kp["dentro"], " pp"), f"≥ 90%"],
        ["Duración mediana", fmt(k["dur"], " min"), _delta(k["dur"], kp and kp["dur"], " min", 1), "—"],
        ["Datos completos", fmt(k["comp"], "%"), _delta(k["comp"], kp and kp["comp"], " pp"), "≥ 90%"],
    ]
    story.append(_tabla_pdf(filas, col_widths=[60*mm, 40*mm, 55*mm, 40*mm], font_size=PDF_FONT_KPI))
    story.append(Spacer(1, 3 * mm))

    # --- Top procedimientos (volumen) ---
    if not par.empty:
        story.append(Paragraph("Top procedimientos por volumen", h2))
        data = [["#", "Procedimiento", "Informes", "% acumulado"]]
        for i, r in par.iterrows():
            data.append([i + 1, Paragraph(str(r["proc"]), body), int(r["n"]), f"{r['acum']:.0f}%"])
        story.append(_tabla_pdf(data, col_widths=[10*mm, 90*mm, 25*mm, 30*mm], font_size=PDF_FONT_TABLA))
        story.append(Spacer(1, 3 * mm))

    # --- Procedimientos por tiempo de respuesta ---
    if not gp.empty:
        story.append(Paragraph("Procedimientos por tiempo de respuesta (mediana)", h2))
        data = [["Procedimiento", "Mediana (min)", "Casos", "¿Sobre meta?"]]
        for _, r in gp.iterrows():
            data.append([
                Paragraph(str(r["procedimiento_limpio"]), body),
                f"{r['mediana']:.1f}",
                int(r["casos"]),
                "Sí" if r["mediana"] > meta else "No",
            ])
        story.append(_tabla_pdf(data, col_widths=[100*mm, 30*mm, 20*mm, 25*mm], font_size=PDF_FONT_TABLA))
        story.append(Spacer(1, 3 * mm))

    # --- Top incumplimientos ---
    if not det_alertas.empty:
        story.append(Paragraph("Top 10 casos fuera de meta", h2))
        data = [["Fecha", "Procedimiento", "Dirección", "Inicio", "Llegada", "Resp. (min)", "Turno"]]
        for _, r in det_alertas.iterrows():
            data.append([
                str(r.get("fecha_informe", ""))[:10],
                Paragraph(str(r.get("procedimiento_limpio", ""))[:60], body),
                Paragraph(str(r.get("direccion", ""))[:70], body),
                str(r.get("hora_inicio", "")),
                str(r.get("hora_llegada", "")),
                f"{r.get('resp_min', float('nan')):.1f}",
                str(r.get("turno", "")),
            ])
        story.append(_tabla_pdf(
            data,
            col_widths=[22*mm, 55*mm, 75*mm, 20*mm, 20*mm, 22*mm, 32*mm],
            font_size=PDF_FONT_TABLA,
        ))
        story.append(Spacer(1, 3 * mm))

    # --- Participación institucional ---
    if instituciones is not None and not instituciones.empty:
        story.append(Paragraph("Participación institucional (% de informes)", h2))
        data = [["Institución", "% de informes"]]
        for _, r in instituciones.iterrows():
            data.append([r["inst"], f"{r['pct']:.0f}%"])
        story.append(_tabla_pdf(data, col_widths=[90*mm, 40*mm], font_size=PDF_FONT_TABLA))
        story.append(Spacer(1, 3 * mm))

    # --- Notas metodológicas ---
    story.append(Paragraph("Notas metodológicas", h2))
    notas = (
        f"Respuesta = {cols_def['ini']} → {cols_def['lle']}. "
        f"Duración = {cols_def['lle']} → {cols_def['fin']}. "
        f"00:00, vacíos y 'Sin Datos' cuentan como faltante. "
        f"Se excluyen respuestas > {MAX_RESP_MIN} min y duraciones > {MAX_DUR_MIN} min. "
        f"Medianas y p90 en lugar de promedios. "
        f"Período anterior = mismos {len(cur)} días inmediatamente antes. "
        f"{total_cargados:,} informes cargados desde Supabase."
    )
    story.append(Paragraph(notas, small))

    doc.build(story)
    return buffer.getvalue()


# ───────────────────────── Carga ─────────────────────────
st.title("🚨 Dashboard Operativo — Informes de Emergencia (GRRD)")

try:
    df_raw, truncado = cargar_datos_supabase()
except Exception as e:
    st.error(f"Error al consultar Supabase: {e}")
    st.stop()

if df_raw.empty:
    st.warning("No se encontraron registros en `inf-emergencias`.")
    st.stop()

if truncado:
    st.warning(
        f"Se alcanzó el límite de {MAX_PAGINAS * PAGINA:,} filas: puede haber informes antiguos sin cargar."
    )

# ───────────────────────── Barra lateral ─────────────────────────
st.sidebar.header("Filtros")
c_per = st.sidebar.container()
c_fil = st.sidebar.container()
c_meta = st.sidebar.container()
c_adv = st.sidebar.expander("Avanzado")
c_btn = st.sidebar.container()

KEYS_FILTROS = ("f_periodo", "f_rango", "f_proc", "f_turno", "f_dir", "f_op", "f_solo")


def limpiar_filtros():
    for k in KEYS_FILTROS:
        st.session_state.pop(k, None)


with c_meta:
    st.markdown("**Metas y alertas**")
    META = st.number_input("Meta de respuesta (min)", min_value=1.0, value=10.0, step=1.0, key="meta")
    UMBRAL_CRECIMIENTO = st.number_input("Alerta si un procedimiento sube (%)", min_value=5, value=25, step=5)
    UMBRAL_COMPLETITUD = st.number_input("Mínimo de datos completos (%)", min_value=10, value=90, step=5)

# Definición de tiempos (editable)
opciones_hora = list(dict.fromkeys(
    [c for c in df_raw.columns if c.startswith("hora_")]
    + [c for c in ("t1", "t2") if c in df_raw.columns]
    + ["hora_inicio", "hora_llegada", "hora_termino"]
))


def _idx(nombre):
    return opciones_hora.index(nombre) if nombre in opciones_hora else 0


with c_adv:
    st.caption("Definición de tiempos")
    COL_INI = st.selectbox("Inicio", opciones_hora, index=_idx("hora_inicio"), key="c_ini")
    COL_LLE = st.selectbox("Llegada", opciones_hora, index=_idx("hora_llegada"), key="c_lle")
    COL_FIN = st.selectbox("Término", opciones_hora, index=_idx("hora_termino"), key="c_fin")

df = limpiar_df(df_raw, COL_INI, COL_LLE, COL_FIN)

fechas_validas = df["fecha_d"].dropna()
if fechas_validas.empty:
    st.warning("Ningún informe tiene una fecha válida en `fecha_informe`.")
    st.stop()
sin_fecha = int(df["fecha_d"].isna().sum())
ref_ini, ref_fin = fechas_validas.min().date(), fechas_validas.max().date()

with c_per:
    periodo = st.selectbox("Período", PERIODOS, index=1, key="f_periodo")
    rango = None
    if periodo == "Personalizado":
        sel = st.date_input(
            "Rango", value=(ref_ini, ref_fin), min_value=ref_ini, max_value=ref_fin, key="f_rango"
        )
        if isinstance(sel, (tuple, list)) and len(sel) == 2:
            rango = tuple(sel)
        else:
            st.info("Selecciona fecha de inicio y de término.")
            rango = (ref_ini, ref_fin)
f_ini, f_fin = calcular_periodo(periodo, ref_ini, ref_fin, rango)
n_dias = (f_fin - f_ini).days + 1
p_fin = f_ini - timedelta(days=1)
p_ini = p_fin - timedelta(days=n_dias - 1)

with c_fil:
    procs_sel = st.multiselect(
        "Procedimiento", sorted(df["procedimiento_limpio"].unique().tolist()), key="f_proc"
    )
    turnos_sel = st.multiselect(
        "Turno", ["Mañana (06-14)", "Tarde (14-22)", "Noche (22-06)"], key="f_turno"
    )
    texto_dir = st.text_input("Dirección contiene…", key="f_dir")

with c_adv:
    st.caption("Supervisión interna")
    operadores = sorted([x for x in df["operador_cmu"].unique().tolist() if x not in SIN_DATO])
    ops_sel = st.multiselect("Operador CMU", operadores, key="f_op")

with c_btn:
    st.button("Limpiar filtros", on_click=limpiar_filtros)
    if st.button("Actualizar datos"):
        st.cache_data.clear()
        st.rerun()

# ───────────────────────── Aplicar filtros ─────────────────────────
base = df
if procs_sel:
    base = base[base["procedimiento_limpio"].isin(procs_sel)]
if turnos_sel:
    base = base[base["turno"].isin(turnos_sel)]
if texto_dir.strip():
    base = base[base["direccion"].str.contains(texto_dir.strip(), case=False, regex=False)]
if ops_sel:
    base = base[base["operador_cmu"].isin(ops_sel)]

cur = base[(base["fecha_d"] >= pd.Timestamp(f_ini)) & (base["fecha_d"] <= pd.Timestamp(f_fin))]
prev = base[(base["fecha_d"] >= pd.Timestamp(p_ini)) & (base["fecha_d"] <= pd.Timestamp(p_fin))]
hay_prev = len(prev) > 0 and periodo != "Todo el historial"

nombre_periodo = (
    periodo if periodo not in ("Personalizado",)
    else f"{f_ini:%d/%m/%Y} a {f_fin:%d/%m/%Y}"
)
st.caption(
    f"{nombre_periodo} · {f_ini:%d/%m/%Y} → {f_fin:%d/%m/%Y} · "
    f"comparado con {p_ini:%d/%m/%Y} → {p_fin:%d/%m/%Y}"
    + (f" · {sin_fecha} informes sin fecha válida excluidos" if sin_fecha else "")
)

if cur.empty:
    st.warning("No hay informes para el período y filtros seleccionados.")
    st.stop()

k = calcular_kpis(cur, META)
kp = calcular_kpis(prev, META) if hay_prev else None

# ───────────────────────── 1. Semáforo + titular ─────────────────────────
vc = cur["procedimiento_limpio"].value_counts()
top_proc, top_share = vc.index[0], vc.iloc[0] / len(cur) * 100
var_n = pct_var(k["n"], kp["n"]) if kp else np.nan

partes = [f"**{nombre_periodo}: {k['n']} informes**"]
partes[0] += f" ({var_n:+.0f}% vs. período anterior)" if not pd.isna(var_n) else " (sin período anterior para comparar)"
if pd.isna(k["med"]):
    partes.append("No hay horas válidas para calcular tiempos de respuesta.")
else:
    estado = "sobre" if k["med"] > META else "dentro de"
    partes.append(f"Respuesta mediana **{k['med']:.0f} min**, {estado} la meta de {META:g} min.")
partes.append(f"**{top_proc}** concentra el {top_share:.0f}% de los casos.")
titular = " ".join(partes)

alertas = []  # (severidad, texto)  1=rojo 2=naranja 3=amarillo
if not pd.isna(k["med"]) and k["med"] > META:
    alertas.append((1, f"🔴 La mediana de respuesta ({k['med']:.0f} min) supera la meta ({META:g} min)."))
if not pd.isna(k["p90"]) and k["p90"] > 2 * META:
    alertas.append((2, f"🟠 1 de cada 10 casos tarda más de {k['p90']:.0f} min en llegar."))
if hay_prev:
    cp, pp = cur["procedimiento_limpio"].value_counts(), prev["procedimiento_limpio"].value_counts()
    sube = []
    for proc, n_c in cp.items():
        n_p = int(pp.get(proc, 0))
        if n_c >= 5 and (n_p == 0 or (n_c / n_p - 1) * 100 >= UMBRAL_CRECIMIENTO):
            sube.append((n_c - n_p, proc, n_p, n_c))
    for _, proc, n_p, n_c in sorted(sube, reverse=True)[:3]:
        txt = f"sube {pct_var(n_c, n_p):.0f}% ({n_p} → {n_c})" if n_p else f"aparece con {n_c} casos (antes 0)"
        alertas.append((2, f"🟠 {proc} {txt}."))
if not pd.isna(k["comp"]) and k["comp"] < UMBRAL_COMPLETITUD:
    n_inc = int((cur["resp_min"].isna() | cur["dur_min"].isna()).sum())
    alertas.append((3, f"🟡 Solo {k['comp']:.0f}% de los informes tiene horas completas "
                       f"({n_inc} con inicio, llegada o término faltante o inválido): los tiempos pierden fiabilidad."))

alertas.sort(key=lambda a: a[0])
if not alertas:
    alertas = [(0, "🟢 Sin alertas: tiempos dentro de la meta y datos completos.")]
cuerpo = titular + "\n\n" + "\n".join(f"- {t}" for _, t in alertas)
severidad = alertas[0][0]
if severidad == 1:
    st.error(cuerpo, icon="🚨")
elif severidad in (2, 3):
    st.warning(cuerpo, icon="⚠️")
else:
    st.success(cuerpo, icon="✅")

# ───────────────────────── 2. KPIs ─────────────────────────
c1, c2, c3, c4, c5 = st.columns(5)
c1.metric(
    "Informes", f"{k['n']}",
    delta_txt(var_n, "% vs. anterior"), delta_color="off",
)
c2.metric(
    "Respuesta mediana", fmt(k["med"], " min"),
    delta_txt(k["med"] - kp["med"], " min", 1) if kp else None, delta_color="inverse",
    help=f"Percentil 90: {fmt(k['p90'], ' min')}. Meta: {META:g} min. Inicio → llegada.",
)
c3.metric(
    "Dentro de meta", fmt(k["dentro"], "%"),
    delta_txt(k["dentro"] - kp["dentro"], " pp") if kp else None,
    help=f"% de casos con respuesta ≤ {META:g} min.",
)
c4.metric(
    "Duración mediana", fmt(k["dur"], " min"),
    delta_txt(k["dur"] - kp["dur"], " min", 1) if kp else None, delta_color="inverse",
    help="Llegada → término.",
)
c5.metric(
    "Datos completos", fmt(k["comp"], "%"),
    delta_txt(k["comp"] - kp["comp"], " pp") if kp else None,
    help="Informes con inicio, llegada y término válidos.",
)

st.divider()

# ───────────────────────── 3. Tendencias ─────────────────────────
col_izq, col_der = st.columns(2)
freq = "D" if n_dias <= 45 else "W-MON"
unidad = "día" if freq == "D" else "semana"
shift = pd.Timedelta(days=n_dias)

with col_izq:
    tab_vol, tab_resp = st.tabs(["Volumen", "Tiempo de respuesta"])

    with tab_vol:
        v_cur = serie_bins(cur, freq, pd.Timedelta(0))
        v_prev = serie_bins(prev, freq, shift) if hay_prev else pd.Series(dtype=float)
        if hay_prev and abs(var_n) >= 2:
            titulo(f"Los informes {'subieron' if var_n > 0 else 'bajaron'} {abs(var_n):.0f}% frente al período anterior")
        elif hay_prev:
            titulo("El volumen de informes se mantiene estable frente al período anterior")
        else:
            titulo(f"Informes por {unidad}")
        size = int(max(3, min(18, 520 / max(len(v_cur), 1) * 0.7)))
        capas = [
            alt.Chart(a_largo(v_cur, "Actual")).mark_bar(size=size, color=TEAL).encode(
                x=alt.X("f:T", title=None),
                y=alt.Y("v:Q", title="Informes"),
                tooltip=[alt.Tooltip("f:T", title="Desde"), alt.Tooltip("v:Q", title="Informes")],
            )
        ]
        if not v_prev.empty:
            capas.append(
                alt.Chart(a_largo(v_prev, "Período anterior")).mark_line(
                    color=GRIS, strokeDash=[4, 3], point=True
                ).encode(x="f:T", y="v:Q")
            )
        if freq == "D":
            ma = v_cur.rolling(7, min_periods=1).mean()
            capas.append(
                alt.Chart(a_largo(ma, "Media móvil 7 días")).mark_line(color=AMBAR, strokeWidth=3).encode(
                    x="f:T", y="v:Q"
                )
            )
        mostrar_grafico(alt.layer(*capas).properties(height=280))
        leyenda = "Barras: período actual"
        if not v_prev.empty:
            leyenda += " · gris punteado: período anterior"
        if freq == "D":
            leyenda += " · ámbar: media móvil 7 días"
        st.caption(leyenda)

    with tab_resp:
        r_cur = serie_bins(cur, freq, pd.Timedelta(0), "resp_min").dropna()
        if r_cur.empty:
            st.info("No hay tiempos de respuesta válidos en este período.")
        else:
            sobre = int((r_cur > META).sum())
            titulo(f"{sobre} de {len(r_cur)} {unidad}s con respuesta mediana sobre la meta")
            capas = [
                alt.Chart(a_largo(r_cur, "Actual")).mark_line(color=TEAL, point=True, strokeWidth=3).encode(
                    x=alt.X("f:T", title=None),
                    y=alt.Y("v:Q", title="Minutos (mediana)"),
                    tooltip=[alt.Tooltip("f:T", title="Desde"), alt.Tooltip("v:Q", title="Mediana (min)", format=".1f")],
                ),
                alt.Chart(pd.DataFrame({"m": [META]})).mark_rule(color=ROJO, strokeDash=[5, 4]).encode(y="m:Q"),
            ]
            if hay_prev:
                r_prev = serie_bins(prev, freq, shift, "resp_min").dropna()
                if not r_prev.empty:
                    capas.append(
                        alt.Chart(a_largo(r_prev, "Período anterior")).mark_line(
                            color=GRIS, strokeDash=[4, 3], point=True
                        ).encode(x="f:T", y="v:Q")
                    )
            mostrar_grafico(alt.layer(*capas).properties(height=280))
            st.caption(f"Línea roja: meta de {META:g} min" + (" · gris punteado: período anterior" if hay_prev else ""))

with col_der:
    tab_calor, tab_inst = st.tabs(["Carga por día y hora", "Instituciones que participan"])

    with tab_calor:
        h = cur.dropna(subset=["fecha_d", "ini_min"]).copy()
        if h.empty:
            st.info("No hay horas de inicio válidas para armar el mapa de calor.")
        else:
            h["dia"] = h["fecha_d"].dt.dayofweek.map(dict(enumerate(DIAS)))
            h["hora"] = (h["ini_min"] // 60).astype(int)
            g = h.groupby(["dia", "hora"]).size().reset_index(name="n")
            pico = g.loc[g["n"].idxmax()]
            titulo(f"Mayor carga: {pico['dia']} a las {int(pico['hora']):02d}:00 ({int(pico['n'])} informes)")
            mostrar_grafico(
                alt.Chart(g).mark_rect().encode(
                    x=alt.X("hora:O", title="Hora de inicio"),
                    y=alt.Y("dia:O", sort=DIAS, title=None),
                    color=alt.Color("n:Q", title="Informes", scale=alt.Scale(scheme="oranges")),
                    tooltip=[
                        alt.Tooltip("dia:O", title="Día"),
                        alt.Tooltip("hora:O", title="Hora"),
                        alt.Tooltip("n:Q", title="Informes"),
                    ],
                ).properties(height=280)
            )

    with tab_inst:
        filas = []
        for col, nombre in INSTITUCIONES.items():
            if col in df_raw.columns:
                filas.append({"inst": nombre, "pct": (~cur[col].isin(SIN_DATO)).mean() * 100})
        inst = pd.DataFrame(filas).sort_values("pct", ascending=False) if filas else pd.DataFrame()
        if inst.empty:
            st.info("No hay columnas de instituciones en los datos.")
        else:
            titulo(f"{inst.iloc[0]['inst']} participa en el {inst.iloc[0]['pct']:.0f}% de los informes")
            barras = alt.Chart(inst).mark_bar(color=TEAL).encode(
                x=alt.X("pct:Q", title="% de informes", scale=alt.Scale(domain=[0, 100])),
                y=alt.Y("inst:N", sort="-x", title=None),
                tooltip=[alt.Tooltip("inst:N", title="Institución"), alt.Tooltip("pct:Q", title="%", format=".0f")],
            )
            texto = barras.mark_text(align="left", dx=4, color=GRIS).encode(text=alt.Text("pct:Q", format=".0f"))
            mostrar_grafico((barras + texto).properties(height=280))

st.divider()

# ───────────────────────── 4. Por procedimiento ─────────────────────────
col_a, col_b = st.columns(2)

par = pd.DataFrame()
with col_a:
    top = vc.head(10)
    par = pd.DataFrame({"proc": top.index, "n": top.values})
    par["acum"] = par["n"].cumsum() / len(cur) * 100
    par["etq"] = par.apply(lambda r: f"{int(r['n'])} · {r['acum']:.0f}% acum.", axis=1)
    share3 = vc.head(3).sum() / len(cur) * 100
    titulo(f"Los 3 procedimientos principales concentran el {share3:.0f}% de los informes")
    b = alt.Chart(par).mark_bar(color=TEAL).encode(
        x=alt.X("n:Q", title="Informes"),
        y=alt.Y("proc:N", sort="-x", title=None, axis=alt.Axis(labelLimit=260)),
        tooltip=[alt.Tooltip("proc:N", title="Procedimiento"), alt.Tooltip("n:Q", title="Informes"),
                 alt.Tooltip("acum:Q", title="% acumulado", format=".0f")],
    )
    t = b.mark_text(align="left", dx=4, color=GRIS).encode(text="etq:N")
    mostrar_grafico((b + t).properties(height=max(220, 32 * len(par))))

gp = pd.DataFrame()
with col_b:
    gp = (
        cur.dropna(subset=["resp_min"])
        .groupby("procedimiento_limpio")["resp_min"]
        .agg(mediana="median", casos="count")
        .reset_index()
    )
    gp = gp[gp["casos"] >= MIN_CASOS_PROC].sort_values("mediana", ascending=False).head(10)
    if gp.empty:
        titulo("Respuesta por procedimiento")
        st.info(f"Ningún procedimiento tiene al menos {MIN_CASOS_PROC} casos con tiempos válidos.")
    else:
        sobre = int((gp["mediana"] > META).sum())
        titulo(
            f"{sobre} de {len(gp)} procedimientos superan la meta de {META:g} min"
            if sobre else "Todos los procedimientos están dentro de la meta de respuesta"
        )
        gp["etq"] = gp.apply(lambda r: f"{r['mediana']:.0f} min ({int(r['casos'])} casos)", axis=1)
        b = alt.Chart(gp).mark_bar().encode(
            x=alt.X("mediana:Q", title="Respuesta mediana (min)"),
            y=alt.Y("procedimiento_limpio:N", sort="-x", title=None, axis=alt.Axis(labelLimit=260)),
            color=alt.condition(alt.datum.mediana > META, alt.value(ROJO), alt.value(TEAL)),
            tooltip=[alt.Tooltip("procedimiento_limpio:N", title="Procedimiento"),
                     alt.Tooltip("mediana:Q", title="Mediana (min)", format=".1f"),
                     alt.Tooltip("casos:Q", title="Casos")],
        )
        t = b.mark_text(align="left", dx=4, color=GRIS).encode(text="etq:N")
        meta_rule = alt.Chart(pd.DataFrame({"m": [META]})).mark_rule(color=ROJO, strokeDash=[5, 4]).encode(x="m:Q")
        mostrar_grafico((b + t + meta_rule).properties(height=max(220, 32 * len(gp))))
        st.caption(f"Solo procedimientos con ≥ {MIN_CASOS_PROC} casos con tiempos válidos.")

st.divider()

# ───────────────────────── 5. Detalle ─────────────────────────
with st.expander(f"Detalle de informes ({len(cur)})", expanded=False):
    solo_fuera = st.checkbox(f"Solo casos fuera de meta (respuesta > {META:g} min)", key="f_solo")
    det = cur[cur["resp_min"] > META] if solo_fuera else cur
    det = det.sort_values(["resp_min", "fecha_dt"], ascending=[False, False], na_position="last").copy()
    det["resp_min"] = det["resp_min"].round(1)
    det["dur_min"] = det["dur_min"].round(1)

    cols_tabla = [
        "fecha_informe", "n_procedimiento", "procedimiento_limpio", "direccion",
        "hora_inicio", "hora_llegada", "hora_termino", "resp_min", "dur_min", "turno",
        "emergencias", "bomberos", "carabineros", "ambulancia", "operador_cmu", "nombre_archivo_pdf",
    ]
    cols_existentes = [c for c in cols_tabla if c in det.columns]
    mostrar_tabla(
        det[cols_existentes],
        column_config={
            "resp_min": st.column_config.NumberColumn("Respuesta (min)", format="%.1f"),
            "dur_min": st.column_config.NumberColumn("Duración (min)", format="%.1f"),
            "procedimiento_limpio": "Procedimiento",
        },
    )
    st.download_button(
        label="Descargar vista (CSV)",
        data=det[cols_existentes].to_csv(index=False).encode("utf-8-sig"),
        file_name="emergencias_filtradas.csv",
        mime="text/csv",
    )

with st.expander("Notas metodológicas"):
    st.markdown(
        f"""
- **Respuesta** = `{COL_INI}` → `{COL_LLE}`. **Duración** = `{COL_LLE}` → `{COL_FIN}`.
- `00:00`, vacíos y "Sin Datos" cuentan como dato faltante. Si la hora de llegada es menor que la de inicio se asume cruce de medianoche.
- Se excluyen respuestas > {MAX_RESP_MIN} min y duraciones > {MAX_DUR_MIN} min (probable error de digitación).
- Medianas y percentil 90 en lugar de promedios, para que un caso extremo no distorsione el indicador.
- "Período anterior" = mismo número de días inmediatamente antes del período elegido. Los períodos relativos
  ("Últimos 30 días") se cuentan desde la fecha del último informe cargado.
- Los filtros de procedimiento, turno, dirección y operador se aplican a todo el tablero, también al período anterior.
- {len(df_raw):,} informes cargados desde Supabase.
"""
    )

st.divider()

# ───────────────────────── 6. Exportar informe ejecutivo (PDF A3) ─────────────────────────
st.subheader("📄 Exportar informe ejecutivo (A3 horizontal)")

st.caption(
    "El informe incluye: encabezado con período y comparación, resumen ejecutivo, alertas, "
    "KPIs, top procedimientos por volumen y por tiempo de respuesta, top 10 casos fuera de meta, "
    "participación institucional y notas metodológicas. Todo en una sola página A3 horizontal."
)

if st.button("Generar PDF A3", type="primary", key="btn_pdf"):
    with st.spinner("Generando informe A3…"):
        # Preparar Top 10 casos fuera de meta (independiente del checkbox del detalle)
        det_alertas = (
            cur[cur["resp_min"] > META]
            .sort_values("resp_min", ascending=False)
            .head(10)
            .copy()
        )

        # Participación institucional (reutiliza la lógica del bloque de instituciones)
        inst_pdf = None
        filas_inst = []
        for col, nombre in INSTITUCIONES.items():
            if col in df_raw.columns:
                filas_inst.append({"inst": nombre, "pct": (~cur[col].isin(SIN_DATO)).mean() * 100})
        if filas_inst:
            inst_pdf = pd.DataFrame(filas_inst).sort_values("pct", ascending=False)

        try:
            pdf_bytes = generar_pdf_a3(
                k=k,
                kp=kp,
                cur=cur,
                prev=prev,
                f_ini=f_ini,
                f_fin=f_fin,
                p_ini=p_ini,
                p_fin=p_fin,
                nombre_periodo=nombre_periodo,
                meta=META,
                var_n=var_n,
                alertas=alertas,
                top_proc=top_proc,
                top_share=top_share,
                par=par,
                gp=gp,
                det_alertas=det_alertas,
                instituciones=inst_pdf,
                cols_def={"ini": COL_INI, "lle": COL_LLE, "fin": COL_FIN},
                total_cargados=len(df_raw),
            )
            st.session_state["pdf_a3_bytes"] = pdf_bytes
            st.session_state["pdf_a3_nombre"] = (
                f"informe_emergencias_{f_ini:%Y%m%d}_{f_fin:%Y%m%d}.pdf"
            )
            st.success("Informe generado. Descárgalo abajo.")
        except Exception as e:
            st.error(f"No se pudo generar el PDF: {e}")

if "pdf_a3_bytes" in st.session_state:
    st.download_button(
        label="⬇️ Descargar informe A3 (PDF)",
        data=st.session_state["pdf_a3_bytes"],
        file_name=st.session_state.get(
            "pdf_a3_nombre", "informe_emergencias_A3.pdf"
        ),
        mime="application/pdf",
        key="dl_pdf_a3",
    )