"""
Decensorize the Occupancy dataset by injecting synthetic arrival/departure events
during full/empty station episodes, using observed trip rate patterns.

Inputs:
  - Trip_Data/Occupancy.csv          : occupancy timeseries per station×day
  - Trip_Data/trips.csv              : real trips (rate estimation source)
  - Trip_Data/Full_Stations_2024.csv : full-station episodes (utf-16le)
  - Trip_Data/Empty_Stations_2024.csv: empty-station episodes (utf-16le)

Outputs (in this folder):
  - Occupancy_decensored.csv         : occupancy with synthetic events merged in
  - synthetic_events.csv             : log of every synthetic event injected
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
current_dir = Path(__file__).parent
trip_data_dir = current_dir.parent

occupancy_path = trip_data_dir / "Occupancy.csv"
trips_path = trip_data_dir / "trips.csv"
full_path = trip_data_dir / "Full_Stations_2024.csv"
empty_path = trip_data_dir / "Empty_Stations_2024.csv"

# ---------------------------------------------------------------------------
# Load the shared helper module from its canonical location
# ---------------------------------------------------------------------------
_helper_path = (
    Path(__file__).parents[4]
    / "data"
    / "Rides"
    / "Redistribution_burden"
    / "decensorize_synthetic_trips.py"
)
if not _helper_path.is_file():
    raise FileNotFoundError(
        f"Helper module not found at {_helper_path}. "
        "Check that the path to decensorize_synthetic_trips.py is correct."
    )
_mod_name = "decensorize_synthetic_trips"
sys.modules.pop(_mod_name, None)
_spec = importlib.util.spec_from_file_location(_mod_name, _helper_path)
_dec = importlib.util.module_from_spec(_spec)
sys.modules[_mod_name] = _dec
_spec.loader.exec_module(_dec)

build_station_level_synthetic_events = _dec.build_station_level_synthetic_events
merge_synthetic_events_into_complete_2024 = _dec.merge_synthetic_events_into_complete_2024

# ---------------------------------------------------------------------------
# Load data
# ---------------------------------------------------------------------------
print("Loading occupancy dataset...")
occupancy = pd.read_csv(occupancy_path, encoding="utf-8")
print(f"  {len(occupancy):,} rows")

print("Loading trips (for rate estimation)...")
trips_real = pd.read_csv(trips_path, encoding="utf-8", low_memory=False)
trips_real["Fecha de inicio"] = pd.to_datetime(trips_real["Fecha de inicio"], errors="coerce")
trips_real["Fecha de fin"] = pd.to_datetime(trips_real["Fecha de fin"], errors="coerce")
print(f"  {len(trips_real):,} trips")

print("Loading full/empty station episodes...")
full_moments = pd.read_csv(full_path, encoding="utf-16le")
empty_moments = pd.read_csv(empty_path, encoding="utf-16le")
full_moments["Start"] = pd.to_datetime(full_moments["Start"], errors="coerce")
full_moments["End"] = pd.to_datetime(full_moments["End"], errors="coerce")
empty_moments["Start"] = pd.to_datetime(empty_moments["Start"], errors="coerce")
empty_moments["End"] = pd.to_datetime(empty_moments["End"], errors="coerce")
print(f"  {len(full_moments):,} full episodes, {len(empty_moments):,} empty episodes")

# Derive year from trips data for weekday frequency table
year = int(trips_real["Fecha de inicio"].dropna().dt.year.mode().iloc[0])
print(f"  Using year={year} for weekday rate normalisation")

# ---------------------------------------------------------------------------
# Build synthetic events
# ---------------------------------------------------------------------------
print("\nBuilding synthetic events (Poisson rates, max 25 per episode)...")
rng = np.random.default_rng(42)
synthetic_events = build_station_level_synthetic_events(
    trips_real,
    full_moments,
    empty_moments,
    year=year,
    rng=rng,
    status_filter="NORMAL",
    service_start_hour=6,
    max_synthetic_per_episode=25,
)
print(f"  Synthetic events generated: {len(synthetic_events):,}")
print(synthetic_events["Synthetic event type"].value_counts(dropna=False))

# ---------------------------------------------------------------------------
# Merge synthetic events into occupancy timeseries
# ---------------------------------------------------------------------------
print("\nMerging synthetic events into occupancy timeseries...")
occupancy_decensored = merge_synthetic_events_into_complete_2024(occupancy, synthetic_events)
print(f"  Done. Rows: {len(occupancy_decensored):,}")

# ---------------------------------------------------------------------------
# Save outputs
# ---------------------------------------------------------------------------
out_occupancy = current_dir / "Occupancy_decensored.csv"
out_events = current_dir / "synthetic_events.csv"

occupancy_decensored.to_csv(out_occupancy, index=False, encoding="utf-8")
synthetic_events.to_csv(out_events, index=False, encoding="utf-8")

print(f"\nSaved decensored occupancy → {out_occupancy}")
print(f"Saved synthetic events log  → {out_events}")
