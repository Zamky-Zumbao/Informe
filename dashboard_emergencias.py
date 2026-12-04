import json
import urllib.request
import numpy as np
import pandas as pd
import streamlit as st
import altair as alt

st.set_page_config(
    page_title="Dashboard Emergencias GRRD",
    page_icon="🚨",
    layout="wide",
)

SUPABASE_URL = "https://pmcmcbyxqynzhkachyiz.supabase.co"
SUPABASE_KEY = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6"
    "InBtY21jYnl4cXluemhrYWNoeWl6Iiwicm9sZSI6ImFub24iLCJpYXQiOjE3ODUzNTMw"
    "NjEsImV4cCI6MjEwMDkyOTA2MX0.NRLgNctjDGHY71FcZK3gWU576xzRxV10qx_FuQm_jrw"
)

# --- Parámetros de negocio (ajústalos con gerencia) ---
SLA_MINUTOS = 15              # meta de tiempo de llegada
META_RESPUESTA_MEDIANA = 12   # meta de mediana de respuesta (min)
DIAS_ALERTA_P90 = 3           # días consecutivos sobre meta para alertar
UMBRAL_SLA_TURNO = 0.80       # % mínimo de cumplimiento por turno
UMBRAL_DATOS_FALTANTES = 0.15 # % máximo aceptable de horas faltantes


# ============================================================
# Carga y limpieza
# ============================================================
@st.cache_data(ttl=120)
def cargar_datos_supabase() -> pd.DataFrame:
    url = f"{SUPABASE_URL}/rest/v1/inf-emergencias?select=*&order=fecha_informe.desc"
    req = urllib.request.Request(
        url,
        headers={
            "apikey": SUPABASE_KEY,
            "Authorization": f"Bearer {SUPABASE_KEY}",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        filas = json.loads(resp.read().decode("utf-8"))
    return pd.DataFrame(filas)


def _a_minutos(serie: pd.Series) -> pd.Series:
    """Convierte 'HH:MM' o 'HH:MM:SS' a minutos desde medianoche."""
    def parse(x):
        if not isinstance(x, str):
            return np.nan
        x = x.strip()
        if x in ("", "Sin Datos", "nan", "None", "00:00"):
            return np.nan
        partes = x.split(":")
        try:
            h = int(partes[0])
            m = int(partes[1]) if len(partes) > 1 else 0
            return h * 60 + m
        except (ValueError, IndexError):
            return np.nan
    return serie.apply(parse)


def limpiar_df(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df

    out = df.copy()
    out["fecha_dt"] = pd.to_datetime(out.get("fecha_informe"), errors="coerce")
    out["procedimiento_limpio"] = (
        out.get("procedimiento", pd.Series(dtype=str))
        .fillna("Sin Datos")
        .astype(str)
        .str.replace(r"^Procedimiento\s*:\s*", "", regex=True)
        .str.strip()
    )

    cols_texto = [
        "direccion", "calzada", "transito", "pistas",
        "hora_inicio", "hora_llegada", "hora_creacion", "hora_termino",
        "t1", "t2", "seguridad_publica", "transito_recursos",
        "carabineros", "bomberos", "emergencias", "operador_cmu",
        "ambulancia", "profesional_medico", "direcciones_participantes",
        "descripcion", "nombre_archivo_pdf", "ruta_storage_pdf",
    ]
    for c in cols_texto:
        if c not in out.columns:
            out[c] = "Sin Datos"
        else:
            out[c] = (
                out[c]
                .fillna("Sin Datos")
                .astype(str)
                .replace({"": "Sin Datos", "nan": "Sin Datos", "None": "Sin Datos"})
            )

    # --- Tiempos operativos ---
    out["min_inicio"] = _a_minutos(out["hora_inicio"])
    out["min_llegada"] = _a_minutos(out["hora_llegada"])
    out["min_termino"] = _a_minutos(out["hora_termino"])

    # Si llegada < inicio, asumimos cruce de medianoche (+24h)
    out["t_respuesta"] = out["min_llegada"] - out["min_inicio"]
    out.loc[out["t_respuesta"] < 0, "t_respuesta"] += 24 * 60
    out["t_cierre"] = out["min_termino"] - out["min_inicio"]
    out.loc[out["t_cierre"] < 0, "t_cierre"] += 24 * 60

    # Filtrar duraciones absurdas (> 6h) como dato corrupto
    out.loc[out["t_respuesta"] > 360, "t_respuesta"] = np.nan
    out.loc[out["t_cierre"] > 360, "t_cierre"] = np.nan

    # --- SLA ---
    out["cumple_sla"] = out["t_respuesta"].le(SLA_MINUTOS)
    out.loc[out["t_respuesta"].isna(), "cumple_sla"] = np.nan

    # --- Turno y día de semana ---
    def turno(h):
        if pd.isna(h):
            return "Sin hora"
        if 6 <= h < 14:
            return "Mañana (06-14)"
        if 14 <= h < 22:
            return "Tarde (14-22)"
        return "Noche (22-06)"

    out["turno"] = out["min_inicio"].apply(turno)
    out["dia_semana"] = out["fecha_dt"].dt.day_name(locale="es_ES") \
        if hasattr(out["fecha_dt"].dt, "day_name") else out["fecha_dt"].dt.dayofweek.astype(str)

    # --- Presencia de PDF y completitud ---
    out["tiene_pdf"] = ~out["nombre_archivo_pdf"].isin(
        ["Sin Datos", "nan", "None", ""]
    )
    out["datos_completos"] = (
        out["t_respuesta"].notna() & out["t_cierre"].notna()
    )

    return out


# ============================================================
# Utilidades de cálculo
# ============================================================
def pct_delta(actual, anterior):
    if anterior is None or anterior == 0 or pd.isna(anterior) or pd.isna(actual):
        return None
    return (actual - anterior) / anterior * 100


def kpi_card(col, titulo, valor, delta=None, delta_pp=False, meta=None, invertir_color=False):
    """Renderiza tarjeta KPI con delta y color semáforo."""
    if delta is None:
        color = "off"
    else:
        positivo_bueno = not invertir_color
        bueno = (delta >= 0) == positivo_bueno
        color = "normal" if bueno else "inverse"

    col.metric(
        label=titulo,
        value=valor,
        delta=None if delta is None else f"{delta:+.1f}{' pp' if delta_pp else '%'}",
        delta_color=color,
    )
    if meta is not None:
        col.caption(f"Meta: {meta}")


# ============================================================
# App
# ============================================================
st.title("🚨 Dashboard Operativo — Informes de Emergencia (GRRD)")
st.caption("Monitoreo desde Supabase (`inf-emergencias`) · Enfoque en tiempo de respuesta y cumplimiento SLA")

try:
    df_raw = cargar_datos_supabase()
except Exception as e:
    st.error(f"Error al consultar Supabase: {e}")
    st.stop()

if df_raw.empty:
    st.warning("No se encontraron registros en `inf-emergencias`.")
    st.stop()

df = limpiar_df(df_raw)

# --- Filtros con presets ---
st.sidebar.header("Período")
fechas_validas = df["fecha_dt"].dropna()
min_f = fechas_validas.min().date()
max_f = fechas_validas.max().date()
hoy = max_f

preset = st.sidebar.radio(
    "Rango",
    ["Últimos 7 días", "Últimos 30 días", "Mes actual", "Personalizado"],
    index=1,
)
if preset == "Últimos 7 días":
    f_ini, f_fin = hoy - pd.Timedelta(days=6), hoy
elif preset == "Últimos 30 días":
    f_ini, f_fin = hoy - pd.Timedelta(days=29), hoy
elif preset == "Mes actual":
    f_ini = hoy.replace(day=1)
    f_fin = hoy
else:
    rango = st.sidebar.date_input(
        "Rango personalizado", value=(min_f, max_f),
        min_value=min_f, max_value=max_f,
    )
    if isinstance(rango, tuple) and len(rango) == 2:
        f_ini, f_fin = rango
    else:
        f_ini, f_fin = min_f, max_f

f_ini = pd.Timestamp(f_ini)
f_fin = pd.Timestamp(f_fin)

df_periodo = df[(df["fecha_dt"] >= f_ini) & (df["fecha_dt"] <= f_fin + pd.Timedelta(days=1))].copy()

# Período anterior (misma duración, inmediatamente antes)
duracion = (f_fin - f_ini).days + 1
f_ini_ant = f_ini - pd.Timedelta(days=duracion)
f_fin_ant = f_ini - pd.Timedelta(days=1)
df_anterior = df[(df["fecha_dt"] >= f_ini_ant) & (df["fecha_dt"] <= f_fin_ant + pd.Timedelta(days=1))].copy()

# --- Filtros avanzados ---
with st.sidebar.expander("Filtros avanzados"):
    procs_disponibles = sorted(df_periodo["procedimiento_limpio"].unique().tolist())
    procs_sel = st.multiselect("Procedimiento", procs_disponibles, default=[])
    operadores_disp = sorted(
        [x for x in df_periodo["operador_cmu"].unique().tolist()
         if x not in ("Sin Datos", "00:00", "No")]
    )
    op_sel = st.multiselect("Operador CMU", operadores_disp, default=[])
    turnos_disp = sorted(df_periodo["turno"].unique().tolist())
    turnos_sel = st.multiselect("Turno", turnos_disp, default=[])
    solo_sla = st.checkbox("Solo incumplimientos SLA", value=False)

if procs_sel:
    df_periodo = df_periodo[df_periodo["procedimiento_limpio"].isin(procs_sel)]
    df_anterior = df_anterior[df_anterior["procedimiento_limpio"].isin(procs_sel)]
if op_sel:
    df_periodo = df_periodo[df_periodo["operador_cmu"].isin(op_sel)]
    df_anterior = df_anterior[df_anterior["operador_cmu"].isin(op_sel)]
if turnos_sel:
    df_periodo = df_periodo[df_periodo["turno"].isin(turnos_sel)]
    df_anterior = df_anterior[df_anterior["turno"].isin(turnos_sel)]
if solo_sla:
    df_periodo = df_periodo[df_periodo["cumple_sla"] == False]
    df_anterior = df_anterior[df_anterior["cumple_sla"] == False]

if df_periodo.empty:
    st.warning("No hay registros para los filtros seleccionados.")
    st.stop()

# --- Banner de alertas dinámico ---
alertas = []
t_resp_med = df_periodo["t_respuesta"].median()
p90_resp = df_periodo["t_respuesta"].quantile(0.9)
sla_rate = df_periodo["cumple_sla"].mean()
pdf_rate = df_periodo["tiene_pdf"].mean()
completos_rate = df_periodo["datos_completos"].mean()
faltantes_rate = 1 - completos_rate

# Días consecutivos sobre meta de p90
serie_p90_diaria = (
    df_periodo.dropna(subset=["t_respuesta"])
    .groupby(df_periodo["fecha_dt"].dt.date)["t_respuesta"]
    .quantile(0.9)
    .sort_index()
)
dias_sobre_meta = 0
for v in serie_p90_diaria[::-1]:
    if v > META_RESPUESTA_MEDIANA * 1.5:  # p90 > 1.5x meta
        dias_sobre_meta += 1
    else:
        break

if dias_sobre_meta >= DIAS_ALERTA_P90:
    alertas.append(("error", f"🔴 Tiempo de respuesta p90 sobre la meta durante {dias_sobre_meta} días consecutivos (p90 actual: {p90_resp:.1f} min)."))

peor_turno = (
    df_periodo.dropna(subset=["cumple_sla"])
    .groupby("turno")["cumple_sla"].mean()
    .sort_values()
)
if not peor_turno.empty and peor_turno.iloc[0] < UMBRAL_SLA_TURNO:
    alertas.append(("warning", f"🟠 El turno **{peor_turno.index[0]}** tiene cumplimiento SLA de {peor_turno.iloc[0]*100:.0f}% (umbral {UMBRAL_SLA_TURNO*100:.0f}%)."))

if pdf_rate < 0.85:
    alertas.append(("warning", f"🟡 {((1-pdf_rate)*100):.0f}% de informes sin PDF adjunto este período."))

if faltantes_rate > UMBRAL_DATOS_FALTANTES:
    alertas.append(("warning", f"🟡 {faltantes_rate*100:.0f}% de informes con horas incompletas — revisar calidad de dato."))

if not alertas:
    st.success("🟢 Operación dentro de parámetros en el período seleccionado.")
else:
    for nivel, msg in alertas:
        getattr(st, nivel)(msg)

st.divider()

# --- Banda 1: KPIs con delta ---
st.subheader("¿Cómo vamos?")
t_resp_med_ant = df_anterior["t_respuesta"].median() if not df_anterior.empty else None
sla_ant = df_anterior["cumple_sla"].mean() if not df_anterior.empty else None
n_act = len(df_periodo)
n_ant = len(df_anterior) if not df_anterior.empty else 0
t_cierre_med = df_periodo["t_cierre"].median()
t_cierre_med_ant = df_anterior["t_cierre"].median() if not df_anterior.empty else None
pdf_ant = df_anterior["tiene_pdf"].mean() if not df_anterior.empty else None

c1, c2, c3 = st.columns(3)
kpi_card(
    c1, "Tiempo resp. mediana",
    f"{t_resp_med:.1f} min" if pd.notna(t_resp_med) else "—",
    delta=pct_delta(t_resp_med, t_resp_med_ant),
    meta=f"≤ {META_RESPUESTA_MEDIANA} min",
    invertir_color=True,
)
kpi_card(
    c2, "% dentro SLA",
    f"{sla_rate*100:.0f}%" if pd.notna(sla_rate) else "—",
    delta=None if sla_ant is None else (sla_rate - sla_ant) * 100,
    delta_pp=True,
    meta=f"≤ {SLA_MINUTOS} min de llegada",
)
kpi_card(
    c3, "Total informes",
    f"{n_act:,}",
    delta=pct_delta(n_act, n_ant),
    meta=f"{duracion} días",
)

c4, c5, c6 = st.columns(3)
kpi_card(
    c4, "Tiempo cierre mediana",
    f"{t_cierre_med:.0f} min" if pd.notna(t_cierre_med) else "—",
    delta=pct_delta(t_cierre_med, t_cierre_med_ant),
    invertir_color=True,
)
kpi_card(
    c5, "% con PDF adjunto",
    f"{pdf_rate*100:.0f}%" if pd.notna(pdf_rate) else "—",
    delta=None if pdf_ant is None else (pdf_rate - pdf_ant) * 100,
    delta_pp=True,
)
kpi_card(
    c6, "Completitud de datos",
    f"{completos_rate*100:.0f}%",
    meta=f"≥ {(1-UMBRAL_DATOS_FALTANTES)*100:.0f}%",
)

st.divider()

# --- Banda 2: Tendencias y comparativas ---
st.subheader("¿Dónde y cuándo?")
col_izq, col_der = st.columns(2)

with col_izq:
    st.markdown("**Evolución del tiempo de respuesta** (mediana y p90)")
    diario = (
        df_periodo.dropna(subset=["t_respuesta"])
        .groupby(df_periodo["fecha_dt"].dt.date)["t_respuesta"]
        .agg(mediana="median", p90=lambda s: s.quantile(0.9))
        .reset_index()
        .rename(columns={"fecha_dt": "fecha"})
    )
    if not diario.empty:
        diario["fecha"] = pd.to_datetime(diario["fecha"])
        base = alt.Chart(diario).encode(
            x=alt.X("fecha:T", title=None),
            tooltip=["fecha:T", alt.Tooltip("mediana:Q", format=".1f"),
                     alt.Tooltip("p90:Q", format=".1f")],
        )
        linea_med = base.mark_line(color="#1f77b4", strokeWidth=2.5).encode(
            y=alt.Y("mediana:Q", title="Minutos"),
        )
        linea_p90 = base.mark_line(color="#ff7f0e", strokeDash=[6, 3]).encode(
            y="p90:Q",
        )
        meta_line = alt.Chart(pd.DataFrame({"y": [SLA_MINUTOS]})).mark_rule(
            color="red", strokeDash=[4, 4]
        ).encode(y="y:Q")
        st.altair_chart(
            (linea_med + linea_p90 + meta_line).properties(height=320),
            use_container_width=True,
        )
        st.caption(f"Línea roja = SLA ({SLA_MINUTOS} min). Azul = mediana; naranja punteada = p90.")

with col_der:
    st.markdown("**Mapa de calor: informes por día y turno**")
    heat = (
        df_periodo.assign(dia=df_periodo["fecha_dt"].dt.day_name())
        .groupby(["dia", "turno"]).size().reset_index(name="n")
    )
    orden_dias = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    mapa_dias = dict(zip(orden_dias, ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]))
    heat["dia"] = heat["dia"].map(mapa_dias).fillna(heat["dia"])
    if not heat.empty:
        chart = alt.Chart(heat).mark_rect().encode(
            x=alt.X("turno:N", title=None, sort=None),
            y=alt.Y("dia:N", title=None, sort=["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]),
            color=alt.Color("n:Q", title="Informes", scale=alt.Scale(scheme="blues")),
            tooltip=["dia", "turno", "n"],
        ).properties(height=320)
        st.altair_chart(chart, use_container_width=True)

st.divider()

# --- Banda 3: Acción ---
st.subheader("¿Qué está pasando?")
col_a, col_b = st.columns(2)

with col_a:
    st.markdown("**Top procedimientos por tiempo de respuesta** (no por volumen)")
    por_proc = (
        df_periodo.dropna(subset=["t_respuesta"])
        .groupby("procedimiento_limpio")["t_respuesta"]
        .agg(mediana="median", n="size")
        .reset_index()
        .query("n >= 3")
        .sort_values("mediana", ascending=False)
        .head(10)
    )
    if not por_proc.empty:
        bars = alt.Chart(por_proc).mark_bar(color="#c44e52").encode(
            x=alt.X("mediana:Q", title="Minutos (mediana)"),
            y=alt.Y("procedimiento_limpio:N", sort="-x", title=None),
            tooltip=["procedimiento_limpio", alt.Tooltip("mediana:Q", format=".1f"), "n"],
        )
        meta_proc = alt.Chart(pd.DataFrame({"x": [META_RESPUESTA_MEDIANA]})).mark_rule(
            color="black", strokeDash=[4, 4]
        ).encode(x="x:Q")
        st.altair_chart(
            (bars + meta_proc).properties(height=350), use_container_width=True
        )
        st.caption(f"Línea negra = meta ({META_RESPUESTA_MEDIANA} min). Filtrado a procedimientos con ≥3 informes.")
    else:
        st.info("Sin datos suficientes por procedimiento en el período.")

with col_b:
    st.markdown("**Top 10 alertas: informes con SLA incumplido**")
    alertas_df = (
        df_periodo[df_periodo["cumple_sla"] == False]
        .sort_values("t_respuesta", ascending=False)
        [["fecha_informe", "procedimiento_limpio", "direccion",
          "hora_inicio", "hora_llegada", "t_respuesta", "operador_cmu"]]
        .head(10)
    )
    if alertas_df.empty:
        st.success("Sin incumplimientos SLA en el período seleccionado.")
    else:
        st.dataframe(
            alertas_df.rename(columns={
                "procedimiento_limpio": "Procedimiento",
                "t_respuesta": "Min. respuesta",
            }),
            use_container_width=True, hide_index=True,
        )

# --- Detalle completo colapsado ---
with st.expander("📋 Ver todos los registros del período"):
    cols_tabla = [
        "fecha_informe", "n_procedimiento", "procedimiento_limpio",
        "direccion", "hora_inicio", "hora_llegada", "hora_termino",
        "t_respuesta", "t_cierre", "cumple_sla", "turno",
        "emergencias", "operador_cmu", "bomberos", "carabineros",
        "ambulancia", "nombre_archivo_pdf",
    ]
    cols_existentes = [c for c in cols_tabla if c in df_periodo.columns]
    st.dataframe(df_periodo[cols_existentes], use_container_width=True, hide_index=True)
    csv_bytes = df_periodo[cols_existentes].to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        label="Descargar vista filtrada (CSV)",
        data=csv_bytes,
        file_name="emergencias_filtradas.csv",
        mime="text/csv",
    )

st.caption(
    f"Período: {f_ini.date()} → {f_fin.date()} · "
    f"Comparación vs. {f_ini_ant.date()} → {f_fin_ant.date()} · "
    f"SLA = {SLA_MINUTOS} min · Meta mediana = {META_RESPUESTA_MEDIANA} min"
)