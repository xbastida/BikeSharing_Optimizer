# Trip Data Pipeline

This folder contains the two scripts that turn raw trip and station data into a decensored occupancy dataset ready for downstream analysis (LIS/STD metrics, rebalancing scores, etc.).

## Scripts

### `Occupancy_Calculation.py`

Builds the occupancy time-series for every station × day combination.

**Inputs**

| File | Description |
|------|-------------|
| `trips.csv` | All bike trips (UTF-8, `YYYY-MM-DD HH:MM:SS` timestamps) |
| `../Station_Data/stations.gpkg` | Station metadata including dock capacity (`Total de anclajes`) |
| `Full_Stations_2024.csv` | Periods when each station was full (UTF-16LE) |
| `Empty_Stations_2024.csv` | Periods when each station was empty (UTF-16LE) |

**What it does**

For each station found in `trips.csv` and each calendar day in the trip date range, it reconstructs the bike-count curve by replaying departures (−1) and arrivals (+1) in chronological order, starting from 0 bikes. Station capacity is taken from the full/empty episode files and falls back to `stations.gpkg` when no episode data exists for a station.

**Output**

| File | Description |
|------|-------------|
| `Occupancy.csv` | One row per station × day with columns: `Station_Name`, `Date` (DD/MM/YYYY), `Weekday`, `Initial occupation`, `Final occupation`, `Station capacity`, `Number of departures`, `Number of arrivals`, `Timeseries` (list of `(timestamp, occupation, change)` tuples) |

---

### `Decensorization/Decensorize.py`

Corrects censoring in `Occupancy.csv` by injecting synthetic arrival and departure events during full and empty station episodes.

**Inputs**

| File | Description |
|------|-------------|
| `Occupancy.csv` | Output of `Occupancy_Calculation.py` |
| `trips.csv` | Real trips — used only to estimate historical arrival/departure rates per station, weekday and hour |
| `Full_Stations_2024.csv` | Full-station episodes (upper-bound censoring) |
| `Empty_Stations_2024.csv` | Empty-station episodes (lower-bound censoring) |

**What it does**

For each full episode a Poisson number of synthetic **arrivals** (+1) is sampled, and for each empty episode a Poisson number of synthetic **departures** (−1) is sampled. Rates are estimated from the observed trip frequency per (station, weekday, hour). Events are capped at 25 per episode and never placed in the [00:00, 06:00) window. The synthetic events are then merged into the `Timeseries` column in time order, and `Number of departures`, `Number of arrivals`, and `Final occupation` are updated accordingly.

The core logic is shared with the main pipeline via `data/Rides/Redistribution_burden/decensorize_synthetic_trips.py`, loaded dynamically to avoid duplication.

**Outputs**

| File | Description |
|------|-------------|
| `Decensorization/Occupancy_decensored.csv` | Decensored occupancy dataset, same schema as `Occupancy.csv` |
| `Decensorization/synthetic_events.csv` | Log of every synthetic event injected (station, timestamp, change, censoring source) |

---

## Typical run order

```bash
uv run python Occupancy_Calculation.py   # produces Occupancy.csv
uv run python Decensorization/Decensorize.py  # produces Occupancy_decensored.csv
```
