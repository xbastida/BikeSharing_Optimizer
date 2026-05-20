"""
generate.py – build a standalone HTML explorer for all predicted_LIS_*.geojson files.

Run:
    uv run python Operating_Cost_Prediction/Rebalancing_Need/Visualize_Rebalancing_Need/generate.py

Output:
    Operating_Cost_Prediction/Rebalancing_Need/Visualize_Rebalancing_Need/explorer.html
"""

from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd

SCRIPT_DIR = Path(__file__).resolve().parent
PARENT_DIR = SCRIPT_DIR.parent          # Rebalancing_Need/
OUT_HTML   = SCRIPT_DIR / "explorer.html"

NUMERIC_VARS = [
    "LIS_score",
    "Total_Redistribution_Burden_hrs_score",
    "LIS_high_bike_hours_score",
    "LIS_low_bike_hours_score",
    "hybrid_Total_Redistribution_Burden_hrs",
    "hybrid_LIS_high_bike_hours",
    "hybrid_LIS_low_bike_hours",
    "alpha_idw",
]
CATEGORICAL_VARS = ["score_source", "in_training_domain"]
VARIABLES        = NUMERIC_VARS + CATEGORICAL_VARS

# ---------------------------------------------------------------------------
# Read predicted hexagon geojsons
# ---------------------------------------------------------------------------
geom_data: dict[str, dict] = {}        # res  → {h3_index: [[lon,lat], ...]}
val_data:  dict[str, dict] = {}        # key  → {h3_index: {col: val, ...}}
radii_per_res: dict[str, list] = {}

files = sorted(PARENT_DIR.glob("predicted_LIS_res*.geojson"))
if not files:
    raise FileNotFoundError(f"No predicted_LIS_res*.geojson found in {PARENT_DIR}")

print(f"Reading {len(files)} files …")
for f in files:
    # predicted_LIS_res10_150m → res=10, radius=150
    stem  = f.stem                      # predicted_LIS_res10_150m
    parts = stem.split("_res")[1]       # "10_150m"
    res, radius = parts.split("_")      # "10", "150m"
    radius = radius.rstrip("m")         # "150"

    radii_per_res.setdefault(res, [])
    if radius not in radii_per_res[res]:
        radii_per_res[res].append(radius)

    key = f"{res}_{radius}"
    print(f"  {f.name}")
    gdf = gpd.read_file(f)

    if res not in geom_data:
        gd = {}
        for _, row in gdf.iterrows():
            coords = [
                [round(c[0], 6), round(c[1], 6)]
                for c in row.geometry.exterior.coords
            ]
            gd[row["h3_index"]] = coords
        geom_data[res] = gd

    vd = {}
    for _, row in gdf.iterrows():
        entry = {}
        for col in NUMERIC_VARS:
            if col in gdf.columns:
                v = row[col]
                entry[col] = round(float(v), 6) if v == v else None  # NaN guard
        for col in CATEGORICAL_VARS:
            if col in gdf.columns:
                entry[col] = str(row[col])
        vd[row["h3_index"]] = entry
    val_data[key] = vd

for res in radii_per_res:
    radii_per_res[res] = sorted(radii_per_res[res], key=int)

# ---------------------------------------------------------------------------
# Read station actuals from current_LIS.geojson
# ---------------------------------------------------------------------------
stations_path = PARENT_DIR / "current_LIS.geojson"
station_list  = []
if stations_path.exists():
    print("Reading current_LIS.geojson (station actuals) …")
    sgdf = gpd.read_file(stations_path).to_crs("EPSG:4326")
    for _, row in sgdf.iterrows():
        station_list.append({
            "name":    row["Nombre"],
            "lat":     round(row.geometry.y, 6),
            "lon":     round(row.geometry.x, 6),
            "LIS":     round(float(row["Total_Redistribution_Burden_hrs"]), 1),
            "LIS_hi":  round(float(row["LIS_high_bike_hours"]), 1),
            "LIS_lo":  round(float(row["LIS_low_bike_hours"]), 1),
            "score":   round(float(row["LIS_score"]), 4),
        })

print("Serialising data …")
geoms_js    = json.dumps(geom_data,     separators=(",", ":"))
vals_js     = json.dumps(val_data,      separators=(",", ":"))
vars_js     = json.dumps(VARIABLES)
cat_js      = json.dumps(CATEGORICAL_VARS)
radii_js    = json.dumps(radii_per_res)
stations_js = json.dumps(station_list,  separators=(",", ":"))

# ---------------------------------------------------------------------------
# HTML template
# ---------------------------------------------------------------------------
template = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>Rebalancing Need Explorer</title>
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
    .field select:focus { outline: none; border-color: #ff7733; }
    .field label.toggle { display: flex; align-items: center; gap: 8px; cursor: pointer; font-size: 12px; color: #ccc; }
    .field input[type=checkbox] { accent-color: #ff7733; width: 14px; height: 14px; }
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
    #legend-cats   { display: none; }
    .cat-row       { display: flex; align-items: center; gap: 6px; margin-top: 4px; }
    .cat-swatch    { width: 12px; height: 12px; border-radius: 3px; flex-shrink: 0; }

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
  <h3>Rebalancing Need</h3>
  <div class="field">
    <label>Resolution</label>
    <select id="sel-res"></select>
  </div>
  <div class="field">
    <label>Radius (m)</label>
    <select id="sel-radius"></select>
  </div>
  <div class="field">
    <label>Variable</label>
    <select id="sel-var"></select>
  </div>
  <div class="field">
    <label class="toggle">
      <input type="checkbox" id="chk-stations" checked/>
      Show observed stations
    </label>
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
  <div id="legend-cats"></div>
</div>

<script>
const GEOMS         = %%%GEOMS%%%;
const VALS          = %%%VALS%%%;
const VARS          = %%%VARS%%%;
const CAT_VARS      = %%%CATS%%%;
const RADII_PER_RES = %%%RADII%%%;
const STATIONS      = %%%STATIONS%%%;

// Colour palette: blue → cyan → green → yellow → red (orange-red tones for LIS)
const PALETTE = [
  [0.00, [0,   0,   200]],
  [0.25, [0,   160, 220]],
  [0.50, [80,  220, 100]],
  [0.75, [255, 160,  20]],
  [1.00, [210,  20,  20]],
];

const CAT_COLORS = {
  "actual": "#ff7733",
  "blend":  "#4488cc",
  "True":   "#ff7733",
  "False":  "#4488cc",
};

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
  return `rgb(210,20,20)`;
}

function gradientCSS() {
  return PALETTE.map(([t,[r,g,b]]) => `rgb(${r},${g},${b}) ${t*100}%`).join(", ");
}

const map = L.map("map", { preferCanvas: true }).setView([43.318, -1.981], 13);
L.tileLayer("https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png", {
  attribution: "© OpenStreetMap © CartoDB", maxZoom: 19
}).addTo(map);

let activeLayer   = null;
let stationLayer  = null;

// Station markers
function buildStationLayer() {
  if (stationLayer) map.removeLayer(stationLayer);
  stationLayer = L.layerGroup();
  STATIONS.forEach(s => {
    const color = valueToColor(s.score);
    const m = L.circleMarker([s.lat, s.lon], {
      radius: 7, fillColor: color, color: "#fff",
      weight: 1.5, fillOpacity: 1,
    });
    m.bindTooltip(
      `<b>${s.name}</b><br>` +
      `LIS score: <b>${s.score.toFixed(4)}</b><br>` +
      `Total burden: ${s.LIS.toLocaleString()} h<br>` +
      `High: ${s.LIS_hi} h &nbsp; Low: ${s.LIS_lo} h`,
      { sticky: true, opacity: 1 }
    );
    stationLayer.addLayer(m);
  });
  if (document.getElementById("chk-stations").checked) {
    stationLayer.addTo(map);
  }
}

function render() {
  const res     = document.getElementById("sel-res").value;
  const radius  = document.getElementById("sel-radius").value;
  const varName = document.getElementById("sel-var").value;
  const key     = `${res}_${radius}`;

  const valMap  = VALS[key];
  const geomMap = GEOMS[res];
  if (!valMap || !geomMap) return;

  const isCat = CAT_VARS.includes(varName);

  let vmin = Infinity, vmax = -Infinity;
  if (!isCat) {
    for (const v of Object.values(valMap)) {
      const x = v[varName];
      if (x != null && isFinite(x)) { if (x < vmin) vmin = x; if (x > vmax) vmax = x; }
    }
  }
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
      let color = "#444";
      if (v != null) {
        color = isCat
          ? (CAT_COLORS[v] || "#888")
          : valueToColor((v - vmin) / vrange);
      }
      const isActual = valMap[feat.properties.h3_index]?.score_source === "actual";
      return {
        fillColor: color, color: isActual ? "#fff" : color,
        weight: isActual ? 1.5 : 0.2, fillOpacity: 0.82
      };
    },
    onEachFeature: (feat, layer) => {
      const h3  = feat.properties.h3_index;
      const v   = feat.properties.val;
      const rec = valMap[h3] || {};
      const src = rec.score_source ?? "";
      const display = v == null ? "N/A"
        : typeof v === "number"
          ? v.toLocaleString("en", { maximumFractionDigits: 4 })
          : v;
      const extra = varName !== "LIS_score" && rec["LIS_score"] != null
        ? `<br><span style="color:#aaa">LIS score: ${rec["LIS_score"].toFixed(4)}</span>`
        : "";
      layer.bindTooltip(
        `<b>${varName}</b>: ${display}${extra}<br>` +
        `<span style="color:#aaa">source: ${src}</span><br>` +
        `<small style="color:#888">${h3}</small>`,
        { sticky: true, opacity: 1 }
      );
    }
  }).addTo(map);

  // Keep stations on top
  if (stationLayer && document.getElementById("chk-stations").checked) {
    stationLayer.addTo(map);
  }

  // Legend
  document.getElementById("legend-title").textContent = varName;
  const barEl  = document.getElementById("legend-bar");
  const labsEl = document.getElementById("legend-labels");
  const catsEl = document.getElementById("legend-cats");

  if (isCat) {
    barEl.style.display  = "none";
    labsEl.style.display = "none";
    catsEl.style.display = "block";
    catsEl.innerHTML     = Object.entries(CAT_COLORS).map(([k,c]) =>
      `<div class="cat-row"><div class="cat-swatch" style="background:${c}"></div><span>${k}</span></div>`
    ).join("");
  } else {
    barEl.style.display  = "block";
    labsEl.style.display = "flex";
    catsEl.style.display = "none";
    barEl.style.background = `linear-gradient(to right, ${gradientCSS()})`;
    document.getElementById("legend-min").textContent =
      vmin.toLocaleString("en", { maximumFractionDigits: 4 });
    document.getElementById("legend-max").textContent =
      vmax.toLocaleString("en", { maximumFractionDigits: 4 });
  }

  document.getElementById("info").textContent =
    `${features.length.toLocaleString()} hexagons · res ${res} · ${radius} m radius`;
}

// Populate resolution dropdown
const selRes = document.getElementById("sel-res");
Object.keys(RADII_PER_RES).sort().forEach(res => {
  const o = document.createElement("option");
  o.value = res; o.textContent = "Resolution " + res;
  selRes.appendChild(o);
});

function updateRadii() {
  const selR = document.getElementById("sel-radius");
  selR.innerHTML = "";
  (RADII_PER_RES[selRes.value] || []).forEach(r => {
    const o = document.createElement("option");
    o.value = r; o.textContent = r + " m";
    selR.appendChild(o);
  });
}

const selVar = document.getElementById("sel-var");
VARS.forEach(v => {
  const o = document.createElement("option");
  o.value = v; o.textContent = v;
  selVar.appendChild(o);
});

selRes.addEventListener("change", () => { updateRadii(); render(); });
document.getElementById("sel-radius").addEventListener("change", render);
selVar.addEventListener("change", render);
document.getElementById("chk-stations").addEventListener("change", () => {
  if (!stationLayer) return;
  if (document.getElementById("chk-stations").checked) {
    stationLayer.addTo(map);
  } else {
    map.removeLayer(stationLayer);
  }
});

updateRadii();
buildStationLayer();
render();
</script>
</body>
</html>
"""

html = (template
    .replace("%%%GEOMS%%%",    geoms_js)
    .replace("%%%VALS%%%",     vals_js)
    .replace("%%%VARS%%%",     vars_js)
    .replace("%%%CATS%%%",     cat_js)
    .replace("%%%RADII%%%",    radii_js)
    .replace("%%%STATIONS%%%", stations_js))

OUT_HTML.write_text(html, encoding="utf-8")
size_kb = OUT_HTML.stat().st_size // 1024
print(f"\n→ {OUT_HTML}  ({size_kb} KB)")
print("Open in a browser — no server needed.")
