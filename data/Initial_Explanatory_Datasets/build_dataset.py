"""
build_dataset.py – city-wide explanatory variable builder with tunable buffer radius
and H3 resolution.

Two kinds of inputs:
  • Pre-computed per-hexagon files (Altitude, Income, Base_Hexagons):
    just read the matching resolution file and merge by h3_index.
  • Raw geometry files (population buildings, workplaces, bike lanes, POIs):
    aggregate within a RADIUS_M buffer around each hex centroid.

Change RADIUS_M and/or RESOLUTION at the top and re-run.

NOTE: Column names POI_Education_300m / POI_Rest_300m keep the _300m suffix so that
downstream model files work without changes regardless of the actual radius used.

Raw inputs (all under data/Initial_Datasets/)
---------------------------------------------
  Base_Hexagons/Base_Hexagons_{res}.geojson         – city H3 grid
  bike_edges.gpkg                                   – bike lane network
  buildings_with_population_alltowns_effective.gpkg – building polygons w/ Effective Population
  work_locations_with_towns.gpkg                    – workplace points w/ num_workers
  POI/<layer>.geojson                               – point-of-interest files
  Altitude/Altitude_{res}.geojson                   – per-hex altitude (pre-computed)
  Income/Income_{res}.geojson                       – per-hex income (pre-computed)
  City_Center_boundary.geojson                      – city centre polygon

Output
------
  data/Initial_Datasets/scores_{res}_{radius}.csv   – city-wide feature table
"""

from __future__ import annotations

import warnings
warnings.filterwarnings("ignore")

from pathlib import Path

import pandas as pd
import geopandas as gpd
import shapely.ops

# ===========================================================================
# TUNABLE PARAMETERS
# ===========================================================================
RESOLUTION: int   = 11      # ← 10 or 11
RADIUS_M:   float = 150.0   # ← buffer radius in metres (e.g. 150, 200, 300)

# ===========================================================================
# PATHS
# ===========================================================================
BASE     = Path(__file__).resolve().parent.parent.parent   # data/ → project root
DATA_DIR = BASE / "data/Initial_Datasets"

HEX_GRID_PATH    = DATA_DIR / f"Base_Hexagons/Base_Hexagons_{RESOLUTION}.geojson"
BIKE_LANES_PATH  = DATA_DIR / "bike_edges.gpkg"
POP_PATH         = DATA_DIR / "buildings_with_population_alltowns_effective.gpkg"
WORKPLACES_PATH  = DATA_DIR / "work_locations_with_towns.gpkg"
POI_DIR          = DATA_DIR / "POI"
ALTITUDE_PATH    = DATA_DIR / f"Altitude/Altitude_{RESOLUTION}.geojson"
INCOME_PATH      = DATA_DIR / f"Income/Income_{RESOLUTION}.geojson"
CITY_CENTER_PATH = DATA_DIR / "City_Center_boundary.geojson"

OUT_SCORES_CSV     = DATA_DIR / f"scores_{RESOLUTION}_{int(RADIUS_M)}.csv"
OUT_SCORES_GEOJSON = DATA_DIR / f"scores_{RESOLUTION}_{int(RADIUS_M)}.geojson"

# ===========================================================================
# POI CONFIGURATION
# ===========================================================================

POI_SCORE_CATEGORIES: dict[str, list[str]] = {
    "Education": ["universidad", "secundaria", "fp", "biblioteca"],
    "Rest": [
        "gym", "cine", "bares", "cafe", "restaurantes", "post_office",
        "supermercados_locales", "tiendas_ropa", "calzado", "home_goods",
        "cosmeticos", "bazar", "joyeria", "libreria", "centros_salud",
        "farmacia", "dentista",
    ],
}

POI_WEIGHTS: dict[str, float] = {
    "universidad": 3.0,
    "fp": 1.5,
    "biblioteca": 1.5,
    "gym": 1.5,
    "cine": 1.5,
    "supermercados_locales": 1.5,
    "centros_salud": 1.5,
    # all other layers default to 1.0
}

POI_ALL_CATEGORIES: dict[str, list[str]] = {
    "Food & Dining": [
        "restaurantes", "cafe", "bares", "supermercados_locales",
        "hipermercados", "specialty_food",
    ],
    "Transportation": [
        "bike_parking", "parking", "car_rental", "car_repair", "gasolinera",
        "urban", "interurban", "renfe", "renfe_cercanias", "euskotren", "dbizi",
    ],
    "Health & Medical": [
        "hospital", "centros_salud", "farmacia", "dentista", "veterinario",
        "medical_orthopedic", "optica", "nursing", "other_healthcare",
    ],
    "Education": [
        "universidad", "secundaria", "primaria", "fp", "educ_otros",
        "educ_polideportiva_recreativa", "biblioteca",
    ],
    "Recreation & Entertainment": [
        "parks", "parques_naturales", "playas", "playground", "parques_atracc",
        "cine", "museo", "galerias_arte", "artes_escenicas",
    ],
    "Sports & Fitness": [
        "gym", "instalaciones_deportivas", "campos_golf", "spectator_sports",
    ],
    "Shopping & Services": [
        "tiendas_ropa", "home_goods", "joyeria", "calzado", "cosmeticos",
        "floristeria", "libreria", "pet_store", "gift_souvenir",
        "used_merchandise",
    ],
    "Professional Services": [
        "finance", "insurance", "real_estate", "professional_services",
        "post_office", "cerrajero", "mudanzas", "lavanderia_tintoreria",
    ],
    "Accommodation": ["hotel", "marina"],
    "Religious & Cultural": ["religious_catholic", "religious_other", "funebre"],
    "Other": [
        "administrative", "convenience", "wholesale", "vehicle_dealer",
        "gestion_residuos", "azar", "agencia_viajes", "estetica",
        "hobby", "bazar", "infantil",
    ],
}

# ===========================================================================
# SHARED HELPERS
# ===========================================================================

def _fix_coords(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Swap (lat, lon) → (lon, lat) when stored with axes flipped (minX > 30)."""
    bounds = gdf.total_bounds
    if bounds[0] > 30:
        gdf = gdf.copy()
        gdf["geometry"] = gdf.geometry.apply(
            lambda g: shapely.ops.transform(lambda x, y, z=None: (y, x), g)
        )
        gdf = gdf.set_crs("EPSG:4326", allow_override=True)
    return gdf


def _centroid_buffers(
    hex_metric: gpd.GeoDataFrame,
    radius_m: float,
    h3_col: str = "h3_index",
) -> gpd.GeoDataFrame:
    """Circular buffer around each hex centroid (metric CRS)."""
    return gpd.GeoDataFrame(
        {h3_col: hex_metric[h3_col].values},
        geometry=hex_metric.geometry.centroid.buffer(radius_m),
        crs=hex_metric.crs,
    )


def _load_poi_layer(
    poi_dir: Path,
    categories: dict[str, list[str]],
    weights: dict[str, float] | None = None,
) -> gpd.GeoDataFrame:
    """Read POI GeoJSON files, tagging each point with its category and weight."""
    frames = []
    for cat, layers in categories.items():
        for layer in layers:
            path = poi_dir / f"{layer}.geojson"
            if not path.exists():
                continue
            g = gpd.read_file(path)
            if len(g) == 0:
                continue
            if g.crs is None:
                g = g.set_crs("EPSG:4326", allow_override=True)
            w = float(weights.get(layer, 1.0)) if weights else 1.0
            frames.append(
                gpd.GeoDataFrame(
                    {"category": [cat] * len(g), "weight": [w] * len(g)},
                    geometry=g.geometry.values,
                    crs=g.crs,
                )
            )
    if not frames:
        return gpd.GeoDataFrame(
            columns=["category", "weight"],
            geometry=gpd.GeoSeries([], crs="EPSG:4326"),
            crs="EPSG:4326",
        )
    out = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True))
    return out if out.crs is not None else out.set_crs("EPSG:4326")


# ===========================================================================
# FEATURE COMPUTATIONS — radius-dependent (raw geometry inputs)
# ===========================================================================

def compute_bike_lane_meters(
    hex_gdf: gpd.GeoDataFrame,
    bike_lanes_path: Path,
    radius_m: float,
) -> pd.Series:
    """Total bike-lane length (m) within radius_m of each hex centroid.

    Clips lane segments against circular buffers then sums clipped lengths.
    """
    print(f"    bike lane meters within {radius_m:.0f} m …")
    lanes = gpd.read_file(bike_lanes_path).to_crs("EPSG:25830")
    hex_m = hex_gdf.to_crs("EPSG:25830")
    buffers = _centroid_buffers(hex_m, radius_m)

    clipped = gpd.overlay(lanes[["geometry"]], buffers, how="intersection")
    clipped["seg_m"] = clipped.geometry.length
    agg = clipped.groupby("h3_index")["seg_m"].sum()

    return hex_gdf["h3_index"].map(agg).fillna(0.0).rename("total_bike_lane_meters")


def compute_population(
    hex_gdf: gpd.GeoDataFrame,
    pop_path: Path,
    radius_m: float,
) -> pd.Series:
    """Sum of Effective Population for buildings whose centroid falls within
    radius_m of each hex centroid.

    Buildings are stored as MultiPolygons; their centroids are used for the join.
    """
    print(f"    effective population within {radius_m:.0f} m …")
    buildings = gpd.read_file(pop_path)
    if buildings.crs is None:
        buildings = buildings.set_crs("EPSG:4326", allow_override=True)

    buildings = buildings.to_crs("EPSG:25830")
    bld_pts = buildings.copy()
    bld_pts["geometry"] = bld_pts.geometry.centroid
    bld_pts["Effective Population"] = (
        pd.to_numeric(bld_pts["Effective Population"], errors="coerce").fillna(0.0)
    )

    hex_m = hex_gdf.to_crs("EPSG:25830")
    buffers = _centroid_buffers(hex_m, radius_m)

    joined = gpd.sjoin(
        buffers, bld_pts[["Effective Population", "geometry"]],
        how="left", predicate="intersects",
    )
    agg = joined.groupby("h3_index")["Effective Population"].sum()

    return hex_gdf["h3_index"].map(agg).fillna(0.0).rename("Effective Population")


def compute_workers(
    hex_gdf: gpd.GeoDataFrame,
    workplaces_path: Path,
    radius_m: float,
) -> pd.Series:
    """Sum of num_workers at workplace points within radius_m of each hex centroid."""
    print(f"    workers within {radius_m:.0f} m …")
    work = gpd.read_file(workplaces_path).to_crs("EPSG:25830")
    work["num_workers"] = pd.to_numeric(
        work.get("num_workers", 1), errors="coerce"
    ).fillna(0.0)

    hex_m = hex_gdf.to_crs("EPSG:25830")
    buffers = _centroid_buffers(hex_m, radius_m)

    joined = gpd.sjoin(
        buffers, work[["num_workers", "geometry"]], how="left", predicate="intersects"
    )
    agg = joined.groupby("h3_index")["num_workers"].sum()

    return hex_gdf["h3_index"].map(agg).fillna(0.0).rename("num_workers")


def compute_poi_and_entropy(
    hex_gdf: gpd.GeoDataFrame,
    poi_dir: Path,
    radius_m: float,
) -> pd.DataFrame:
    """Three columns from a single buffer pass:
      POI_Education_300m  – weighted Education POI count
      POI_Rest_300m       – weighted Rest POI count
      num_entropy         – distinct POI categories present
    Column names keep the _300m suffix for downstream compatibility.
    """
    print(f"    POI scores + entropy within {radius_m:.0f} m …")
    target_crs = hex_gdf.estimate_utm_crs()
    hex_m = hex_gdf.to_crs(target_crs)
    buffers = _centroid_buffers(hex_m, radius_m)

    # --- scored categories (Education + Rest) ---
    score_pois = _load_poi_layer(poi_dir, POI_SCORE_CATEGORIES, POI_WEIGHTS).to_crs(target_crs)
    joined_s = gpd.sjoin(
        score_pois, buffers[["h3_index", "geometry"]], how="inner", predicate="within"
    )
    grouped = (
        joined_s.groupby(["h3_index", "category"])["weight"]
        .sum()
        .unstack(fill_value=0.0)
    )
    for col in ["Education", "Rest"]:
        if col not in grouped.columns:
            grouped[col] = 0.0
    scores_df = grouped[["Education", "Rest"]].rename(
        columns={"Education": "POI_Education_300m", "Rest": "POI_Rest_300m"}
    )

    # --- entropy: count of distinct categories across all POI layers ---
    all_pois = _load_poi_layer(poi_dir, POI_ALL_CATEGORIES).to_crs(target_crs)
    joined_e = gpd.sjoin(
        all_pois, buffers[["h3_index", "geometry"]], how="inner", predicate="within"
    )
    entropy = joined_e.groupby("h3_index")["category"].nunique().rename("num_entropy")

    out = (
        hex_gdf[["h3_index"]]
        .merge(scores_df.reset_index(), on="h3_index", how="left")
        .merge(entropy.reset_index(), on="h3_index", how="left")
    )
    out[["POI_Education_300m", "POI_Rest_300m", "num_entropy"]] = (
        out[["POI_Education_300m", "POI_Rest_300m", "num_entropy"]].fillna(0.0)
    )
    out["num_entropy"] = out["num_entropy"].astype(int)
    return out.set_index("h3_index")


# ===========================================================================
# FEATURE COMPUTATIONS — per-hex lookups (pre-computed files, no radius)
# ===========================================================================

def load_altitude(hex_gdf: gpd.GeoDataFrame, altitude_path: Path) -> pd.Series:
    """Read altitude from the resolution-specific GeoJSON and merge by h3_index."""
    alt = gpd.read_file(altitude_path)
    alt_col = next(
        (c for c in ["altitude", "Altitude", "elevation"] if c in alt.columns), None
    )
    if alt_col is None:
        raise KeyError(f"No altitude column found in {altitude_path}")
    lookup = alt.set_index("h3_index")[alt_col]
    return hex_gdf["h3_index"].map(lookup).rename("altitude")


def load_income(hex_gdf: gpd.GeoDataFrame, income_path: Path) -> pd.Series:
    """Read income from the resolution-specific GeoJSON and merge by h3_index."""
    inc = gpd.read_file(income_path)
    inc_col = next(
        (c for c in ["income_per_person", "Income per person", "income"] if c in inc.columns),
        None,
    )
    if inc_col is None:
        raise KeyError(f"No income column found in {income_path}")
    lookup = inc.set_index("h3_index")[inc_col]
    result = hex_gdf["h3_index"].map(lookup).rename("income_per_person")
    return result.fillna(result.median())


def compute_city_center(hex_gdf: gpd.GeoDataFrame, boundary_path: Path) -> pd.Series:
    """Boolean column: 1 if the hex centroid lies within the city-centre boundary."""
    print("    city centre membership …")
    boundary = gpd.read_file(boundary_path).to_crs("EPSG:4326")
    city_union = boundary.geometry.union_all()

    hex_wgs = hex_gdf.to_crs("EPSG:4326")
    centroids = hex_wgs.geometry.centroid
    inside = centroids.within(city_union).astype(int)
    inside.index = hex_gdf.index
    return inside.rename("city_center")


# ===========================================================================
# ASSEMBLY
# ===========================================================================

def build_scores(hex_gdf: gpd.GeoDataFrame, radius_m: float) -> pd.DataFrame:
    """Compute all features for every hexagon and return a flat DataFrame."""
    h3s = hex_gdf["h3_index"].values
    df = pd.DataFrame({"h3_index": h3s})

    df["total_bike_lane_meters"] = compute_bike_lane_meters(hex_gdf, BIKE_LANES_PATH, radius_m).values
    df["Effective Population"]   = compute_population(hex_gdf, POP_PATH, radius_m).values
    df["altitude"]               = load_altitude(hex_gdf, ALTITUDE_PATH).values
    df["num_workers"]            = compute_workers(hex_gdf, WORKPLACES_PATH, radius_m).values
    df["income_per_person"]      = load_income(hex_gdf, INCOME_PATH).values
    df["city_center"]            = compute_city_center(hex_gdf, CITY_CENTER_PATH).values

    poi_df = compute_poi_and_entropy(hex_gdf, POI_DIR, radius_m)
    df = df.merge(poi_df.reset_index(), on="h3_index", how="left")
    df[["POI_Education_300m", "POI_Rest_300m", "num_entropy"]] = (
        df[["POI_Education_300m", "POI_Rest_300m", "num_entropy"]].fillna(0)
    )

    return df


# ===========================================================================
# MAIN
# ===========================================================================

def main() -> None:
    print("=" * 60)
    print(f"build_dataset.py   res={RESOLUTION}   RADIUS_M={RADIUS_M:.0f} m")
    print("=" * 60)

    # 1. Hex grid
    print("\n[1/3] Loading hex grid …")
    hex_gdf = gpd.read_file(HEX_GRID_PATH)
    hex_gdf = _fix_coords(hex_gdf)
    hex_gdf = hex_gdf[["h3_index", "geometry"]].copy()
    print(f"      {len(hex_gdf):,} hexagons (res {RESOLUTION})")

    # 2. Feature table (city-wide)
    print("\n[2/3] Computing features …")
    scores_df = build_scores(hex_gdf, RADIUS_M)

    # 3. Save
    print(f"\n[3/3] Saving …")
    scores_df.to_csv(OUT_SCORES_CSV, index=False)
    print(f"      → {OUT_SCORES_CSV}  ({len(scores_df):,} rows)")

    scores_gdf = gpd.GeoDataFrame(
        scores_df.merge(hex_gdf[["h3_index", "geometry"]], on="h3_index", how="left"),
        geometry="geometry",
        crs="EPSG:4326",
    )
    scores_gdf.to_file(OUT_SCORES_GEOJSON, driver="GeoJSON")
    print(f"      → {OUT_SCORES_GEOJSON}")
    print(f"      Columns: {list(scores_df.columns)}")
    print("\nDone.")


if __name__ == "__main__":
    main()
