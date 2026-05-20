"""
Operating Cost Explorer
─────────────────────────────────────────────────────────────────────────────
Sidebar  : dataset variant (H3 resolution × buffer radius), α, β sliders
Main     : 3 metric cards  ·  pydeck H3 hex map  ·  ranked station table

Formula:
    cost = LIS_score × (1 + α·STD_score + β·dist_score)   → min-max [0, 1]
"""

from pathlib import Path

import numpy as np
import pandas as pd
import geopandas as gpd
import pydeck as pdk
import streamlit as st

HERE = Path(__file__).parent

VARIANTS: dict[str, tuple[str, str]] = {
    "res 10 · 150 m": ("operating_cost_res10_150m.geojson", "h3_10"),
    "res 10 · 200 m": ("operating_cost_res10_200m.geojson", "h3_10"),
    "res 10 · 300 m": ("operating_cost_res10_300m.geojson", "h3_10"),
    "res 11 · 150 m": ("operating_cost_res11_150m.geojson", "h3_11"),
    "res 11 · 200 m": ("operating_cost_res11_200m.geojson", "h3_11"),
    "res 11 · 300 m": ("operating_cost_res11_300m.geojson", "h3_11"),
}

# colour ramp: pale yellow → orange → dark red
_RAMP = [
    (0.00, (255, 255, 204)),
    (0.25, (254, 217, 118)),
    (0.50, (253, 141,  60)),
    (0.75, (227,  26,  28)),
    (1.00, (128,   0,  38)),
]


def _rgba(v: float, opacity: int = 200) -> list[int]:
    v = float(np.clip(v, 0.0, 1.0))
    for i in range(len(_RAMP) - 1):
        t0, c0 = _RAMP[i]
        t1, c1 = _RAMP[i + 1]
        if v <= t1:
            t = (v - t0) / (t1 - t0)
            return [round((1 - t) * c0[j] + t * c1[j]) for j in range(3)] + [opacity]
    return [128, 0, 38, opacity]


@st.cache_data
def load_base(filename: str, h3_col: str) -> pd.DataFrame:
    gdf = gpd.read_file(HERE / filename)
    gdf["lon"] = gdf.geometry.centroid.x
    gdf["lat"] = gdf.geometry.centroid.y
    df = pd.DataFrame(gdf.drop(columns="geometry"))

    names = (
        gpd.read_file(HERE / "Rebalancing_Need" / "current_LIS.geojson")[
            ["Nombre", h3_col]
        ]
        .rename(columns={h3_col: "h3_index"})
        .drop_duplicates("h3_index")
    )
    df = df.merge(names, on="h3_index", how="left")
    df["is_station"] = df["Nombre"].notna()
    return df


# ── page config ───────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="Coste Operacional · Dbizi",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── sidebar ───────────────────────────────────────────────────────────────────
with st.sidebar:
    st.title("Coste Operacional")
    st.latex(
        r"\text{coste} = \widehat{LIS}"
        r"\times \bigl(1 + \alpha\,\widehat{STD} + \beta\,Dist\bigr)"
    )
    st.caption("Normalizado min-max → [0 , 1]")
    st.divider()

    variant = st.selectbox("Combinación de datos", list(VARIANTS))
    filename, h3_col = VARIANTS[variant]
    st.divider()

    alpha = st.slider(
        "α  —  peso STD (variabilidad día a día)",
        0.0, 2.0, 0.2, 0.05,
        help="0 = ignorar variabilidad · 2 = doble penalización",
    )
    beta = st.slider(
        "β  —  peso Dist (acceso vial)",
        0.0, 2.0, 0.2, 0.05,
        help="0 = ignorar acceso · 2 = doble penalización",
    )

    st.divider()
    st.caption("Cada cambio recalcula el mapa y el ranking al instante.")

# ── load & recompute ──────────────────────────────────────────────────────────
df = load_base(filename, h3_col).copy()

raw = df["LIS_score"] * (1 + alpha * df["std_score"] + beta * df["dist_score"])
v_min, v_max = raw.min(), raw.max()
df["cost"] = (raw - v_min) / (v_max - v_min) if v_max > v_min else raw * 0.0

# pre-format strings for pydeck tooltip (avoids showing raw floats)
df["cost_s"] = df["cost"].map("{:.3f}".format)
df["LIS_s"]  = df["LIS_score"].map("{:.3f}".format)
df["STD_s"]  = df["std_score"].map("{:.3f}".format)
df["Dist_s"] = df["dist_score"].map("{:.3f}".format)
df["Nombre"] = df["Nombre"].fillna("").astype(str)

stations = (
    df[df["is_station"]]
    .sort_values("cost", ascending=False)
    .reset_index(drop=True)
)
stations.index += 1  # rank 1 = worst
stations["rank"] = stations.index.astype(str)

# ── metric cards ──────────────────────────────────────────────────────────────
worst      = stations.iloc[0] if len(stations) else None
mean_cost  = df["cost"].mean()
pct_high   = (df["cost"] > 0.5).mean() * 100

c1, c2, c3 = st.columns(3)
c1.metric(
    "Estación más costosa",
    worst["Nombre"] if worst is not None else "—",
    f"carga {worst['cost']:.3f}" if worst is not None else "",
    delta_color="off",
)
c2.metric("Carga media (ciudad)", f"{mean_cost:.3f}")
c3.metric("Hexágonos con carga > 0.5", f"{pct_high:.1f} %")

# ── pydeck layers ─────────────────────────────────────────────────────────────
TOOLTIP_COLS = ["h3_index", "Nombre", "cost_s", "LIS_s", "STD_s", "Dist_s"]

bg   = df[~df["is_station"]].copy()
bg["color"] = bg["cost"].apply(lambda v: _rgba(v, 190))

st_df = stations.copy()
st_df["color"] = st_df["cost"].apply(lambda v: _rgba(v, 255))

hex_layer = pdk.Layer(
    "H3HexagonLayer",
    data=bg[TOOLTIP_COLS + ["color"]].to_dict("records"),
    get_hexagon="h3_index",
    get_fill_color="color",
    extruded=False,
    pickable=True,
    auto_highlight=True,
)

sta_hex_layer = pdk.Layer(
    "H3HexagonLayer",
    data=st_df[TOOLTIP_COLS + ["color", "rank"]].to_dict("records"),
    get_hexagon="h3_index",
    get_fill_color="color",
    extruded=False,
    pickable=True,
    auto_highlight=True,
    stroked=True,
    get_line_color=[255, 255, 255, 255],
    line_width_min_pixels=2,
)

sta_text_layer = pdk.Layer(
    "TextLayer",
    data=st_df[["lon", "lat", "rank"]].to_dict("records"),
    get_position=["lon", "lat"],
    get_text="rank",
    get_size=11,
    get_color=[255, 255, 255, 255],
    get_alignment_baseline="'center'",
    font_weight=800,
    pickable=False,
)

tooltip = {
    "html": (
        "<div style='font-family:sans-serif;padding:10px 12px;"
        "min-width:170px;line-height:1.5'>"
        "<b style='font-size:14px'>{Nombre}</b>"
        "<hr style='margin:6px 0;border-color:#444'>"
        "<table style='font-size:12px;width:100%;border-collapse:collapse'>"
        "<tr><td style='color:#aaa;padding-right:10px'>Coste</td>"
        "    <td><b>{cost_s}</b></td></tr>"
        "<tr><td style='color:#aaa'>LIS</td><td>{LIS_s}</td></tr>"
        "<tr><td style='color:#aaa'>STD</td><td>{STD_s}</td></tr>"
        "<tr><td style='color:#aaa'>Dist</td><td>{Dist_s}</td></tr>"
        "</table></div>"
    ),
    "style": {
        "backgroundColor": "#1c1c1c",
        "color": "white",
        "border": "1px solid #3a3a3a",
        "borderRadius": "8px",
        "boxShadow": "0 4px 12px rgba(0,0,0,.5)",
    },
}

st.pydeck_chart(
    pdk.Deck(
        layers=[hex_layer, sta_hex_layer, sta_text_layer],
        initial_view_state=pdk.ViewState(
            latitude=43.318, longitude=-1.981, zoom=12.5, pitch=0,
        ),
        tooltip=tooltip,
        map_style="light",
    ),
    height=620,
    use_container_width=True,
)

# ── ranked station table ──────────────────────────────────────────────────────
st.subheader(f"Ranking de coste operacional  —  α = {alpha}  ·  β = {beta}")

expanded = st.session_state.get("table_expanded", False)
rows_to_show = (
    list(stations.itertuples())
    if expanded
    else list(stations.head(5).itertuples()) + list(stations.tail(5).itertuples())
)

rows_html = ""
for i, r in enumerate(rows_to_show):
    rank = r.Index
    v    = float(r.cost)
    pct  = int(v * 100)
    r_c, g_c, b_c = _rgba(v)[:3]
    bar_col = f"#{r_c:02x}{g_c:02x}{b_c:02x}"

    if not expanded and i == 5:
        rows_html += (
            "<tr><td colspan='6' style='"
            "text-align:center;padding:10px;color:#666;font-size:13px;"
            "border-top:1px solid #2a2a2a;border-bottom:1px solid #2a2a2a'>"
            "· · · · ·</td></tr>"
        )

    rows_html += f"""
    <tr style='border-bottom:1px solid #232323'>
      <td style='padding:11px 10px;font-size:13px;font-weight:700;
                 color:#777;text-align:center;width:30px'>{rank}</td>
      <td style='padding:11px 14px;font-size:14px;font-weight:600;
                 color:#f0f0f0;min-width:180px'>{r.Nombre}</td>
      <td style='padding:11px 12px;min-width:160px'>
        <div style='display:flex;align-items:center;gap:8px'>
          <div style='flex:1;background:#2a2a2a;border-radius:3px;height:7px'>
            <div style='width:{pct}%;background:{bar_col};
                        border-radius:3px;height:7px'></div>
          </div>
          <span style='font-size:13px;color:#f0f0f0;min-width:38px;
                       text-align:right'>{v:.3f}</span>
        </div>
      </td>
      <td style='padding:11px 10px;font-size:12px;color:#999;
                 text-align:right'>{r.LIS_score:.3f}</td>
      <td style='padding:11px 10px;font-size:12px;color:#999;
                 text-align:right'>{r.std_score:.3f}</td>
      <td style='padding:11px 10px;font-size:12px;color:#999;
                 text-align:right'>{r.dist_score:.3f}</td>
    </tr>"""

table_html = f"""
<div style='font-family:sans-serif;border-radius:10px;
            background:#141414;overflow:hidden;margin-top:4px'>
  <table style='width:100%;border-collapse:collapse'>
    <thead>
      <tr style='background:#0d0d0d;border-bottom:1px solid #2e2e2e'>
        <th style='padding:10px;font-size:11px;color:#555;
                   font-weight:600;text-align:center'>#</th>
        <th style='padding:10px 14px;font-size:11px;color:#555;
                   font-weight:600;text-align:left'>Estación</th>
        <th style='padding:10px 12px;font-size:11px;color:#555;
                   font-weight:600;text-align:left'>Coste</th>
        <th style='padding:10px;font-size:11px;color:#555;
                   font-weight:600;text-align:right'>LIS</th>
        <th style='padding:10px;font-size:11px;color:#555;
                   font-weight:600;text-align:right'>STD</th>
        <th style='padding:10px;font-size:11px;color:#555;
                   font-weight:600;text-align:right'>Dist</th>
      </tr>
    </thead>
    <tbody>{rows_html}</tbody>
  </table>
</div>
"""
st.html(table_html)

if st.button("Colapsar ▲" if expanded else "Ver todas las estaciones ▼"):
    st.session_state["table_expanded"] = not expanded
    st.rerun()
