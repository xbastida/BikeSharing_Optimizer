# Initial Datasets

This folder contains the raw and pre-processed inputs consumed by `data/build_dataset.py`.

## How to run

```bash
uv run python data/build_dataset.py
```

Two parameters at the top of the script control everything:

| Parameter | Default | Meaning |
|-----------|---------|---------|
| `RESOLUTION` | `10` | H3 resolution (`10` or `11`) |
| `RADIUS_M` | `300.0` | Buffer radius in metres for spatial aggregation |

## Folder structure

```
Initial_Datasets/
├── Base_Hexagons/
│   ├── Base_Hexagons_10.geojson   # H3 res-10 city grid (~3 318 hexagons)
│   └── Base_Hexagons_11.geojson   # H3 res-11 city grid (~23 205 hexagons)
├── Altitude/
│   ├── Altitude_10.geojson        # Per-hex mean altitude (res 10)
│   └── Altitude_11.geojson        # Per-hex mean altitude (res 11)
├── Income/
│   ├── Income_10.geojson          # Per-hex income per person (res 10)
│   └── Income_11.geojson          # Per-hex income per person (res 11)
├── POI/
│   └── <layer>.geojson            # One file per POI type (restaurants, schools, …)
├── bike_edges.gpkg                # Bike lane network (line geometries)
├── buildings_with_population_alltowns_effective.gpkg  # Building polygons with Effective Population
├── work_locations_with_towns.gpkg # Workplace points with num_workers
├── City_Center_boundary.geojson   # City centre polygon (used for city_center flag)
└── possible_station_boundary.geojson
```

## Two types of inputs

### Pre-computed per-hexagon (simple lookup, no radius)

These files already have one value per hexagon indexed by `h3_index`. The script reads them and merges directly — `RADIUS_M` has no effect on them.

| File | Column used | Output column |
|------|-------------|---------------|
| `Base_Hexagons/Base_Hexagons_{res}.geojson` | `h3_index`, `geometry` | grid foundation |
| `Altitude/Altitude_{res}.geojson` | `altitude` | `altitude` |
| `Income/Income_{res}.geojson` | `income_per_person` | `income_per_person` |
| `City_Center_boundary.geojson` | polygon geometry | `city_center` (0/1) |

> **`city_center`**: 1 if the hexagon centroid lies inside `City_Center_boundary.geojson`, 0 otherwise.

### Raw geometry (spatially aggregated within RADIUS_M)

These files contain raw point or polygon geometries. For each hexagon the script creates a circular buffer of radius `RADIUS_M` around the hex centroid (in EPSG:25830, metres) and aggregates the features that fall inside it.

| File | Method | Output column |
|------|--------|---------------|
| `bike_edges.gpkg` | Clip lane segments to buffer, sum clipped lengths | `total_bike_lane_meters` |
| `buildings_with_population_alltowns_effective.gpkg` | Building polygon → centroid, sum `Effective Population` inside buffer | `Effective Population` |
| `work_locations_with_towns.gpkg` | Point locations, sum `num_workers` inside buffer | `num_workers` |
| `POI/<layer>.geojson` | Points within buffer, weighted sum by category | `POI_Education_300m`, `POI_Rest_300m`, `num_entropy` |

#### POI columns explained

- **`POI_Education_300m`** — weighted count of education POIs (university ×3, FP/library ×1.5, secondary ×1).
- **`POI_Rest_300m`** — weighted count of leisure/retail POIs (health centres/gym/cinema ×1.5, others ×1).
- **`num_entropy`** — number of distinct POI categories present (out of 11 total), measuring land-use diversity.

> The `_300m` suffix is kept in column names regardless of `RADIUS_M` so that downstream model scripts do not need to be updated when the radius changes.

#### `Effective Population` explained

This is not a raw headcount. Each building's population is weighted by how likely each age group is to use a bike-sharing service, derived via Bayes' law from the observed Dbizi rider age distribution. Younger adults (20–34) contribute proportionally more than children or the elderly. The per-building values are pre-computed in `buildings_with_population_alltowns_effective.gpkg`; the script aggregates them within the radius buffer.

## Outputs

All outputs are written to `data/` (project root's data folder, one level up):

| File | Rows | Description |
|------|------|-------------|
| `data/scores_{res}.csv` | ~3 318 (res 10) | City-wide feature table — one row per hexagon, used for model inference |
| `data/Dataset.csv` | ~70 | Station training set — same features filtered to station hexagons, plus Y labels |
| `data/Dataset_fixed.csv` | ~70 | Same as `Dataset.csv` plus `Effective Population no overlap` placeholder column |
