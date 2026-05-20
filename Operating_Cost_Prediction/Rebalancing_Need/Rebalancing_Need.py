"""
Rebalancing Need (LIS) from decensored occupancy data.

Computes per station-day:
  - LIS_high_bike_hours : bike-hours spent above +I_th
  - LIS_low_bike_hours  : bike-hours spent below -I_th
  - LIS_bike_hours      : total (high + low)

Then per station:
  - Total_Redistribution_Burden_hrs
  - Ranks (Total, Low_bike, High_bike)

Output:
  - current_LIS.geojson  (station points with LIS metrics, h3_10, h3_11)
"""

from __future__ import annotations

import os
from pathlib import Path

import geopandas as gpd
import pandas as pd
from tqdm.auto import tqdm

tqdm.pandas()

# ── Paths ─────────────────────────────────────────────────────────────────────
current_dir  = Path(__file__).parent
project_dir  = current_dir.parent.parent

INPUT_CSV     = project_dir / "data" / "Dependent_Datasets" / "Trip_Data" / "Decensorization" / "Occupancy_decensored.csv"
STATIONS_GPKG = project_dir / "data" / "Dependent_Datasets" / "Station_Data" / "stations.gpkg"

I_th = 10  # imbalance threshold (bikes)

# ── Load ──────────────────────────────────────────────────────────────────────
print("Loading data...")
df       = pd.read_csv(INPUT_CSV)
stations = gpd.read_file(STATIONS_GPKG)[["Nombre", "h3_res_10", "h3_res_11", "geometry"]].rename(
    columns={"h3_res_10": "h3_10", "h3_res_11": "h3_11"}
)

print(f"  {len(df):,} station-day rows")

# ── LIS calculation ───────────────────────────────────────────────────────────
def calculate_lis(row, threshold=I_th):
    ts_str   = row["Timeseries"]
    date_str = row["Date"]
    initial  = row["Initial occupation"]

    if pd.isna(ts_str) or ts_str == "[]":
        events = []
    else:
        try:
            events = eval(ts_str, {"Timestamp": pd.Timestamp})
        except Exception:
            print(f"  Parse error: {row.get('Station_Name', '?')} {date_str}")
            events = []

    start_of_day = pd.to_datetime(date_str, format="%d/%m/%Y")
    end_of_day   = start_of_day + pd.Timedelta(days=1)

    lis_high = lis_low = 0.0
    current_time = start_of_day
    current_occ  = float(initial)

    for event in events:
        if len(event) != 3:
            continue
        t, occ_before, change = event
        dt = (t - current_time).total_seconds()
        if dt > 0:
            lis_high += max(0, current_occ - threshold) * dt
            lis_low  += max(0, -threshold - current_occ) * dt
        current_time = t
        current_occ += change

    dt = (end_of_day - current_time).total_seconds()
    if dt > 0:
        lis_high += max(0, current_occ - threshold) * dt
        lis_low  += max(0, -threshold - current_occ) * dt

    return lis_high / 3600.0, lis_low / 3600.0


print(f"Calculating LIS (I_th={I_th})...")
lis_results = df.progress_apply(
    lambda row: pd.Series(dict(zip(
        ["LIS_high_bike_hours", "LIS_low_bike_hours"],
        calculate_lis(row)
    ))),
    axis=1,
)
df[["LIS_high_bike_hours", "LIS_low_bike_hours"]] = lis_results
df["LIS_bike_hours"] = df["LIS_high_bike_hours"] + df["LIS_low_bike_hours"]

# ── Per-station burden ────────────────────────────────────────────────────────
station_burden = (
    df.groupby("Station_Name", as_index=False)
    [["LIS_high_bike_hours", "LIS_low_bike_hours"]]
    .sum()
)
station_burden["Total_Redistribution_Burden_hrs"] = (
    station_burden["LIS_high_bike_hours"] + station_burden["LIS_low_bike_hours"]
)
station_burden = station_burden.sort_values("Total_Redistribution_Burden_hrs", ascending=False)
station_burden["Total_Rank"]     = station_burden["Total_Redistribution_Burden_hrs"].rank(ascending=False, method="min")
station_burden["Low_bike_Rank"]  = station_burden["LIS_low_bike_hours"].rank(ascending=False, method="min")
station_burden["High_bike_Rank"] = station_burden["LIS_high_bike_hours"].rank(ascending=False, method="min")

print("\nTop 10 stations by redistribution burden:")
print(station_burden[["Station_Name", "Total_Redistribution_Burden_hrs", "LIS_high_bike_hours", "LIS_low_bike_hours"]].head(10).to_string(index=False))

# ── Merge with station points & save ─────────────────────────────────────────
print("\nMerging with station points...")
result = stations.merge(
    station_burden[[
        "Station_Name", "LIS_high_bike_hours", "LIS_low_bike_hours",
        "Total_Redistribution_Burden_hrs", "Total_Rank", "Low_bike_Rank", "High_bike_Rank",
    ]],
    left_on="Nombre", right_on="Station_Name", how="left"
).drop(columns="Station_Name")

lis_min = result["Total_Redistribution_Burden_hrs"].min()
lis_max = result["Total_Redistribution_Burden_hrs"].max()
result["LIS_score"] = (result["Total_Redistribution_Burden_hrs"] - lis_min) / (lis_max - lis_min)

out_path = current_dir / "current_LIS.geojson"
if out_path.exists():
    os.remove(out_path)
result.to_file(out_path, driver="GeoJSON")
print(f"  Saved → {out_path}")
print(f"  {result['Total_Redistribution_Burden_hrs'].notna().sum()} of {len(result)} stations matched")

print("\nDone.")
