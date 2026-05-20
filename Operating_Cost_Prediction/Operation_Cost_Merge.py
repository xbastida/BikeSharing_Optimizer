"""
Compound operating cost surface.

For each of the 6 LIS/STD combinations (res10/11 × 150/200/300 m buffer),
join the three normalized pillar scores and compute:

    burden_raw = LIS_score × (1 + α × STD_score + β × Dist_score)

Then min-max normalise to [0, 1] → `rebalancing_burden`.

Inputs (per combination):
  - predicted_LIS_res{R}_{B}m.geojson   → LIS_score
  - predicted_STD_res{R}_{B}m.geojson   → std_score
  - principal_corridor_distance_{R}.geojson → Normalized_Time (= Dist_score)

Output:
  - operating_cost_res{R}_{B}m.geojson
    columns: h3_index, LIS_score, std_score, dist_score,
             burden_raw, rebalancing_burden, geometry
"""

from pathlib import Path
import numpy as np
import geopandas as gpd

# ── Tuneable parameters ────────────────────────────────────────────────────────
ALPHA = 0.2   # weight on STD term
BETA  = 0.2   # weight on distance term

# ── Paths ─────────────────────────────────────────────────────────────────────
HERE     = Path(__file__).resolve().parent
LIS_DIR  = HERE / "Rebalancing_Need"
STD_DIR  = HERE / "Occupancy_std"
DIST_DIR = HERE / "Dist_Major_Roads"

COMBINATIONS = [
    (10, 150),
    (10, 200),
    (10, 300),
    (11, 150),
    (11, 200),
    (11, 300),
]

for res, radius in COMBINATIONS:
    tag = f"res{res}_{radius}m"
    print(f"\n── {tag} ──────────────────────────────────────────────")

    lis_path  = LIS_DIR  / f"predicted_LIS_{tag}.geojson"
    std_path  = STD_DIR  / f"predicted_STD_{tag}.geojson"
    dist_path = DIST_DIR / f"principal_corridor_distance_{res}.geojson"

    lis_gdf  = gpd.read_file(str(lis_path))[["h3_index", "LIS_score", "geometry"]]
    std_gdf  = gpd.read_file(str(std_path))[["h3_index", "std_score"]]
    dist_gdf = gpd.read_file(str(dist_path))[["h3_index", "Normalized_Time"]]

    # ── Join on h3_index ──────────────────────────────────────────────────────
    merged = (
        lis_gdf
        .merge(std_gdf,  on="h3_index", how="left")
        .merge(dist_gdf, on="h3_index", how="left")
    )

    n_total   = len(merged)
    n_no_dist = merged["Normalized_Time"].isna().sum()
    if n_no_dist:
        print(f"  WARNING: {n_no_dist}/{n_total} hexagons have no distance value — filling with 1.0 (worst case)")
        merged["Normalized_Time"] = merged["Normalized_Time"].fillna(1.0)

    merged = merged.rename(columns={"Normalized_Time": "dist_score"})

    # ── Compound burden ───────────────────────────────────────────────────────
    lis  = merged["LIS_score"].values
    std  = merged["std_score"].values
    dist = merged["dist_score"].values

    burden_raw = lis * (1 + ALPHA * std + BETA * dist)

    v_min, v_max = burden_raw.min(), burden_raw.max()
    operational_cost = (burden_raw - v_min) / (v_max - v_min)

    merged["burden_raw"]       = burden_raw
    merged["operational_cost"] = operational_cost

    print(f"  burden_raw      : min={burden_raw.min():.4f}  max={burden_raw.max():.4f}  mean={burden_raw.mean():.4f}")
    print(f"  operational_cost: min={operational_cost.min():.4f}  max={operational_cost.max():.4f}")

    # ── Save ─────────────────────────────────────────────────────────────────
    out_cols = ["h3_index", "LIS_score", "std_score", "dist_score",
                "burden_raw", "operational_cost", "geometry"]
    out_gdf  = gpd.GeoDataFrame(merged[out_cols], geometry="geometry", crs=lis_gdf.crs)
    out_path = HERE / f"operating_cost_{tag}.geojson"
    out_gdf.to_file(str(out_path), driver="GeoJSON")
    print(f"  Saved {len(out_gdf):,} hexagons → {out_path.name}")

print("\nAll done.")
