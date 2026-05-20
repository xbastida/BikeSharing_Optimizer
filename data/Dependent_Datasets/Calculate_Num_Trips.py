import math
import pandas as pd
import geopandas as gpd
import numpy as np
from pathlib import Path
from shapely.ops import polygonize, unary_union

BASE = Path(__file__).resolve().parent

RADIUS_M = 300

# ── Trip counts from Occupancy.csv ────────────────────────────────────────────
# Days where both departures and arrivals are 0 mean the station was broken.
# Those days are excluded from the mean and then imputed using the mean for that
# station / 3-month block / weekday-type before summing.

BLOCKS = {1: "Nov-Jan", 2: "Feb-Apr", 3: "Feb-Apr", 4: "Feb-Apr",
          5: "May-Jul", 6: "May-Jul", 7: "May-Jul",
          8: "Aug-Oct", 9: "Aug-Oct", 10: "Aug-Oct",
          11: "Nov-Jan", 12: "Nov-Jan"}

occ = pd.read_csv(BASE / "Trip_Data/Decensorization/Occupancy_decensored.csv")
occ["Date"] = pd.to_datetime(occ["Date"], format="%d/%m/%Y")
occ["block"] = occ["Date"].dt.month.map(BLOCKS)
occ["is_weekend"] = occ["Weekday"].isin(["Saturday", "Sunday"])
occ["broken"] = (occ["Number of departures"] == 0) & (occ["Number of arrivals"] == 0)

group_keys = ["Station_Name", "block", "is_weekend"]
valid = occ[~occ["broken"]]
dep_mean = valid.groupby(group_keys)["Number of departures"].mean().rename("dep_mean")
arr_mean = valid.groupby(group_keys)["Number of arrivals"].mean().rename("arr_mean")

occ = occ.join(dep_mean, on=group_keys).join(arr_mean, on=group_keys)
occ["eff_dep"] = np.where(occ["broken"], occ["dep_mean"], occ["Number of departures"])
occ["eff_arr"] = np.where(occ["broken"], occ["arr_mean"], occ["Number of arrivals"])

departures = occ.groupby("Station_Name")["eff_dep"].sum().round().astype(int).rename("departures")
arrivals   = occ.groupby("Station_Name")["eff_arr"].sum().round().astype(int).rename("arrivals")

stations = gpd.read_file(BASE / "Station_Data/stations.gpkg")[["ID", "Nombre", "h3_res_10", "h3_res_11", "geometry"]]
stations = stations.rename(columns={"h3_res_10": "h3_10", "h3_res_11": "h3_11"})

result = (
    stations
    .join(departures.rename_axis("Nombre"), on="Nombre")
    .join(arrivals.rename_axis("Nombre"),   on="Nombre")
    .fillna({"departures": 0, "arrivals": 0})
    .assign(
        departures=lambda d: d["departures"].astype(int),
        arrivals=lambda d: d["arrivals"].astype(int),
        total=lambda d: d["departures"] + d["arrivals"],
    )
)

# ── Influence area ────────────────────────────────────────────────────────────
# Each station gets a 300m buffer. Overlapping zones are split proportionally:
# a zone shared by k stations contributes area/k to each of those k stations.

stations_utm = stations.to_crs("EPSG:25830")
buffers = stations_utm.copy()
buffers["geometry"] = buffers.geometry.buffer(RADIUS_M)

# Build minimal "atoms" — the smallest polygonal fragments produced when all
# circle boundaries are overlaid. Each atom is fully inside or outside any
# given buffer, so its coverage count (number of buffers containing it) is exact.
all_boundaries = unary_union([g.boundary for g in buffers.geometry])
atoms = list(polygonize(all_boundaries))
atoms_gdf = gpd.GeoDataFrame(geometry=atoms, crs="EPSG:25830")

# Spatial join: for each atom find which station buffers contain it.
# Use representative_point to avoid boundary-edge ambiguity.
atoms_gdf["rep"] = atoms_gdf.geometry.representative_point()
atoms_pts = atoms_gdf.set_geometry("rep")

joined = gpd.sjoin(atoms_pts, buffers[["Nombre", "geometry"]], predicate="within", how="left")

# Count how many buffers share each atom, then compute weighted area
atom_area = atoms_gdf.geometry.area
coverage  = joined.groupby(joined.index)["Nombre"].count().rename("coverage")
atoms_gdf = atoms_gdf.join(coverage)
atoms_gdf["weighted_area"] = atom_area / atoms_gdf["coverage"]

# Sum weighted area per station
station_weighted = joined[["Nombre"]].join(atoms_gdf["weighted_area"])
influence = station_weighted.groupby("Nombre")["weighted_area"].sum().rename("Influence_Area")

result = result.join(influence, on="Nombre")
result["Influence_Area"]    = result["Influence_Area"].round(2)
result["Corrected_Usage"]  = (result["total"] / result["Influence_Area"]).round(6)

# ── Save ──────────────────────────────────────────────────────────────────────
cols = ["ID", "Nombre", "h3_10", "h3_11", "departures", "arrivals", "total", "Influence_Area", "Corrected_Usage"]

out_csv = BASE / "station_trip_counts.csv"
result[cols].to_csv(out_csv, index=False)
print(f"Saved CSV     → {out_csv}")

out_geojson = BASE / "station_trip_counts.geojson"
result[cols + ["geometry"]].to_file(out_geojson, driver="GeoJSON")
print(f"Saved GeoJSON → {out_geojson}")