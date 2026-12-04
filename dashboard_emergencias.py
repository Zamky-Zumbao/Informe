import json
import urllib.parse
import urllib.request
import pandas as pd
import streamlit as st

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


@st.cache_data(ttl=120)
def cargar_datos_supabase() -> pd.DataFrame:
    """Consulta inf-emergencias desde Supabase REST API."""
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
    return out


st.title("🚨 Dashboard Operativo — Informes de Emergencia (GRRD)")
st.caption("Monitoreo en tiempo real desde Supabase (`inf-emergencias`)")

try:
    df_raw = cargar_datos_supabase()
except Exception as e:
    st.error(f"Error al consultar Supabase: {e}")
    st.stop()

if df_raw.empty:
    st.warning("No se encontraron registros en `inf-emergencias`.")
    st.stop()

df = limpiar_df(df_raw)

# --- Barra lateral de filtros ---
st.sidebar.header("Filtros")

fechas_validas = df["fecha_dt"].dropna()
if not fechas_validas.empty:
    min_f = fechas_validas.min().date()
    max_f = fechas_validas.max().date()
    rango_fecha = st.sidebar.date_input(
        "Rango de fecha informe",
        value=(min_f, max_f),
        min_value=min_f,
        max_value=max_f,
    )
    if isinstance(rango_fecha, tuple) and len(rango_fecha) == 2:
        f_ini, f_fin = rango_fecha
        df_filt = df[
            (df["fecha_dt"].dt.date >= f_ini) & (df["fecha_dt"].dt.date <= f_fin)
        ].copy()
    else:
        df_filt = df.copy()
else:
    df_filt = df.copy()

procs_disponibles = sorted(df_filt["procedimiento_limpio"].unique().tolist())
procs_sel = st.sidebar.multiselect("Procedimiento", options=procs_disponibles, default=[])
if procs_sel:
    df_filt = df_filt[df_filt["procedimiento_limpio"].isin(procs_sel)]

operadores_disp = sorted(
    [x for x in df_filt["operador_cmu"].unique().tolist() if x not in ("Sin Datos", "00:00", "No")]
)
op_sel = st.sidebar.multiselect("Operador CMU", options=operadores_disp, default=[])
if op_sel:
    df_filt = df_filt[df_filt["operador_cmu"].isin(op_sel)]

if st.sidebar.button("Limpiar filtros"):
    st.rerun()

# --- KPIs superiores ---
k1, k2, k3, k4 = st.columns(4)
k1.metric("Total Informes", len(df_filt))
k2.metric("Tipos de Procedimiento", df_filt["procedimiento_limpio"].nunique())
k3.metric(
    "Con Equipos Emergencia",
    int((~df_filt["emergencias"].isin(["Sin Datos", "00:00", "No"])).sum()),
)
k4.metric(
    "Con Bomberos",
    int((~df_filt["bomberos"].isin(["Sin Datos", "00:00", "No"])).sum()),
)

st.divider()

# --- Gráficos ---
col_izq, col_der = st.columns(2)

with col_izq:
    st.subheader("Informes por Tipo de Procedimiento")
    top_proc = df_filt["procedimiento_limpio"].value_counts().head(10)
    st.bar_chart(top_proc)

with col_der:
    st.subheader("Informes por Fecha")
    serie_fecha = (
        df_filt.dropna(subset=["fecha_dt"])
        .groupby(df_filt["fecha_dt"].dt.date)
        .size()
        .sort_index()
    )
    st.line_chart(serie_fecha)

st.divider()

# --- Tabla de detalle y descarga CSV ---
st.subheader("Detalle de Informes")
cols_tabla = [
    "fecha_informe",
    "n_procedimiento",
    "procedimiento_limpio",
    "direccion",
    "hora_inicio",
    "hora_llegada",
    "hora_termino",
    "t1",
    "t2",
    "emergencias",
    "operador_cmu",
    "bomberos",
    "carabineros",
    "ambulancia",
    "nombre_archivo_pdf",
]
cols_existentes = [c for c in cols_tabla if c in df_filt.columns]

st.dataframe(df_filt[cols_existentes], use_container_width=True, hide_index=True)

csv_bytes = df_filt[cols_existentes].to_csv(index=False).encode("utf-8-sig")
st.download_button(
    label="Descargar vista filtrada (CSV)",
    data=csv_bytes,
    file_name="emergencias_filtradas.csv",
    mime="text/csv",
)
