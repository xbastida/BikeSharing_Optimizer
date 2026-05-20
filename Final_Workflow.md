# Dbizi Bike-Sharing Optimization — Full Workflow Documentation

**System:** Dbizi bike-sharing network, San Sebastián (Donostia), Spain  
**Spatial unit:** H3 hexagonal grid (resolution 10 ≈ 15,000 m²/cell, or resolution 11 for higher granularity)  
**Goal:** Optimally relocate and resize ~70 bike-sharing stations using data-driven demand and operating-cost predictions

---

## Table of Contents

1. [Overview](#overview)
2. [Stage 0 — Raw Data](#stage-0--raw-data)
   - [Explanatory Datasets (Features)](#explanatory-datasets-features)
   - [Dependent Datasets (Targets)](#dependent-datasets-targets)
3. [Stage 1 — Demand Prediction](#stage-1--demand-prediction)
4. [Stage 2 — Operating Cost Prediction](#stage-2--operating-cost-prediction)
   - [Pillar 1: Rebalancing Need (LIS)](#pillar-1-rebalancing-need-lis)
   - [Pillar 2: Occupancy Stability (STD)](#pillar-2-occupancy-stability-std)
   - [Pillar 3: Distance to Major Road Corridors](#pillar-3-distance-to-major-road-corridors)
   - [Final Cost Synthesis](#final-cost-synthesis)
5. [Stage 3 — Score Field Assembly](#stage-3--score-field-assembly)
6. [Stage 4 — Station Placement Optimizer](#stage-4--station-placement-optimizer)
7. [Dataset Variants & Parameter Matrix](#dataset-variants--parameter-matrix)
8. [Key Files Reference](#key-files-reference)

---

## Overview

The pipeline converts raw urban data and historical bike-usage records into an optimized placement of 70 stations across the city. Every hexagon in the city receives a **demand score** (how much cyclists want to use a station there) and an **operating cost score** (how expensive it would be to operate a station there). These two scores are combined into a single objective that an ILP optimizer maximizes.

```
data/Initial_Explanatory_Datasets/   ──┐
                                       ├──► Demand Prediction ──────────────────────┐
data/Dependent_Datasets/              ─┤                                             │
                                       └──► Operating Cost Prediction ───────────────┤
                                                                                     │
                                                                                     ▼
                                                                         Score Field Assembly
                                                                                     │
                                                                                     ▼
                                                                         ILP / SA / GA Optimizer
                                                                                     │
                                                                                     ▼
                                                                  Optimized station placement
```

All intermediate and final outputs are GeoJSON or GeoPackage files indexed by `h3_index`.

---

## Stage 0 — Raw Data

### Explanatory Datasets (Features)

**Directory:** `data/Initial_Explanatory_Datasets/`

This directory holds every raw geospatial layer used to characterize urban conditions across all city hexagons. The main ETL script is `build_dataset.py`, which fuses all layers into per-hexagon feature tables.

#### Base Hexagonal Grids

Two tessellations of the San Sebastián area are available:

| File | Resolution | Cell Count | Cell Area |
|------|-----------|-----------|----------|
| `Base_Hexagons/Base_Hexagons_10.geojson` | H3 res-10 | ~3,318 hexagons | ~15,000 m² |
| `Base_Hexagons/Base_Hexagons_11.geojson` | H3 res-11 | ~23,205 hexagons | ~2,200 m² |

Each file contains only `h3_index` + `geometry`. All other features are joined onto these grids.

#### Pre-Computed Per-Hexagon Fields (Radius-Independent)

These are looked up directly by `h3_index` — they don't change with buffer radius.

| Layer | File | Column | Description |
|-------|------|--------|-------------|
| Altitude | `Altitude/Altitude_{10|11}.geojson` | `altitude` | Mean terrain elevation (m above sea level) per hexagon |
| Income | `Income/Income_{10|11}.geojson` | `income_per_person` | Per-capita annual income (EUR) per hexagon |
| City centre | `City_Center_boundary.geojson` | `city_center` | Binary flag (1 if hex centroid inside city-centre boundary) |

#### Radius-Aggregated Raw Geometry

For the following layers, a circular buffer of radius R (150, 200, or 300 m) is drawn around each hexagon's centroid, and all features within the buffer are aggregated into a single numeric value for that hexagon.

| Layer | Source File | Aggregation | Output Column |
|-------|-------------|-------------|--------------|
| Bike infrastructure | `bike_edges.gpkg` | Total clipped length (m) of cycling lanes inside buffer | `total_bike_lane_meters` |
| Population (age-weighted) | `buildings_with_population_alltowns_effective.gpkg` | Sum of `Effective Population` across all buildings inside buffer; weights reflect Dbizi rider age demographics | `Effective Population` |
| Workplaces | `work_locations_with_towns.gpkg` | Sum of `num_workers` across all workplace points inside buffer | `num_workers` |
| Education POIs | 6 files: `universidad`, `fp`, `primaria`, `secundaria`, `biblioteca`, `educ_otros` | Weighted count (university ×3, FP/library ×1.5, secondary ×1) | `POI_Education_300m` |
| Leisure/retail POIs | ~74 other POI files | Weighted count (health centres, gym, cinema ×1.5; all others ×1) | `POI_Rest_300m` |
| Land-use diversity | All 80 POI files | Number of distinct POI categories present inside buffer (Shannon-style entropy) | `num_entropy` |

#### Point-of-Interest (POI) Library

The POI directory contains 80 GeoJSON files totalling 38,670+ features covering every urban activity type in San Sebastián:

- **Transportation:** `dbizi` (69), `parking` (79), `renfe` (21), `euskotren` (42), `urban` (1,005), `interurban`, `car_rental`, `gasolinera` …
- **Education:** `universidad` (24), `fp` (43), `primaria` (183), `secundaria` (130), `biblioteca` (106) …
- **Food & Dining:** `restaurantes` (2,236), `bares` (2,391), `cafe` (562), `supermercados_locales` (210) …
- **Health:** `hospital` (6), `farmacia` (288), `dentista` (478), `centros_salud` (67), `other_healthcare` (1,850) …
- **Recreation:** `parks` (610), `playground` (739), `playas` (30) …
- **Shopping & Services:** `tiendas_ropa` (1,076), `professional_services` (7,269), `instalaciones_deportivas` (1,433) …

#### Merged Explanatory Feature Tables (Output of `build_dataset.py`)

The script is run once per (resolution, radius) combination, producing 6 output files:

| File | Rows | Resolution | Buffer Radius |
|------|------|-----------|--------------|
| `Merged_Explanatory_Datasets/scores_10_150.geojson` | ~3,318 | res-10 | 150 m |
| `Merged_Explanatory_Datasets/scores_10_200.geojson` | ~3,318 | res-10 | 200 m |
| `Merged_Explanatory_Datasets/scores_10_300.geojson` | ~3,318 | res-10 | 300 m |
| `Merged_Explanatory_Datasets/scores_11_150.geojson` | ~23,205 | res-11 | 150 m |
| `Merged_Explanatory_Datasets/scores_11_200.geojson` | ~23,205 | res-11 | 200 m |
| `Merged_Explanatory_Datasets/scores_11_300.geojson` | ~23,205 | res-11 | 300 m |

**Columns in every scores file:**

| Column | Type | Description |
|--------|------|-------------|
| `h3_index` | string | H3 hexagon identifier |
| `geometry` | polygon | Hexagon boundary |
| `total_bike_lane_meters` | float | Cycling infrastructure (m) within buffer |
| `Effective Population` | float | Age-weighted residents within buffer |
| `altitude` | float | Mean elevation (m) |
| `num_workers` | float | Employed persons within buffer |
| `income_per_person` | float | Annual per-capita income (EUR) |
| `city_center` | int (0/1) | City-centre indicator |
| `POI_Education_300m` | float | Weighted education POI count |
| `POI_Rest_300m` | float | Weighted leisure/retail POI count |
| `num_entropy` | float | Land-use diversity (distinct POI categories) |

---

### Dependent Datasets (Targets)

**Directory:** `data/Dependent_Datasets/`

This directory holds the historical bike-usage data for the 70 existing Dbizi stations and applies three successive corrections to produce clean, comparable station-level metrics.

#### Raw Trip Data

| File | Size | Rows | Key Columns |
|------|------|------|-------------|
| `Trip_Data/trips.csv` | 192 MB | ~1,294,438 | `Id de estación de inicio`, `Fecha de inicio`, `Nombre de estación de inicio`, `Fecha de fin`, `Nombre de estación de fin de viaje`, `Duración`, `ID de ciclista`, `Modelo de bicicleta` |
| `Trip_Data/Full_Stations_2024.csv` | 129 KB | 647 | Episodes when station reached capacity (no free docks): timestamps, available docks, nominal capacity, occupancy |
| `Trip_Data/Empty_Stations_2024.csv` | 693 KB | 3,387 | Episodes when station ran empty (no bikes): same schema |
| `Station_Data/stations.gpkg` | 112 KB | 70 stations | Station ID, name, Point geometry, H3 indices (`h3_10`, `h3_11`), dock capacity |

#### Step 1 — Occupancy Reconstruction (`Occupancy_Calculation.py`)

Replays all departure/arrival events for each station-day to reconstruct a minute-by-minute occupancy timeseries.

**Input:** `trips.csv` + station metadata  
**Output:** `Trip_Data/Occupancy.csv` (25,254 rows = 70 stations × ~361 days)

| Column | Description |
|--------|-------------|
| `Station_Name` | Station identifier |
| `Date` | DD/MM/YYYY |
| `Weekday` | Day of week |
| `Initial occupation` | Bikes at midnight |
| `Final occupation` | Bikes at end of day |
| `Station capacity` | Total dock slots |
| `Number of departures` | Recorded departures that day |
| `Number of arrivals` | Recorded arrivals that day |
| `Timeseries` | List of `(timestamp, occupation_after_event, change)` tuples |

#### Step 2 — Decensorization (`Trip_Data/Decensorization/Decensorize.py`)

When a station is **full**, arriving cyclists cannot dock — those arrivals are never recorded. When **empty**, departing cyclists cannot take bikes — those departures are not recorded. This censoring systematically underestimates demand at popular stations.

**Method:** For each full/empty episode, a Poisson rate model calibrated on historical trip rates (per station, weekday, hour) estimates and injects synthetic events.

**Input:** `Occupancy.csv` + `Full_Stations_2024.csv` + `Empty_Stations_2024.csv`  
**Output:**
- `Occupancy_decensored.csv` (25,254 rows; same schema as `Occupancy.csv` with synthetic events added)
- `synthetic_events.csv` (~36,000 rows audit log: `Station Id`, `Station Name`, `Timestamp`, `Change` (±1), `Synthetic event type`, `Censoring source` (FULL/EMPTY), `Date`)

#### Step 3 — Trip Count Aggregation & Influence Area (`Calculate_Num_Trips.py`)

Aggregates annual trips per station and computes a geographically fair usage density.

**Broken-day imputation:** Station-days where both departures and arrivals = 0 (station offline/maintenance) are imputed using a seasonal block × weekday-type weighted mean of valid days at the same station.

**Influence area:** A 300 m circular buffer is drawn around each station. Where buffers overlap, the contested area is split proportionally between stations (Voronoi-like partition) so that each station's attributed area is fair and non-overlapping.

```
Influence_Area_i = area of 300m buffer of station i
                   minus proportional overlap with other stations
```

**Output:** `station_trip_counts.csv` and `station_trip_counts.geojson` (70 rows)

| Column | Description |
|--------|-------------|
| `ID` | Station integer ID |
| `Nombre` | Station name |
| `h3_10` | H3 resolution-10 hexagon index |
| `h3_11` | H3 resolution-11 hexagon index |
| `departures` | Total annual departures (decensorized) |
| `arrivals` | Total annual arrivals (decensorized) |
| `total` | `departures + arrivals` |
| `Influence_Area` | Effective catchment area (m²) after overlap correction |
| `Corrected_Usage` | `total / Influence_Area` (trips per m²) — the final demand density target |

**Example row:**
```
ID=1, Nombre="01 - UDALETXEA / AYUNTAMIENTO", h3_10="8a184bb34137fff",
departures=34710, arrivals=35336, total=70046,
Influence_Area=201665.77 m², Corrected_Usage=0.347337 trips/m²
```

---

## Stage 1 — Demand Prediction

**Directory:** `Demand_Prediction/`  
**Main script:** `Demand_Regression_hybrid_knn.py`  
**Accuracy assessment:** `Assess_Accuracy.py`

**Goal:** Predict `Corrected_Usage` (bike trip density) at every hexagon in the city, not just the 70 stations where we have observations.

### Inputs

| Source | Content |
|--------|---------|
| `data/Dependent_Datasets/station_trip_counts.csv` | 70 stations × `Corrected_Usage` (trips/m²) — the training targets |
| `data/Initial_Explanatory_Datasets/Merged_Explanatory_Datasets/scores_{RES}_{RADIUS}.geojson` | 9-feature table for all city hexagons — the training features |

The two tables are joined on H3 index to form the 70-row training set.

### Processing Pipeline

```
station_trip_counts.csv (70 stations × Corrected_Usage)
    ↓ join on h3_index
scores_{RES}_{RADIUS}.geojson (9 features × all city hexagons)
    ↓
[70-row training set]
    ↓
Step 1: log1p transform target → remove skew
    ↓
Step 2: Spatial block cross-validation
    - Hexagon centroids projected to EPSG:25830
    - KMeans(n_clusters=5) creates spatial folds
    - Leave-One-Group-Out (LOGO) CV for honest evaluation
    ↓
Step 3: LightGBM training with GridSearchCV (KFold-5, shuffle=True)
    - Pipeline: StandardScaler → LGBMRegressor
    - Grid: n_estimators ∈ {200, 400}
            max_depth ∈ {3, 5, 7}
            learning_rate ∈ {0.05, 0.1, 0.2}
            num_leaves ∈ {15, 31, 63}
    ↓
Step 4: Citywide prediction (all ~3,318 or ~23,205 hexagons)
    → pred_model (expm1 applied; clipped to [0, ∞))
    ↓
Step 5: KNN-IDW hybrid blending
    - For hexagons WITH stations → pinned to actual Corrected_Usage
    - For all other hexagons:
        alpha = exp(-d_nearest / 600 m)    [spatial decay]
        score_idw = Σ(w_i × actual_i) / Σ(w_i)
            where w_i = 1 / d_i^1   [K=7 nearest stations, IDW_POWER=1]
        density_hybrid = alpha × score_idw + (1 - alpha) × pred_model
    ↓
Step 6: Min-max normalization → demand_score ∈ [0, 1]
    ↓
Output: demand_predictions_{RES}_{RADIUS}.geojson
```

### Key Hyperparameters

| Parameter | Value | Meaning |
|-----------|-------|---------|
| `K` | 7 | Number of nearest known stations for IDW |
| `SIGMA` | 600 m | Spatial decay radius: alpha drops to ~0.37 at 600 m from any station |
| `IDW_POWER` | 1 | Inverse distance weight exponent |
| `n_clusters` | 5 | Spatial folds for LOGO-CV |

### Output Columns

| Column | Description |
|--------|-------------|
| `h3_index` | H3 hexagon identifier |
| `geometry` | Hexagon polygon |
| `pred_usage_density` | Hybrid-blended demand (trips/m²) |
| `demand_score` | Min-max normalized [0, 1] |
| `alpha` | Spatial decay weight used in blending |
| `score_source` | `"actual"` (station hex, pinned) or `"blend"` (interpolated) |

### Output Files (6 variants)

| File | Resolution | Buffer Radius |
|------|-----------|--------------|
| `demand_predictions_10_150.geojson` | res-10 | 150 m |
| `demand_predictions_10_200.geojson` | res-10 | 200 m |
| `demand_predictions_10_300.geojson` | res-10 | 300 m |
| `demand_predictions_11_200.geojson` | res-11 | 200 m |
| `demand_predictions_11_300.geojson` | res-11 | 300 m |

### Accuracy Assessment (`Assess_Accuracy.py`)

Uses **Leave-One-Station-Out (LOO)** cross-validation: for each of 70 stations, train on the other 69, predict the held-out station using the full hybrid blend formula, evaluate on raw `Corrected_Usage`.

**Best results from `accuracy_report.md`:**

| Resolution | Radius | Model R² | Hybrid R² | Hybrid MAE | Hybrid RMSE |
|-----------|--------|---------|-----------|-----------|------------|
| 11 | 300 m | ~0.55 | **0.663** | 0.0919 | 0.1201 |
| 11 | 200 m | ~0.53 | 0.659 | 0.0921 | 0.1207 |
| 10 | 300 m | ~0.50 | 0.625 | 0.0926 | 0.1266 |

**Key finding:** KNN-IDW blending consistently improves over the pure LightGBM model across all 6 dataset combinations.

### Visualization

`Visualize_Demand_Fields/generate.py` builds a standalone `explorer.html` with interactive hexagon map (zoom, click-to-inspect), dropdown selectors for resolution/radius/variable, and colour-mapped layers for `pred_usage_density`, `demand_score`, `alpha`, and `score_source`.

---

## Stage 2 — Operating Cost Prediction

**Directory:** `Operating_Cost_Prediction/`

**Goal:** Predict how operationally expensive it would be to run a station at each city hexagon. Three independent cost pillars are estimated citywide and then combined into a single `operational_cost` score.

The three pillars are:

| Pillar | Measures | Key Script |
|--------|----------|-----------|
| 1. Rebalancing Need (LIS) | How many bike-hours per year exceed the ±10 bike threshold | `Rebalancing_Need/Rebalancing_Need.py` |
| 2. Occupancy Stability (STD) | How unpredictably does occupancy vary day-to-day | `Occupancy_std/Occupancy_std.py` |
| 3. Road Accessibility | Drive time from hexagon centroid to nearest secondary road corridor | `Dist_Major_Roads/corridor_distance.py` |

---

### Pillar 1: Rebalancing Need (LIS)

**LIS = Lost Imbalance Surplus** — the total bike-hours per year that a station spends beyond the operational comfort zone of ±10 bikes.

#### Calculation (`Rebalancing_Need/Rebalancing_Need.py`)

**Input:** `data/Dependent_Datasets/Trip_Data/Decensorization/Occupancy_decensored.csv`

For each station-day:
1. Parse the `Timeseries` events to reconstruct the continuous occupancy curve
2. Integrate the curve:
   - `LIS_high_bike_hours = ∫ max(0, occupancy − 10) dt` — bike-hours beyond upper threshold (too full)
   - `LIS_low_bike_hours = ∫ max(0, −10 − occupancy) dt` — bike-hours below lower threshold (too empty)
3. Sum across all days of the year per station

**Output: `Rebalancing_Need/current_LIS.geojson`** (70 station points)

| Column | Description |
|--------|-------------|
| `Nombre` | Station name |
| `h3_10`, `h3_11` | H3 hexagon indices |
| `LIS_high_bike_hours` | Annual over-capacity burden (bike-hours) |
| `LIS_low_bike_hours` | Annual under-capacity burden (bike-hours) |
| `Total_Redistribution_Burden_hrs` | Sum of both |
| `LIS_score` | Min-max normalized [0, 1] |
| `Total_Rank`, `Low_bike_Rank`, `High_bike_Rank` | Station rankings |
| `geometry` | Station point |

#### Citywide Prediction (`Rebalancing_Need/Predict_LIS.py`)

A model selection pipeline chooses the best regressor for predicting LIS at any city hexagon given the 9 explanatory features:

```
current_LIS.geojson (70 station actuals)
    ↓ join on h3_index
scores_{RES}_{RADIUS}.geojson (9 features)
    ↓
Skewness check: if |skew(LIS)| > 1 → apply log1p transform
    ↓
Nested cross-validation (outer: RepeatedKFold 5 splits × 5 repeats)
10 candidate models:
    DummyMean, LinearRegression, Ridge, Lasso, ElasticNet,
    KNN, SVR_RBF, RandomForest, ExtraTrees, GradientBoosting
Winner confirmed with Wilcoxon signed-rank test vs. runner-up
LOO validation reported
    ↓
Winning model predicts all city hexagons → pred_model
    ↓
KNN-IDW blend:
    alpha = exp(-d_nearest / 600 m)
    score_idw = Σ(w_i × actual_i) / Σ(w_i)  where w_i = 1 / d_i^2  [K=5]
    LIS_hybrid = alpha × score_idw + (1 - alpha) × pred_model
    ↓
Min-max normalize → LIS_score ∈ [0, 1]
    ↓
Output: predicted_LIS_res{10|11}_{150|200|300}m.geojson (6 files)
```

**KNN-IDW parameters for LIS/STD:** K=5 stations, σ=600 m, IDW_POWER=2 (note: sharper decay than demand blending which uses power=1)

**Predicted LIS output columns:** `h3_index`, `geometry`, `LIS_score`, `LIS_high_bike_hours`, `LIS_low_bike_hours`

---

### Pillar 2: Occupancy Stability (STD)

**STD = day-to-day standard deviation of the occupancy curve.** A station with high STD is harder to service because its rebalancing needs are erratic and unpredictable.

#### Calculation (`Occupancy_std/Occupancy_std.py`)

**Input:** `data/Dependent_Datasets/Trip_Data/Decensorization/Occupancy_decensored.csv`

For each station:
1. **Exclude broken days:** station-days where both departures and arrivals = 0 (station offline)
2. **Build daily occupancy profiles:** sample the continuous curve at a 15-minute grid (96 points from midnight to midnight) for every valid day
3. **Seasonal and weekday weighting:**
   - Season blocks: Jan–Mar, Apr–Jun, Jul–Sep, Oct–Dec
   - Day-type weights: weekday = 5, weekend = 2 (reflecting operational week)
   - `Mean_Occupancy_STD = Σ(block_weight × day_type_weight × mean(std of profiles in block)) / Σ(weights)`
4. Compute additional metrics:
   - `Occupancy_Curve_Stability = 1 / (1 + STD)`
   - `Bad_State_Time_Fraction` = fraction of operating time when occupancy is beyond ±10 bikes
   - `Early_Warning_Predictability` = concentration of bad-state probability (entropy-based)
   - `High_Warning_Predictability`, `Low_Warning_Predictability` (same, split by over/under-capacity)

**Output: `Occupancy_std/current_STD.geojson`** (70 station points)

| Column | Description |
|--------|-------------|
| `Nombre` | Station name |
| `h3_10`, `h3_11` | H3 hexagon indices |
| `Mean_Occupancy_STD` | Weighted mean STD of occupancy profiles across year |
| `Occupancy_Curve_Stability` | `1 / (1 + STD)` — 1 = perfectly stable, 0 = chaotic |
| `Bad_State_Time_Fraction` | Fraction of time beyond ±10 bikes |
| `Early_Warning_Predictability` | Entropy-based predictability of bad states |
| `std_score` | Min-max normalized [0, 1] |
| `geometry` | Station point |

#### Citywide Prediction (`Occupancy_std/Predict_STD.py`)

**Identical pipeline to Predict_LIS.py:**
- 10-model nested CV + Wilcoxon confirmation
- log1p transform if skewed
- LOO validation
- KNN-IDW blend (K=5, σ=600 m, IDW_POWER=2)
- Min-max normalization

**Outputs:** 6 GeoJSON files `predicted_STD_res{10|11}_{150|200|300}m.geojson`  
**Columns:** `h3_index`, `geometry`, `std_score`, `Mean_Occupancy_STD`, `Occupancy_Curve_Stability`

---

### Pillar 3: Distance to Major Road Corridors

**Road accessibility** — the faster a rebalancing truck can reach a hexagon from the road network, the cheaper it is to operate a station there. Distance is measured as drive time along the OSM network, not straight-line distance.

#### Calculation (`Dist_Major_Roads/corridor_distance.py`)

**Inputs:**
- OSM drive network for San Sebastián, downloaded via OSMnx and cached as `drive_network_ss.graphml`
- `secondary_roads.gpkg` — secondary road corridors from which rebalancing vehicles operate
- `data/Initial_Explanatory_Datasets/Base_Hexagons/Base_Hexagons_{10|11}.geojson` — hexagon centroids

**Method:**

```
Load OSM drive graph → project to EPSG:25830
Add edge travel speeds and times (OSMnx utilities)
    ↓
Buffer secondary roads by 35 m
Find all graph nodes within buffer → "corridor nodes" (set of multi-source origins)
    ↓
REVERSE all edge directions in the graph
    (so we can compute shortest drive TO a corridor, not FROM it)
    ↓
Multi-source Dijkstra from all corridor nodes simultaneously
    → each graph node gets: drive_time_sec = min time to reach any corridor node
    ↓
Snap each hexagon centroid to nearest graph node
    → read drive_time_sec
    ↓
Normalize:
    Normalized_Time = min(drive_time_sec / 480, 1.0)
    cap: 480 s = 8 minutes (beyond 8 min → score 1.0)
    ↓
Output: principal_corridor_distance_{10|11}.geojson (2 files)
```

**Output columns:** `h3_index`, `geometry`, `drive_time_sec`, `drive_time_min`, `Normalized_Time`

---

### Final Cost Synthesis (`Operation_Cost_Merge.py`)

For each of the 6 dataset combinations, the three normalized pillars are merged and combined into a single `operational_cost` score.

#### Formula

```
burden_raw = LIS_score × (1 + α × STD_score + β × dist_score)

operational_cost = (burden_raw - min) / (max - min)    → [0, 1]
```

**Default parameters:** α = 0.2 (STD weight), β = 0.2 (road distance weight)

The formula is multiplicative rather than additive because LIS is the dominant driver — STD and road distance modulate how severe the LIS problem is in practice.

#### Output Files (6 variants)

| File | Resolution | Buffer Radius |
|------|-----------|--------------|
| `operating_cost_res10_150m.geojson` | res-10 | 150 m |
| `operating_cost_res10_200m.geojson` | res-10 | 200 m |
| `operating_cost_res10_300m.geojson` | res-10 | 300 m |
| `operating_cost_res11_150m.geojson` | res-11 | 150 m |
| `operating_cost_res11_200m.geojson` | res-11 | 200 m |
| `operating_cost_res11_300m.geojson` | res-11 | 300 m |

**Columns in each output file:**

| Column | Description |
|--------|-------------|
| `h3_index` | H3 hexagon identifier |
| `geometry` | Hexagon polygon |
| `LIS_score` | Rebalancing need [0, 1] |
| `std_score` | Occupancy unpredictability [0, 1] |
| `dist_score` | Road distance penalty (`Normalized_Time`) [0, 1] |
| `burden_raw` | Pre-normalized composite burden |
| `operational_cost` | Final min-max normalized operating cost [0, 1] |

#### Interactive Dashboard (`app.py` — Streamlit)

The Streamlit app (`uv run streamlit run Operating_Cost_Prediction/app.py`) lets users explore the cost surface interactively:

- **Sidebar:** Select one of the 6 dataset variants; adjust α and β sliders
- **Map:** H3 hex layer coloured by `operational_cost` (pale yellow → orange → dark red); station overlay with rank numbers
- **Metric cards:** Highest-cost station, mean city cost, percentage of hexagons > 0.5 cost
- **Ranked table:** Top/bottom 5 stations (expandable to all 70)
- **Live recalculation:** Changing α or β instantly recomputes and re-renders the map

---

## Stage 3 — Score Field Assembly

**Notebook:** `Optimizer/Prediction_Fields/score_field.ipynb`  
**Output:** `Optimizer/Prediction_Fields/constrained_field.geojson`

This notebook merges the demand predictions and the feasibility mask into a single score field that the optimizer consumes.

### Inputs

| Input | Source | Column Used |
|-------|--------|-------------|
| Demand field | `Demand_Prediction/demand_predictions_{RES}_{RADIUS}.geojson` | `demand_score` |
| Classification probabilities (optional) | `Optimizer/Prediction_Fields/hexagon_predictions.geojson` | `proba_class_1/2/3` |
| Feasibility mask | `Optimizer/Station_location_boundary/Possible_station_locations.geojson` | Polygon: 1,053 feasible hexagons |

### Processing

1. **Demand source selection:** controlled by `DEMAND_SOURCE = 'regression' | 'classification'`
   - `regression` → use `demand_score` from LightGBM hybrid model directly
   - `classification` → derive demand from Random Forest class probabilities (`Prediction/Classification/Random_Forest.ipynb`)
2. **Feasibility join:** restrict to hexagons within `Possible_station_locations.geojson` (physically placeable sites, 1,053 hexagons)
3. **Rebalancing burden join:** merge `Final_Rebalancing_Burden.gpkg` (column: `rebalancing_burden`) from `Optimizer/Rebalancing_scores/`
4. **Output:** `constrained_field.geojson` — one row per feasible hexagon

**Key output column:** `demand_norm` ∈ [0, 1] — the demand score after feasibility filtering and normalization

---

## Stage 4 — Station Placement Optimizer

**Notebook:** `Optimizer/Optimizations/ILP_Optimizer.ipynb`

### Inputs

| Input | Column |
|-------|--------|
| `constrained_field.geojson` | `demand_norm`, geometry |
| `Optimizer/Rebalancing_scores/Final_Rebalancing_Burden.gpkg` | `rebalancing_burden` ∈ [0, 1] |

### Objective Function (ILP via PuLP/CBC)

```
Maximize: w × demand_norm_i − (1 − w) × rebalancing_burden_i
    for i in selected hexagons

Subject to:
    Σ x_i = N    (exactly N=70 stations placed)
    
    Pairwise separation constraint:
        if x_i = 1 and x_j = 1:
            dist(i, j) ≥ R_i = 500 m − 250 m × demand_norm_i
        
        (High-demand areas allow tighter clustering;
         lower-demand areas require wider separation)
```

**Configurable parameters:**

| Parameter | Default | Meaning |
|-----------|---------|---------|
| `W_DEMAND` (w) | 0.6 | Weight on demand vs. rebalancing cost (0 = pure cost minimization, 1 = pure demand maximization) |
| `N_STATIONS` | 70 | Number of stations to place |
| `DEMAND_SOURCE` | `'regression'` | Whether to use regression or classification demand scores |
| `ALPHA` | 0.5 | Rebalancing burden modifier: `burden = LIS × (1 + ALPHA × STD)` in the upstream notebook |

### Alternative Heuristic Methods

The same objective is also solved with heuristic methods for comparison and speed:

| Method | Script/Notebook | Notes |
|--------|----------------|-------|
| Greedy | `Other_Approach/4_optimizer.py` | Iteratively picks highest-scoring unhidden hexagon; fast, suboptimal |
| Simulated Annealing (SA) | `Other_Approach/4_optimizer.py` | Explores neighbourhood swaps; `W=0.6`, `W=0.8` runs |
| Genetic Algorithm (GA) | `Optimizer/Optimizations/` | Population-based search |
| Randomized Greedy | `Other_Approach/4_optimizer.py` | Greedy with random perturbation |
| Quantum (QUBO) | `Optimizer/Quantum_optimizer/QUBO.ipynb` | Experimental D-Wave quantum annealing formulation |

### Output

Optimized set of 70 station hexagons with recommended placement coordinates, stored as GeoJSON with the station selection and associated scores.

---

## Dataset Variants & Parameter Matrix

Every prediction stage produces 6 output variants corresponding to the 6 feature table combinations. Downstream stages pick one variant to run with.

| Variant | H3 Resolution | Buffer Radius | City Hexagon Count |
|---------|--------------|--------------|-------------------|
| `10_150` | res-10 | 150 m | ~3,318 |
| `10_200` | res-10 | 200 m | ~3,318 |
| `10_300` | res-10 | 300 m | ~3,318 |
| `11_150` | res-11 | 150 m | ~23,205 |
| `11_200` | res-11 | 200 m | ~23,205 |
| `11_300` | res-11 | 300 m | ~23,205 |

**Best accuracy: res-11, 300 m** (Hybrid R² = 0.663 on demand prediction LOO-CV)

---

## Key Files Reference

### Inputs (Raw)

| File | Stage | Role |
|------|-------|------|
| `data/Dependent_Datasets/Trip_Data/trips.csv` | Stage 0 | All 2024 bike trips |
| `data/Dependent_Datasets/Trip_Data/Full_Stations_2024.csv` | Stage 0 | Capacity-reached episodes |
| `data/Dependent_Datasets/Trip_Data/Empty_Stations_2024.csv` | Stage 0 | Empty-station episodes |
| `data/Dependent_Datasets/Station_Data/stations.gpkg` | Stage 0 | Physical station locations |
| `data/Initial_Explanatory_Datasets/Base_Hexagons/Base_Hexagons_{10|11}.geojson` | Stage 0 | H3 grid tessellations |
| `data/Initial_Explanatory_Datasets/{bike_edges,buildings,...}.gpkg` | Stage 0 | Urban geometry layers |
| `data/Initial_Explanatory_Datasets/POI/*.geojson` (80 files) | Stage 0 | Point-of-interest locations |
| `Dist_Major_Roads/secondary_roads.gpkg` | Stage 2 | Rebalancing road corridors |

### Intermediate Products

| File | Stage | Content |
|------|-------|---------|
| `data/Dependent_Datasets/Trip_Data/Occupancy.csv` | Stage 0→1 | Reconstructed minute-by-minute occupancy (70 stations × 361 days) |
| `data/Dependent_Datasets/Trip_Data/Decensorization/Occupancy_decensored.csv` | Stage 0→1 | Occupancy with synthetic censored trips injected |
| `data/Dependent_Datasets/station_trip_counts.csv` | Stage 0→1 | Annual trip density per station (`Corrected_Usage`) |
| `data/Initial_Explanatory_Datasets/Merged_Explanatory_Datasets/scores_{RES}_{RADIUS}.geojson` | Stage 0→1 | 9-feature tables for all city hexagons (6 variants) |
| `Operating_Cost_Prediction/Rebalancing_Need/current_LIS.geojson` | Stage 2 | Annual LIS per observed station |
| `Operating_Cost_Prediction/Occupancy_std/current_STD.geojson` | Stage 2 | Annual STD per observed station |

### Final Stage Outputs

| File | Stage | Content |
|------|-------|---------|
| `Demand_Prediction/demand_predictions_{RES}_{RADIUS}.geojson` | Stage 1 | Citywide demand score (6 variants) |
| `Operating_Cost_Prediction/operating_cost_res{R}_{B}m.geojson` | Stage 2 | Citywide operating cost score (6 variants) |
| `Optimizer/Prediction_Fields/constrained_field.geojson` | Stage 3 | Feasibility-filtered demand field (1,053 hexagons) |
| `Optimizer/Rebalancing_scores/Final_Rebalancing_Burden.gpkg` | Stage 3 | Combined rebalancing burden per feasible hexagon |
| Optimizer output GeoJSON | Stage 4 | Optimized placement of 70 stations |

---

## Complete End-to-End Data Flow

```
RAW DATA
┌─────────────────────────────────────────────┐
│  trips.csv (1.3M rows)                      │
│  Full/Empty_Stations_2024.csv               │
│  stations.gpkg (70 stations)                │
│  POI GeoJSON files (80 categories, 38K+)   │
│  bike_edges.gpkg, buildings.gpkg, ...       │
│  Altitude, Income, City boundary GeoJSONs   │
└─────────────┬───────────────────────────────┘
              │
              ▼
┌────────────────────────────────────────────────────────────────┐
│  STAGE 0: DATA PREPARATION                                      │
│                                                                  │
│  Occupancy_Calculation.py     build_dataset.py                  │
│       ↓                            ↓                            │
│  Occupancy.csv          scores_{RES}_{RADIUS}.geojson (6 files)  │
│       ↓                                                         │
│  Decensorize.py (Poisson model injects ~36K synthetic events)   │
│       ↓                                                         │
│  Occupancy_decensored.csv                                       │
│       ↓                                                         │
│  Calculate_Num_Trips.py (overlap-corrected influence areas)     │
│       ↓                                                         │
│  station_trip_counts.csv (70 stations × Corrected_Usage)        │
└─────────────────────┬──────────────────────────────────────────┘
                      │
         ┌────────────┴──────────────────────────┐
         │                                       │
         ▼                                       ▼
┌─────────────────────────┐    ┌────────────────────────────────────────────┐
│  STAGE 1: DEMAND         │    │  STAGE 2: OPERATING COST PREDICTION        │
│  PREDICTION              │    │                                            │
│                          │    │  PILLAR 1: LIS                              │
│  Demand_Regression_      │    │    Rebalancing_Need.py → current_LIS.geojson│
│  hybrid_knn.py           │    │    Predict_LIS.py (10-model nested CV)      │
│                          │    │    → predicted_LIS_res{R}_{B}m.geojson      │
│  LightGBM + KNN-IDW      │    │                                            │
│  (K=7, σ=600m, p=1)     │    │  PILLAR 2: STD                              │
│                          │    │    Occupancy_std.py → current_STD.geojson  │
│  → demand_predictions_   │    │    Predict_STD.py (same pipeline)          │
│    {RES}_{RADIUS}.geojson│    │    → predicted_STD_res{R}_{B}m.geojson     │
│    (6 files)             │    │                                            │
│                          │    │  PILLAR 3: ROAD DISTANCE                    │
│  demand_score ∈ [0, 1]   │    │    corridor_distance.py (OSMnx Dijkstra)   │
└──────────┬───────────────┘    │    → principal_corridor_distance_{R}.geojson│
           │                    │                                            │
           │                    │  SYNTHESIS: Operation_Cost_Merge.py        │
           │                    │    cost = LIS × (1 + α·STD + β·dist)      │
           │                    │    → operating_cost_res{R}_{B}m.geojson    │
           │                    │    (6 files)                               │
           │                    │                                            │
           │                    │    operational_cost ∈ [0, 1]              │
           │                    └──────────────────────┬─────────────────────┘
           │                                           │
           └──────────────────────┬────────────────────┘
                                  │
                                  ▼
              ┌─────────────────────────────────────────────┐
              │  STAGE 3: SCORE FIELD ASSEMBLY               │
              │                                              │
              │  score_field.ipynb                           │
              │                                              │
              │  demand_score + feasibility mask (1,053 hex) │
              │  + rebalancing_burden                        │
              │                                              │
              │  → constrained_field.geojson                 │
              │    (demand_norm ∈ [0, 1], 1,053 rows)       │
              └─────────────────────┬───────────────────────┘
                                    │
                                    ▼
              ┌─────────────────────────────────────────────┐
              │  STAGE 4: OPTIMIZER                          │
              │                                              │
              │  ILP_Optimizer.ipynb (PuLP/CBC)              │
              │                                              │
              │  Maximize: w × demand_norm                   │
              │          − (1−w) × rebalancing_burden        │
              │                                              │
              │  Subject to:                                 │
              │    Σ x_i = 70                               │
              │    pairwise separation ≥ R_i (adaptive)     │
              │                                              │
              │  w = 0.6 (default)                          │
              │                                              │
              │  → Optimized station placement GeoJSON       │
              └─────────────────────────────────────────────┘
```
