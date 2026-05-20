"""
Compare Occupancy.csv vs Occupancy_decensored.csv and produce:
  1. A printed statistical report
  2. An interactive HTML map — hover any station to see full/empty time,
     trip counts, synthetic additions, broken days, and more.
"""

from pathlib import Path
import pandas as pd
import numpy as np
import geopandas as gpd
import folium
from folium.features import GeoJsonTooltip

# ── Paths ─────────────────────────────────────────────────────────────────────
current_dir   = Path(__file__).parent
trip_data_dir = current_dir.parent

occ_path     = trip_data_dir / "Occupancy.csv"
dec_path     = current_dir   / "Occupancy_decensored.csv"
syn_path     = current_dir   / "synthetic_events.csv"
full_path    = trip_data_dir / "Full_Stations_2024.csv"
empty_path   = trip_data_dir / "Empty_Stations_2024.csv"
stations_path = trip_data_dir.parent / "Station_Data" / "stations.gpkg"

# ── Load ──────────────────────────────────────────────────────────────────────
occ      = pd.read_csv(occ_path)
dec      = pd.read_csv(dec_path)
syn      = pd.read_csv(syn_path)
full_ep  = pd.read_csv(full_path,  encoding="utf-16le")
empty_ep = pd.read_csv(empty_path, encoding="utf-16le")
stations = gpd.read_file(stations_path).to_crs(epsg=4326)

syn["Timestamp"]   = pd.to_datetime(syn["Timestamp"])
syn["month"]       = syn["Timestamp"].dt.month
syn["month_name"]  = syn["Timestamp"].dt.strftime("%B")

# ── Row-level diff ────────────────────────────────────────────────────────────
diff = pd.DataFrame({
    "Station_Name": occ["Station_Name"],
    "Date":         occ["Date"],
    "Weekday":      occ["Weekday"],
    "added_dep":    dec["Number of departures"] - occ["Number of departures"],
    "added_arr":    dec["Number of arrivals"]   - occ["Number of arrivals"],
    "orig_dep":     occ["Number of departures"],
    "orig_arr":     occ["Number of arrivals"],
    "broken":       (occ["Number of departures"] == 0) & (occ["Number of arrivals"] == 0),
})
diff["added_total"] = diff["added_dep"] + diff["added_arr"]
diff["Date_dt"]     = pd.to_datetime(diff["Date"], format="%d/%m/%Y")
diff["month_name"]  = diff["Date_dt"].dt.strftime("%B")
diff["month"]       = diff["Date_dt"].dt.month

SEP = "─" * 60

# ── 1. Overall summary ────────────────────────────────────────────────────────
total_orig = occ["Number of departures"].sum() + occ["Number of arrivals"].sum()
total_dec  = dec["Number of departures"].sum() + dec["Number of arrivals"].sum()
added      = total_dec - total_orig
pct        = added / total_orig * 100 if total_orig > 0 else 0

print(SEP)
print("OVERALL SUMMARY")
print(SEP)
print(f"  Original trips (dep + arr):    {total_orig:>10,.0f}")
print(f"  Decensored trips (dep + arr):  {total_dec:>10,.0f}")
print(f"  Synthetic trips added:         {added:>10,.0f}  (+{pct:.1f}%)")
print(f"    of which departures:         {diff['added_dep'].sum():>10,.0f}")
print(f"    of which arrivals:           {diff['added_arr'].sum():>10,.0f}")
print(f"  Station-days affected (≥1):    {(diff['added_total'] > 0).sum():>10,}")
print(f"  Broken days detected:          {diff['broken'].sum():>10,}")
print()

# ── 2. Per-station stats ──────────────────────────────────────────────────────
by_station = diff.groupby("Station_Name").agg(
    orig_dep   = ("orig_dep",    "sum"),
    orig_arr   = ("orig_arr",    "sum"),
    added_dep  = ("added_dep",   "sum"),
    added_arr  = ("added_arr",   "sum"),
    added_total= ("added_total", "sum"),
    broken_days= ("broken",      "sum"),
).copy()
by_station["orig_total"]   = by_station["orig_dep"] + by_station["orig_arr"]
by_station["dec_total"]    = by_station["orig_total"] + by_station["added_total"]
by_station["pct_increase"] = (
    by_station["added_total"] / by_station["orig_total"].replace(0, np.nan) * 100
).fillna(0).round(2)
by_station = by_station.sort_values("added_total", ascending=False)

print(SEP)
print("TOP 15 STATIONS BY SYNTHETIC TRIPS ADDED")
print(SEP)
print(f"{'Station':<45} {'Added':>7} {'Orig':>8} {'%':>7} {'Broken days':>12}")
print("─" * 83)
for station, row in by_station.head(15).iterrows():
    print(f"{station:<45} {row['added_total']:>7.0f} {row['orig_total']:>8.0f} "
          f"{row['pct_increase']:>6.1f}% {row['broken_days']:>12.0f}")
print()

# ── 3. Per-month breakdown ────────────────────────────────────────────────────
by_month = (
    diff.groupby(["month", "month_name"])[["added_dep", "added_arr", "added_total"]]
    .sum().reset_index().sort_values("month")
)
print(SEP)
print("SYNTHETIC TRIPS BY MONTH")
print(SEP)
print(f"{'Month':<12} {'Dep':>7} {'Arr':>7} {'Total':>7}")
print("─" * 37)
for _, row in by_month.iterrows():
    print(f"{row['month_name']:<12} {row['added_dep']:>7.0f} {row['added_arr']:>7.0f} {row['added_total']:>7.0f}")
print()

# ── 4. Full / empty episode summary per station ───────────────────────────────
full_ep["Duration_min"]  = pd.to_numeric(full_ep["Duration"],  errors="coerce") / 60
empty_ep["Duration_min"] = pd.to_numeric(empty_ep["Duration"], errors="coerce") / 60

full_agg = full_ep.groupby("Station Name").agg(
    full_episodes      = ("Duration", "count"),
    full_total_min     = ("Duration_min", "sum"),
).rename_axis("Station_Name")

empty_agg = empty_ep.groupby("Station Name").agg(
    empty_episodes     = ("Duration", "count"),
    empty_total_min    = ("Duration_min", "sum"),
).rename_axis("Station_Name")

print(SEP)
print("CENSORING SOURCE BREAKDOWN (synthetic events log)")
print(SEP)
src = syn.groupby(["Censoring source", "Synthetic event type"]).size().reset_index(name="count")
for _, row in src.iterrows():
    print(f"  {row['Censoring source']:<8}  {row['Synthetic event type']:<10}  {row['count']:>7,}")
print()

# ── 5. Relative increase ranking ──────────────────────────────────────────────
rel = by_station.sort_values("pct_increase", ascending=False)
print(SEP)
print("TOP 10 STATIONS BY RELATIVE INCREASE")
print(SEP)
print(f"{'Station':<45} {'Added':>7} {'Original':>9} {'% increase':>11}")
print("─" * 76)
for station, row in rel.head(10).iterrows():
    print(f"{station:<45} {row['added_total']:>7.0f} {row['orig_total']:>9.0f} {row['pct_increase']:>10.1f}%")
print()

# ── 6. Build map ──────────────────────────────────────────────────────────────
print("Building map...")

# Merge all per-station stats into stations GeoDataFrame
stats = by_station.join(full_agg,  how="left").join(empty_agg, how="left").fillna(0)
stats["full_total_h"]  = (stats["full_total_min"]  / 60).round(1)
stats["empty_total_h"] = (stats["empty_total_min"] / 60).round(1)

# stations.gpkg uses "Nombre" — match to Station_Name index
map_gdf = stations.set_index("Nombre").join(stats, how="left").fillna(0).reset_index()
map_gdf = map_gdf.rename(columns={"Nombre": "Station_Name"})

# Colour by % increase (blue → red)
max_pct = map_gdf["pct_increase"].max() or 1

def pct_to_color(pct):
    ratio = min(pct / max_pct, 1.0)
    r = int(255 * ratio)
    b = int(255 * (1 - ratio))
    return f"#{r:02x}33{b:02x}"

map_gdf["color"] = map_gdf["pct_increase"].apply(pct_to_color)

m = folium.Map(location=[43.318, -1.981], zoom_start=14, tiles="CartoDB positron")

for _, row in map_gdf.iterrows():
    lat = row.geometry.y
    lon = row.geometry.x

    tooltip_html = (
        f"<b>{row['Station_Name']}</b><br>"
        f"─────────────────────────<br>"
        f"<b>Original trips:</b> {int(row['orig_total']):,}<br>"
        f"&nbsp;&nbsp;Departures: {int(row['orig_dep']):,} &nbsp; Arrivals: {int(row['orig_arr']):,}<br>"
        f"<b>After decensorization:</b> {int(row['dec_total']):,}<br>"
        f"&nbsp;&nbsp;Synthetic added: {int(row['added_total']):,} "
        f"(+{row['pct_increase']:.1f}%)<br>"
        f"&nbsp;&nbsp;&nbsp;→ dep: +{int(row['added_dep']):,} &nbsp; arr: +{int(row['added_arr']):,}<br>"
        f"─────────────────────────<br>"
        f"<b>Time station was FULL:</b> {row['full_total_h']:.1f} h "
        f"({int(row['full_episodes'])} episodes)<br>"
        f"<b>Time station was EMPTY:</b> {row['empty_total_h']:.1f} h "
        f"({int(row['empty_episodes'])} episodes)<br>"
        f"<b>Broken days (0 activity):</b> {int(row['broken_days'])}<br>"
        f"<b>Dock capacity:</b> {int(row['Total de anclajes'])}"
    )

    folium.CircleMarker(
        location=[lat, lon],
        radius=9,
        color="white",
        weight=1.2,
        fill=True,
        fill_color=row["color"],
        fill_opacity=0.85,
        tooltip=folium.Tooltip(tooltip_html, sticky=True),
    ).add_to(m)

# Legend
legend_html = """
<div style="position:fixed;bottom:30px;left:30px;z-index:1000;background:white;
     padding:12px 16px;border-radius:8px;box-shadow:2px 2px 6px rgba(0,0,0,.3);
     font-size:13px;line-height:1.6">
  <b>% increase from decensorization</b><br>
  <span style="color:#0033ff">●</span> Low (0 %)<br>
  <span style="color:#7f337f">●</span> Medium<br>
  <span style="color:#ff3300">●</span> High<br>
  <br><i>Hover a station for details</i>
</div>
"""
m.get_root().html.add_child(folium.Element(legend_html))

out_map = current_dir / "decensorization_map.html"
m.save(str(out_map))
print(f"Map saved → {out_map}")
print(SEP)
print("Done.")
