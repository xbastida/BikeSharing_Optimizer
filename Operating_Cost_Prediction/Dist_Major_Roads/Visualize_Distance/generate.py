"""
generate.py – standalone HTML explorer for principal_corridor_distance_{10,11}.geojson.

Run:
    uv run python Operating_Cost_Prediction/Dist_Major_Roads/Visualize_Distance/generate.py

Output:
    Operating_Cost_Prediction/Dist_Major_Roads/Visualize_Distance/explorer.html
"""

from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd

SCRIPT_DIR = Path(__file__).resolve().parent
DATA_DIR   = SCRIPT_DIR.parent
OUT_HTML   = SCRIPT_DIR / "explorer.html"

VARIABLES   = ["drive_time_sec", "drive_time_min", "Normalized_Time"]
RESOLUTIONS = [10, 11]
NORM_CAP_SEC = 480   # seconds → Normalized_Time = min(drive_time_sec / 480, 1)

# ---------------------------------------------------------------------------
# Read both geojsons
# ---------------------------------------------------------------------------
geom_data: dict[str, dict] = {}   # res → {h3_index: [[lon,lat], ...]}
val_data:  dict[str, dict] = {}   # res → {h3_index: {col: val}}

for res in RESOLUTIONS:
    path = DATA_DIR / f"principal_corridor_distance_{res}.geojson"
    print(f"Reading {path.name} …")
    gdf = gpd.read_file(path)

    gd, vd = {}, {}
    for _, row in gdf.iterrows():
        h3  = row["h3_index"]
        gd[h3] = [[round(c[0], 6), round(c[1], 6)]
                  for c in row.geometry.exterior.coords]

        def _val(col):
            v = row.get(col)
            return round(float(v), 3) if v is not None and str(v) != "nan" else None

        sec = _val("drive_time_sec")
        vd[h3] = {
            "drive_time_sec":  sec,
            "drive_time_min":  round(sec / 60.0, 3) if sec is not None else None,
            "Normalized_Time": round(min(sec / NORM_CAP_SEC, 1.0), 4) if sec is not None else None,
        }

    geom_data[str(res)] = gd
    val_data[str(res)]  = vd
    print(f"  {len(gdf):,} hexagons")

print("Serialising …")
geoms_js = json.dumps(geom_data, separators=(",", ":"))
vals_js  = json.dumps(val_data,  separators=(",", ":"))
vars_js  = json.dumps(VARIABLES)
res_js   = json.dumps([str(r) for r in RESOLUTIONS])

# ---------------------------------------------------------------------------
# HTML template
# ---------------------------------------------------------------------------
template = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>Corridor Distance Explorer</title>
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
      font-size: 11px; color: #777; line-height: 1.6;
    }

    #legend {
      position: fixed; bottom: 20px; right: 14px; z-index: 9999;
      background: rgba(20,20,30,0.92); color: #eee;
      border-radius: 8px; padding: 10px 14px;
      box-shadow: 0 2px 10px rgba(0,0,0,0.4);
      min-width: 200px; font-size: 11px;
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
  <h3>Corridor Distance</h3>
  <div class="field">
    <label>Resolution</label>
    <select id="sel-res"></select>
  </div>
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
const GEOMS = %%%GEOMS%%%;
const VALS  = %%%VALS%%%;
const VARS  = %%%VARS%%%;
const RES   = %%%RES%%%;

// Palette: green (close) → yellow → red (far)
const PALETTE = [
  [0.00, [30,  200,  80]],
  [0.33, [180, 220,  40]],
  [0.66, [255, 160,  20]],
  [1.00, [220,  30,  30]],
];

function lerp(a, b, t) { return Math.round(a + t * (b - a)); }

function valueToColor(t) {
  t = Math.max(0, Math.min(1, t));
  for (let i = 0; i < PALETTE.length - 1; i++) {
    if (t <= PALETTE[i+1][0]) {
      const lo = PALETTE[i], hi = PALETTE[i+1];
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

let activeLayer = null;

function render() {
  const res     = document.getElementById("sel-res").value;
  const varName = document.getElementById("sel-var").value;

  const geomMap = GEOMS[res];
  const valMap  = VALS[res];
  if (!geomMap || !valMap) return;

  const allVals = Object.values(valMap)
    .map(v => v[varName])
    .filter(v => v != null && isFinite(v));
  const vmin   = Math.min(...allVals);
  const vmax   = Math.max(...allVals);
  const vrange = (vmax - vmin) || 1;

  const features = [];
  for (const h3 in geomMap) {
    const v = valMap[h3];
    if (!v) continue;
    features.push({
      type: "Feature",
      geometry: { type: "Polygon", coordinates: [geomMap[h3]] },
      properties: { h3_index: h3, val: v[varName] ?? null }
    });
  }

  if (activeLayer) map.removeLayer(activeLayer);

  activeLayer = L.geoJSON({ type: "FeatureCollection", features }, {
    style: feat => {
      const v = feat.properties.val;
      const color = v == null ? "#333" : valueToColor((v - vmin) / vrange);
      return { fillColor: color, color: color, weight: 0.2, fillOpacity: 0.82 };
    },
    onEachFeature: (feat, layer) => {
      const v = feat.properties.val;
      const unit = varName === "drive_time_min" ? " min" : varName === "drive_time_sec" ? " sec" : "";
      const decimals = varName === "Normalized_Time" ? 3 : 1;
      const display = v == null ? "no route"
        : v.toLocaleString("en", { maximumFractionDigits: decimals }) + unit;
      layer.bindTooltip(
        `<b>${varName}</b>: ${display}<br>`+
        `<small style="color:#aaa">${feat.properties.h3_index}</small>`,
        { sticky: true, opacity: 1 }
      );
    }
  }).addTo(map);

  const unit = varName === "drive_time_min" ? " min" : varName === "drive_time_sec" ? " sec" : "";
  const decimals = varName === "Normalized_Time" ? 3 : 1;
  document.getElementById("legend-title").textContent = varName;
  document.getElementById("legend-bar").style.background =
    `linear-gradient(to right, ${gradientCSS()})`;
  document.getElementById("legend-min").textContent =
    vmin.toLocaleString("en", { maximumFractionDigits: decimals }) + unit;
  document.getElementById("legend-max").textContent =
    vmax.toLocaleString("en", { maximumFractionDigits: decimals }) + unit;

  const noRoute = allVals.length < features.length ? features.length - allVals.length : 0;
  document.getElementById("info").textContent =
    `${features.length.toLocaleString()} hexagons · res ${res}`
    + (noRoute ? `\n${noRoute} with no route (grey)` : "");
}

// Populate dropdowns
const selRes = document.getElementById("sel-res");
RES.forEach(r => {
  const o = document.createElement("option");
  o.value = r; o.textContent = "Resolution " + r;
  selRes.appendChild(o);
});

const selVar = document.getElementById("sel-var");
VARS.forEach(v => {
  const o = document.createElement("option");
  o.value = v; o.textContent = v;
  selVar.appendChild(o);
});
// Default to minutes
selVar.value = "drive_time_min";

selRes.addEventListener("change", render);
selVar.addEventListener("change", render);
render();
</script>
</body>
</html>
"""

html = (template
    .replace("%%%GEOMS%%%", geoms_js)
    .replace("%%%VALS%%%",  vals_js)
    .replace("%%%VARS%%%",  vars_js)
    .replace("%%%RES%%%",   res_js))

OUT_HTML.write_text(html, encoding="utf-8")
size_kb = OUT_HTML.stat().st_size // 1024
print(f"\n→ {OUT_HTML}  ({size_kb} KB)")
print("Open in a browser — no server needed.")
