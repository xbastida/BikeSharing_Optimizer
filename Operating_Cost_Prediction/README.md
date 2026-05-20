# Operating Cost Prediction

This folder estimates how expensive each location in the city would be to operate as a bike-sharing station, and predicts those costs across all city hexagons. The goal is to feed the optimizer with a **rebalancing cost surface** — so it can trade off placing stations where demand is high against placing them where operating them would be cheap.

Three independent cost pillars are computed, each capturing a different aspect of operating difficulty. Together they describe:

1. **How often the station is in a bad imbalance state** (LIS)
2. **How unpredictably it fluctuates day to day** (STD)
3. **How hard it is to reach physically for rebalancing vehicles** (Distance to road corridors)

---

## Pillar 1 — Rebalancing Need (LIS)

**Folder:** `Rebalancing_Need/`

### What it measures

LIS stands for **Lost Imbalance Surplus** — the bike-hours spent outside the acceptable occupancy band. For each station-day it integrates how far above or below a ±10 bike threshold the station was:

```
LIS_high = ∫ max(0, occupancy − 10) dt        [bike·hours too full]
LIS_low  = ∫ max(0, −10 − occupancy) dt       [bike·hours too empty]
Total_Redistribution_Burden_hrs = LIS_high + LIS_low
```

A station with a high LIS value forces many rebalancing trips: bikes need to be moved in or out to keep it within the usable range.

### How it is calculated

`Rebalancing_Need.py` reads `Occupancy_decensored.csv` (one row per station × day, with the full minute-by-minute event timeseries). For each row it replays the occupancy curve, accumulates the time-integral above and below the threshold, and converts seconds to hours. The result is summed per station across the full year.

### Citywide prediction

`Predict_LIS.py` extends the 69 observed station values to all city hexagons using a **KNN-IDW hybrid** approach:

1. **Feature join** — each station's observed LIS is matched to its hexagon's explanatory variables (bike lane meters, population, altitude, workers, income, POI counts, land-use entropy) from one of 6 datasets (H3 resolution 10 or 11 × 150 / 200 / 300 m buffer radius).
2. **Model selection** — 10 candidate regressors (Random Forest, Gradient Boosting, Extra Trees, Ridge, Lasso, ElasticNet, KNN, SVR, Linear Regression, Dummy mean) are compared with `RepeatedKFold(5 splits × 5 repeats)`. The best model per target is confirmed with a Wilcoxon signed-rank test against the runner-up, and validated with Leave-One-Out CV.
3. **Citywide prediction** — the winning model, trained on all 69 stations, predicts a raw value for every city hexagon.
4. **KNN-IDW blending** — the model prediction is blended with inverse-distance-weighted interpolation from the 5 nearest real stations. The blend weight depends on proximity:
   ```
   alpha = exp(−d_nearest / 600 m)
   hybrid = alpha × IDW + (1 − alpha) × model
   ```
   Station hexagons themselves are pinned to the actual observed value.
5. **Normalisation** — `Total_Redistribution_Burden_hrs` is min-max scaled to `LIS_score ∈ [0, 1]`.

**Targets predicted:** `Total_Redistribution_Burden_hrs`, `LIS_high_bike_hours`, `LIS_low_bike_hours`

**Outputs:** `predicted_LIS_res{10|11}_{150|200|300}m.geojson` (6 files) + `current_LIS.geojson` (station actuals)

**Visualisation:** `Visualize_Rebalancing_Need/generate.py` → `explorer.html`

---

## Pillar 2 — Occupancy STD

**Folder:** `Occupancy_std/`

### What it measures

STD captures how **unpredictably** a station's occupancy curve varies from day to day. A station with high STD is hard to pre-emptively rebalance — it behaves differently each day even in the same season and weekday type. A stable station (low STD) can be managed with a predictable routine.

### How it is calculated

`Occupancy_std.py` reads `Occupancy_decensored.csv` and first removes **broken days** (station-days where both departures and arrivals are zero, meaning the station was offline). For each remaining station-day it samples the occupancy curve on a 15-minute grid, building a profile vector. The per-station STD is then a seasonal and weekday-weighted average of the standard deviation of those profiles:

```
Mean_Occupancy_STD = Σ (season_block × day_type) weight × mean(std of 15-min profiles)
                     ─────────────────────────────────────────────────────────────────
                                        Σ weights
```

Season blocks: Jan–Mar, Apr–Jun, Jul–Sep, Oct–Dec. Day-type weights: weekday = 5, weekend = 2 (reflecting the operational week). Three additional predictability metrics are also computed: `Bad_State_Time_Fraction` (fraction of time beyond ±10 bikes), and `Early / High / Low_Warning_Predictability` (how concentrated the bad-state probability is in time — a concentrated pattern is easier to anticipate).

### Citywide prediction

`Predict_STD.py` follows the identical pipeline as `Predict_LIS.py`:

- Same 10 models, same nested CV + Wilcoxon selection, same LOO validation
- Same KNN-IDW hybrid blending (K = 5, σ = 600 m)
- `Mean_Occupancy_STD` is min-max scaled to `std_score ∈ [0, 1]`

**Targets predicted:** `Mean_Occupancy_STD`, `Occupancy_Curve_Stability` (= 1 / (1 + STD))

**Outputs:** `predicted_STD_res{10|11}_{150|200|300}m.geojson` (6 files) + `current_STD.geojson` (station actuals)

**Visualisation:** `Visualize_std_fields/generate.py` → `explorer.html`

---

## Pillar 3 — Distance to Major Road Corridors

**Folder:** `Dist_Major_Roads/`

### What it measures

Rebalancing vehicles travel on the road network. A station that is deep inside a pedestrian zone, a park, or a cul-de-sac requires more vehicle time to service than one next to a main road. This pillar measures **drive time from each hexagon centroid to the nearest secondary road corridor** in the city.

### How it is calculated

`corridor_distance.py` uses the OSM drive graph (downloaded once and cached as `drive_network_ss.graphml`) and the secondary road network (`secondary_roads.gpkg`):

1. All graph nodes within 35 m of a secondary road are identified as **corridor nodes** (multi-source set).
2. **Multi-source Dijkstra** is run on the *reversed* drive graph with all corridor nodes as simultaneous sources. Reversing the graph means shortest paths respect one-way rules correctly — the result for each node is the shortest drive time *to* the corridor.
3. Each hexagon centroid is snapped to its nearest graph node; its drive time is read from the Dijkstra result.
4. Times are **normalised** with a cap of 480 s (8 min): `Normalized_Time = min(drive_time / 480, 1.0)`.

**Outputs:** `principal_corridor_distance_{10|11}.geojson` — one file per H3 resolution, with `drive_time_sec`, `drive_time_min`, and `Normalized_Time` per hexagon.

---

## How the pillars feed the optimizer

The three scores are combined into a single `rebalancing_burden` signal consumed by the ILP optimizer:

```
rebalancing_burden = normalize( LIS_score × (1 + α × STD_score) )
```

where α = 0.5 by default. Distance to roads is used as a feasibility or penalty modifier. The optimizer then maximises:

```
w × demand_norm − (1 − w) × rebalancing_burden
```

with w = 0.6 by default (60 % weight on demand, 40 % on operating cost).
