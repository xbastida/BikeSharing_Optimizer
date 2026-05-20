# Dependent Datasets Pipeline

This folder turns raw Dbizi trip records into station-level metrics ready for the optimizer. There are **three corrections** applied in sequence, each fixing a different flaw in the raw data.

---

## The problem with raw trip data

The raw `trips.csv` undercounts real activity in two distinct ways:

1. **Censoring** — when a station is full, bikes that wanted to arrive simply couldn't, so those trips were never recorded. Same when a station is empty and bikes wanted to leave. The system logged these as full/empty episodes but the missing trips are invisible in the trip file.

2. **Broken days** — some days a station was completely offline (maintenance, vandalism, power failure). Those days show zero departures and zero arrivals, which drags down the station's true annual total if left uncorrected.

Both problems cause the optimizer to underestimate how much demand a location actually has, and therefore to undervalue busy stations that happened to be broken or censored often.

---

## Input data

| File | What it contains |
|------|-----------------|
| `Trip_Data/trips.csv` | Every bike trip recorded in 2024: start station, end station, timestamps |
| `Trip_Data/Full_Stations_2024.csv` | Time windows when a station had **no free docks** (arrivals were blocked) |
| `Trip_Data/Empty_Stations_2024.csv` | Time windows when a station had **no bikes** (departures were blocked) |
| `Station_Data/stations.gpkg` | The 70 physical stations: name, location, dock capacity, H3 index |

---

## Step 1 — `Trip_Data/Occupancy_Calculation.py`

**Reconstructs the bike-count curve for every station and every day.**

The raw trips file tells you when bikes moved but not how many bikes were sitting at each station at any given moment. This script replays all arrivals (+1) and departures (−1) in time order to reconstruct that curve.

**Output:** `Trip_Data/Occupancy.csv` — one row per station × day with departure count, arrival count, station capacity, and the full minute-by-minute timeseries.

---

## Step 2 — `Trip_Data/Decensorization/Decensorize.py`

**Fixes censoring: recovers trips that were blocked and never recorded.**

Using the full/empty episode files it estimates — via a Poisson model calibrated on historical trip rates per station, hour and weekday — how many arrivals were missed during full episodes and how many departures were missed during empty episodes. Those synthetic events are injected back into the timeseries and the departure/arrival counts are updated.

**Input:** `Occupancy.csv` + full/empty episodes + `trips.csv` (for rate estimation)

**Output:** `Decensorization/Occupancy_decensored.csv` — same schema as `Occupancy.csv` but with censored trips restored. Also produces `synthetic_events.csv` as an audit log.

---

## Step 3 — `Calculate_Num_Trips.py`

**Fixes broken days and produces the final per-station trip totals.**

Reads `Occupancy_decensored.csv` (not the raw `Occupancy.csv` — both corrections should be applied). Any station-day where both departures and arrivals are zero is treated as a broken day. For each broken day it substitutes the station's mean activity for the same season block and weekday type, computed only from operational days:

| Season block | Months |
|---|---|
| Feb–Apr | February, March, April |
| May–Jul | May, June, July |
| Aug–Oct | August, September, October |
| Nov–Jan | November, December, January |

It also computes each station's **influence area** (300 m buffer, split proportionally where buffers overlap) and a **corrected usage** metric (total trips ÷ influence area).

**Output:** `station_trip_counts.csv` and `station_trip_counts.geojson`

---

## Why this order matters

Each step feeds the next. Skipping or reordering them would mix corrected and uncorrected numbers:

```
trips.csv
Full/Empty episodes          ─┐
stations.gpkg                 │
                              ▼
               Occupancy_Calculation.py
                              │
                       Occupancy.csv
                              │
               Decensorize.py (fix censored trips)
                              │
                  Occupancy_decensored.csv
                              │
               Calculate_Num_Trips.py (fix broken days + sum)
                              │
                  station_trip_counts.csv / .geojson
```

Using `Occupancy.csv` directly in Step 3 would leave censored trips missing from the totals. Using `Occupancy_decensored.csv` ensures both the censored trips and the broken-day estimates are included before the final sum.
