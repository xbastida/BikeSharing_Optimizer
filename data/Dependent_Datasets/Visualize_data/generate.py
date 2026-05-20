"""
generate.py – build a standalone HTML explorer for station_trip_counts.geojson.

Run:
    uv run python data/Dependent_Datasets/Visualize_data/generate.py

Output:
    data/Dependent_Datasets/Visualize_data/explorer.html
"""

from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd

SCRIPT_DIR = Path(__file__).resolve().parent
DATA_PATH  = SCRIPT_DIR.parent / "station_trip_counts.geojson"
OUT_HTML   = SCRIPT_DIR / "explorer.html"

VARIABLES = ["departures", "arrivals", "total", "Influence_Area", "Corrected_Usage"]

# ---------------------------------------------------------------------------
# Read data
# ---------------------------------------------------------------------------
print(f"Reading {DATA_PATH.name} …")
gdf = gpd.read_file(DATA_PATH)

stations_js = json.dumps([
    {
        "lon":   round(row.geometry.x, 6),
        "lat":   round(row.geometry.y, 6),
        "name":  row["Nombre"],
        **{col: round(float(row[col]), 6) for col in VARIABLES},
    }
    for _, row in gdf.iterrows()
], separators=(",", ":"))

vars_js = json.dumps(VARIABLES)

print("Serialising data …")

# ---------------------------------------------------------------------------
# HTML template
# ---------------------------------------------------------------------------
template = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>Station Data Explorer</title>
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
  <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { font-family: system-ui, -apple-system, sans-serif; }
    #map { width: 100vw; height: 100vh; }

    #panel {
      position: fixed; top: 14px; right: 14px; z-index: 9999;
      background: rgba(20,20,30,0.92); color: #eee;
      border-radius: 10px; padding: 16px 18px;
      box-shadow: 0 4px 18px rgba(0,0,0,0.5);
      min-width: 230px;
    }
    #panel h3 {
      font-size: 13px; font-weight: 600; letter-spacing: 0.5px;
      text-transform: uppercase; color: #aaa; margin-bottom: 14px;
    }
    .field { margin-bottom: 12px; }
    .field label { display: block; font-size: 11px; color: #888; margin-bottom: 4px; }
    .field select {
      width: 100%; padding: 6px 8px; border-radius: 6px;
      border: 1px solid #444; background: #2a2a3a; color: #eee;
      font-size: 13px; cursor: pointer;
    }
    .field select:focus { outline: none; border-color: #66aaff; }
    #info {
      margin-top: 14px; padding-top: 12px; border-top: 1px solid #333;
      font-size: 11px; color: #777; line-height: 1.5;
    }

    #legend {
      position: fixed; bottom: 20px; right: 14px; z-index: 9999;
      background: rgba(20,20,30,0.92); color: #eee;
      border-radius: 8px; padding: 10px 14px;
      box-shadow: 0 2px 10px rgba(0,0,0,0.4);
      min-width: 190px; font-size: 11px;
    }
    #legend-title  { font-weight: 600; font-size: 12px; margin-bottom: 8px; color: #ddd; }
    #legend-bar    { height: 10px; border-radius: 4px; margin-bottom: 4px; }
    #legend-labels { display: flex; justify-content: space-between; color: #aaa; }

    .leaflet-tooltip {
      background: rgba(20,20,30,0.9); border: none; color: #eee;
      font-size: 12px; border-radius: 6px; padding: 6px 10px;
      box-shadow: 0 2px 8px rgba(0,0,0,0.4);
    }
  </style>
</head>
<body>
<div id="map"></div>

<div id="panel">
  <h3>Station Explorer</h3>
  <div class="field">
    <label>Variable</label>
    <select id="sel-var"></select>
  </div>
  <div id="info"></div>
</div>

<div id="legend">
  <div id="legend-title"></div>
  <div id="legend-bar"></div>
  <div id="legend-labels">
    <span id="legend-min"></span>
    <span id="legend-max"></span>
  </div>
</div>

<script>
const STATIONS = %%%STATIONS%%%;
const VARS     = %%%VARS%%%;

const PALETTE = [
  [0.00, [0,   0,   180]],
  [0.25, [0,   160, 220]],
  [0.50, [80,  220, 120]],
  [0.75, [255, 180,  30]],
  [1.00, [220,  30,  30]],
];

function lerp(a, b, t) { return Math.round(a + t * (b - a)); }

function valueToColor(t) {
  t = Math.max(0, Math.min(1, t));
  for (let i = 0; i < PALETTE.length - 1; i++) {
    if (t <= PALETTE[i + 1][0]) {
      const lo = PALETTE[i], hi = PALETTE[i + 1];
      const f = (t - lo[0]) / (hi[0] - lo[0]);
      return `rgb(${lerp(lo[1][0],hi[1][0],f)},${lerp(lo[1][1],hi[1][1],f)},${lerp(lo[1][2],hi[1][2],f)})`;
    }
  }
  return `rgb(220,30,30)`;
}

function gradientCSS() {
  return PALETTE.map(([t,[r,g,b]]) => `rgb(${r},${g},${b}) ${t*100}%`).join(", ");
}

const map = L.map("map", { preferCanvas: true }).setView([43.318, -1.981], 13);
L.tileLayer("https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png", {
  attribution: "© OpenStreetMap © CartoDB", maxZoom: 19
}).addTo(map);

let markers = [];

function render() {
  const varName = document.getElementById("sel-var").value;

  const vals = STATIONS.map(s => s[varName]).filter(v => v != null && isFinite(v));
  const vmin = Math.min(...vals);
  const vmax = Math.max(...vals);
  const vrange = (vmax - vmin) || 1;

  markers.forEach(m => map.removeLayer(m));
  markers = [];

  STATIONS.forEach(s => {
    const v   = s[varName];
    const t   = (v - vmin) / vrange;
    const col = valueToColor(t);
    const r   = 6 + t * 10;   // radius 6–16 px scaled by value

    const m = L.circleMarker([s.lat, s.lon], {
      radius:      r,
      fillColor:   col,
      color:       "#fff",
      weight:      1.2,
      fillOpacity: 0.9,
    });

    m.bindTooltip(
      `<b>${s.name}</b><br>` +
      `<b>${varName}</b>: ${v.toLocaleString("en", { maximumFractionDigits: 4 })}`,
      { sticky: true, opacity: 1 }
    );
    m.addTo(map);
    markers.push(m);
  });

  // Legend
  document.getElementById("legend-title").textContent = varName;
  document.getElementById("legend-bar").style.background =
    `linear-gradient(to right, ${gradientCSS()})`;
  document.getElementById("legend-min").textContent =
    vmin.toLocaleString("en", { maximumFractionDigits: 4 });
  document.getElementById("legend-max").textContent =
    vmax.toLocaleString("en", { maximumFractionDigits: 4 });

  document.getElementById("info").textContent =
    `${STATIONS.length} stations`;
}

const selVar = document.getElementById("sel-var");
VARS.forEach(v => {
  const o = document.createElement("option");
  o.value = v; o.textContent = v;
  selVar.appendChild(o);
});

selVar.addEventListener("change", render);
render();
</script>
</body>
</html>
"""

html = (template
    .replace("%%%STATIONS%%%", stations_js)
    .replace("%%%VARS%%%",     vars_js))

OUT_HTML.write_text(html, encoding="utf-8")
size_kb = OUT_HTML.stat().st_size // 1024
print(f"\n→ {OUT_HTML}  ({size_kb} KB)")
print("Open in a browser — no server needed.")
