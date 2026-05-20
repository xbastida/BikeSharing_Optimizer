"""
Occupancy STD & predictability from decensored occupancy data.

Broken days (both departures and arrivals == 0) are excluded from all
stability and predictability calculations.

Computes per station:
  - Mean_Occupancy_STD           : seasonal/weekday-weighted mean of profile STD
  - Occupancy_Curve_Stability    : 1 / (1 + STD)
  - Bad_State_Time_Fraction      : fraction of time beyond ±I_th
  - Early_Warning_Predictability : normalized time-concentration of bad-state probability
  - High_Warning_Predictability  : same for high (above +I_th) state
  - Low_Warning_Predictability   : same for low (below -I_th) state

Output:
  - current_STD.geojson  (station points with STD/stability metrics, h3_10, h3_11)
"""

from __future__ import annotations

import os
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from tqdm.auto import tqdm

tqdm.pandas()

# ── Paths ─────────────────────────────────────────────────────────────────────
current_dir  = Path(__file__).parent
project_dir  = current_dir.parent.parent

INPUT_CSV     = project_dir / "data" / "Dependent_Datasets" / "Trip_Data" / "Decensorization" / "Occupancy_decensored.csv"
STATIONS_GPKG = project_dir / "data" / "Dependent_Datasets" / "Station_Data" / "stations.gpkg"

I_th           = 10       # imbalance threshold (bikes)
STABILITY_FREQ = "15min"  # sampling grid for stability / predictability

# ── Load ──────────────────────────────────────────────────────────────────────
print("Loading data...")
df       = pd.read_csv(INPUT_CSV)
stations = gpd.read_file(STATIONS_GPKG)[["Nombre", "h3_res_10", "h3_res_11", "geometry"]].rename(
    columns={"h3_res_10": "h3_10", "h3_res_11": "h3_11"}
)

print(f"  {len(df):,} station-day rows before filtering")

# Exclude broken days: both departures and arrivals == 0
broken_mask = (df["Number of departures"] == 0) & (df["Number of arrivals"] == 0)
n_broken = broken_mask.sum()
df = df[~broken_mask].copy()
print(f"  Excluded {n_broken:,} broken days → {len(df):,} rows remaining")

# ── Stability & predictability helpers ───────────────────────────────────────
SEASON_BLOCK_ORDER = ["Jan-Mar", "Apr-Jun", "Jul-Sep", "Oct-Dec"]
DAYTYPE_WEIGHTS    = {"weekday": 5.0, "weekend": 2.0}


def _season_block(dt):
    m = dt.month
    if m <= 3:  return "Jan-Mar"
    if m <= 6:  return "Apr-Jun"
    if m <= 9:  return "Jul-Sep"
    return "Oct-Dec"


def _day_type(row):
    w = row["Weekday"]
    if pd.notna(w):
        try:
            wi = int(w)
            if wi in (1, 2, 3, 4, 5): return "weekday"
            if wi in (0, 6, 7):       return "weekend"
        except (TypeError, ValueError):
            pass
    dt = row.get("Parsed_Date")
    if pd.notna(dt):
        return "weekday" if dt.weekday() < 5 else "weekend"
    return np.nan


def _parse_events(row):
    ts_str = row["Timeseries"]
    if pd.isna(ts_str) or ts_str == "[]":
        return []
    try:
        return eval(ts_str, {"Timestamp": pd.Timestamp})
    except Exception:
        return []


def _sample_profile(row, freq=STABILITY_FREQ):
    start = pd.to_datetime(row["Date"], format="%d/%m/%Y")
    end   = start + pd.Timedelta(days=1)
    grid  = pd.date_range(start, end, freq=freq, inclusive="left")
    deltas = np.zeros(len(grid), dtype=float)
    for ev in _parse_events(row):
        if len(ev) != 3: continue
        t, _, change = ev
        idx = np.searchsorted(grid.values, np.datetime64(t), side="left")
        if idx < len(grid):
            deltas[idx] += change
    return float(row["Initial occupation"]) + np.cumsum(deltas)


def _stack_profiles(group, freq=STABILITY_FREQ):
    return np.vstack(group.apply(_sample_profile, axis=1, freq=freq).to_numpy())


def _normalized_concentration(probs):
    total = probs.sum()
    n = len(probs)
    if total <= 0 or n <= 1: return 0.0
    q = probs / total
    return (np.square(q).sum() - 1 / n) / (1 - 1 / n)


def _seasonal_std(group, freq=STABILITY_FREQ):
    g = group.copy()
    g["Parsed_Date"]  = pd.to_datetime(g["Date"], format="%d/%m/%Y")
    g["Season_Block"] = g["Parsed_Date"].map(_season_block)
    g["Day_Type"]     = g.apply(_day_type, axis=1)
    weighted_sum = total_w = 0.0
    for block in SEASON_BLOCK_ORDER:
        blk = g[g["Season_Block"] == block]
        if blk.empty: continue
        for dtype, w in DAYTYPE_WEIGHTS.items():
            sub = blk[blk["Day_Type"] == dtype]
            if sub.empty: continue
            curves = _stack_profiles(sub, freq=freq)
            weighted_sum += w * curves.std(axis=0, ddof=0).mean()
            total_w += w
    return weighted_sum / total_w if total_w > 0 else np.nan


def _station_metrics(group, freq=STABILITY_FREQ, threshold=I_th):
    curves   = _stack_profiles(group, freq=freq)
    mean_std = _seasonal_std(group, freq=freq)
    bad      = (curves > threshold) | (curves < -threshold)
    bad_prob = bad.mean(axis=0)
    hi_prob  = (curves > threshold).mean(axis=0)
    lo_prob  = (curves < -threshold).mean(axis=0)
    return pd.Series({
        "Mean_Occupancy_STD":           mean_std,
        "Occupancy_Curve_Stability":    1.0 / (1.0 + mean_std),
        "Bad_State_Time_Fraction":      bad.mean(),
        "Early_Warning_Predictability": _normalized_concentration(bad_prob),
        "High_Warning_Predictability":  _normalized_concentration(hi_prob),
        "Low_Warning_Predictability":   _normalized_concentration(lo_prob),
        "Num_Days":                     len(group),
    })


print(f"Calculating occupancy stability & predictability ({STABILITY_FREQ} grid)...")
profile_input = df.set_index("Station_Name")[
    ["Date", "Weekday", "Timeseries", "Initial occupation", "Station capacity"]
]
station_metrics = (
    profile_input.groupby(level=0, sort=False)
    .progress_apply(_station_metrics, freq=STABILITY_FREQ, threshold=I_th)
    .reset_index()
)

station_metrics["Stability_Rank"]      = station_metrics["Occupancy_Curve_Stability"].rank(ascending=True,  method="min")
station_metrics["Predictability_Rank"] = station_metrics["Early_Warning_Predictability"].rank(ascending=False, method="min")

print("\nTop 10 stations by occupancy instability:")
print(
    station_metrics.sort_values("Mean_Occupancy_STD", ascending=False)
    [["Station_Name", "Mean_Occupancy_STD", "Occupancy_Curve_Stability", "Bad_State_Time_Fraction"]]
    .head(10)
    .to_string(index=False)
)

# ── Merge with station points & save ─────────────────────────────────────────
print("\nMerging with station points...")
result = stations.merge(
    station_metrics[[
        "Station_Name", "Mean_Occupancy_STD", "Occupancy_Curve_Stability", "Stability_Rank",
        "Bad_State_Time_Fraction", "Early_Warning_Predictability",
        "High_Warning_Predictability", "Low_Warning_Predictability", "Predictability_Rank",
        "Num_Days",
    ]],
    left_on="Nombre", right_on="Station_Name", how="left"
).drop(columns="Station_Name")

std_min = result["Mean_Occupancy_STD"].min()
std_max = result["Mean_Occupancy_STD"].max()
result["std_score"] = (result["Mean_Occupancy_STD"] - std_min) / (std_max - std_min)

out_path = current_dir / "current_STD.geojson"
if out_path.exists():
    os.remove(out_path)
result.to_file(out_path, driver="GeoJSON")
print(f"  Saved → {out_path}")
print(f"  {result['Mean_Occupancy_STD'].notna().sum()} of {len(result)} stations matched")

print("\nDone.")
