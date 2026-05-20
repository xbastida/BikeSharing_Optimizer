"""
Demand regression with KNN-IDW hybrid scoring.

Training target: Corrected_Usage (total trips / influence area, trips/m²)
                 from data/Dependent_Datasets/station_trip_counts.csv

Features: explanatory variables from
          data/Initial_Explanatory_Datasets/Merged_Explanatory_Datasets/scores_{RES}_{RADIUS}.geojson

Merge key: scores["h3_index"] == station_trip_counts["h3_10" | "h3_11"]

For hexagons with a station the actual observed density is pinned as-is.
For every other hexagon the final score is a distance-weighted blend of:
  - the LightGBM model prediction  (trusted far from any station)
  - an IDW estimate from the K nearest station actuals  (trusted close to a station)

Blend weight:  alpha(h) = exp(-d_nearest / SIGMA)
IDW score:     score_idw = sum(w_i * actual_i) / sum(w_i),  w_i = 1 / d_i^IDW_POWER
Final score:   alpha * score_idw + (1 - alpha) * score_model   (then re-normalised to [0,1])

Output: Prediction/Regression/demand_predictions_{RES}_{RADIUS}.geojson
"""

import warnings
warnings.filterwarnings("ignore")

from pathlib import Path

import numpy as np
import pandas as pd
import geopandas as gpd
from scipy.spatial import cKDTree
from sklearn.cluster import KMeans
from sklearn.model_selection import cross_val_predict, GridSearchCV, KFold, LeaveOneGroupOut
from sklearn.metrics import r2_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
import lightgbm as lgb

# ---------------------------------------------------------------------------
# Tuneable parameters
# ---------------------------------------------------------------------------
RESOLUTION = 11      # 10 or 11
RADIUS_M   = 150     # must match an available scores file (150, 200, 300 …)

K          = 7       # nearest stations for IDW
SIGMA      = 600.0   # spatial decay (metres)
IDW_POWER  = 1       # inverse-distance exponent

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
BASE        = Path(__file__).resolve().parent.parent
SCORES_PATH = BASE / f"data/Initial_Explanatory_Datasets/Merged_Explanatory_Datasets/scores_{RESOLUTION}_{RADIUS_M}.geojson"
Y_PATH      = BASE / "data/Dependent_Datasets/station_trip_counts.csv"
OUT_PATH    = BASE / f"Demand_Prediction/demand_predictions_{RESOLUTION}_{RADIUS_M}.geojson"

FEATURES = [
    "total_bike_lane_meters",
    "Effective Population",
    "altitude",
    "num_workers",
    "num_entropy",
    "POI_Education_300m",
    "POI_Rest_300m",
    "income_per_person",
    "city_center",
]

H3_COL = f"h3_{RESOLUTION}"   # column in station_trip_counts.csv

# ---------------------------------------------------------------------------
# 1. Load data
# ---------------------------------------------------------------------------
print(f"Loading scores: {SCORES_PATH.name}")
scores_gdf = gpd.read_file(SCORES_PATH)   # h3_index + features + geometry

print(f"Loading station targets: {Y_PATH.name}")
stations_df = pd.read_csv(Y_PATH)[[H3_COL, "Corrected_Usage"]].rename(
    columns={H3_COL: "h3_index", "Corrected_Usage": "actual_density"}
)

# Training set: station hexagons only
train_df = stations_df.merge(
    scores_gdf.drop(columns="geometry"), on="h3_index", how="inner"
)
print(f"  Training stations matched: {len(train_df)} / {len(stations_df)}")

X     = train_df[FEATURES].values
y     = train_df["actual_density"].values
y_log = np.log1p(y)

# ---------------------------------------------------------------------------
# 2. Spatial block CV
# ---------------------------------------------------------------------------
print("Building spatial blocks for CV…")
train_geo = train_df.merge(scores_gdf[["h3_index", "geometry"]], on="h3_index", how="left")
train_geo = gpd.GeoDataFrame(train_geo, geometry="geometry", crs=scores_gdf.crs).to_crs("EPSG:25830")

coords = np.column_stack([
    train_geo.geometry.centroid.x.values,
    train_geo.geometry.centroid.y.values,
])
groups = KMeans(n_clusters=5, random_state=42, n_init=20).fit_predict(coords)

# ---------------------------------------------------------------------------
# 3. Tune and train LightGBM
# ---------------------------------------------------------------------------
print("Tuning LightGBM…")
lgb_pipe = Pipeline([("sc", StandardScaler()), ("m", lgb.LGBMRegressor(random_state=42, verbose=-1))])
param_grid = {
    "m__n_estimators":  [200, 400],
    "m__max_depth":     [3, 5, 7],
    "m__learning_rate": [0.05, 0.1, 0.2],
    "m__num_leaves":    [15, 31, 63],
}
gs = GridSearchCV(lgb_pipe, param_grid, cv=KFold(5, shuffle=True, random_state=42),
                  scoring="r2", n_jobs=-1, verbose=0)
gs.fit(X, y_log)
final_model = gs.best_estimator_
final_model.fit(X, y_log)
print(f"  Best params: {gs.best_params_}")
print(f"  In-sample R² (log): {r2_score(y_log, final_model.predict(X)):.4f}")

logo = LeaveOneGroupOut()
y_cv = np.expm1(cross_val_predict(final_model, X, y_log, groups=groups, cv=logo)).clip(0)
print(f"  Spatial-block CV R²: {r2_score(y, y_cv):.4f}")

# ---------------------------------------------------------------------------
# 4. Citywide model prediction
# ---------------------------------------------------------------------------
print("Predicting all city hexagons…")
X_all      = scores_gdf[FEATURES].values
pred_model = np.expm1(final_model.predict(X_all)).clip(0)

hex_all = scores_gdf[["h3_index"]].copy()
hex_all["pred_model"] = pred_model

# ---------------------------------------------------------------------------
# 5. Hexagon centroids in metric CRS for distance computation
# ---------------------------------------------------------------------------
scores_utm = scores_gdf[["h3_index", "geometry"]].to_crs("EPSG:25830").copy()
scores_utm["cx"] = scores_utm.geometry.centroid.x
scores_utm["cy"] = scores_utm.geometry.centroid.y
hex_all = hex_all.merge(scores_utm[["h3_index", "cx", "cy"]], on="h3_index", how="left")

# ---------------------------------------------------------------------------
# 6. Merge actual station densities
# ---------------------------------------------------------------------------
hex_all = hex_all.merge(stations_df, on="h3_index", how="left")
has_actual = hex_all["actual_density"].notna()
print(f"  Station hexagons  (actual):   {has_actual.sum()}")
print(f"  Non-station hexagons (blend): {(~has_actual).sum()}")

# ---------------------------------------------------------------------------
# 7. IDW blend
# ---------------------------------------------------------------------------
print(f"Applying IDW blend (K={K}, sigma={SIGMA} m, power={IDW_POWER})…")

station_rows     = hex_all[has_actual].dropna(subset=["cx", "cy"])
station_coords   = station_rows[["cx", "cy"]].values
station_densities = station_rows["actual_density"].values

tree   = cKDTree(station_coords)
k_use  = min(K, len(station_densities))
dists, idxs = tree.query(hex_all[["cx", "cy"]].values, k=k_use, workers=-1)

if k_use == 1:
    dists = dists[:, np.newaxis]
    idxs  = idxs[:, np.newaxis]

eps         = 1e-6
weights_idw = 1.0 / np.maximum(dists, eps) ** IDW_POWER
score_idw   = (weights_idw * station_densities[idxs]).sum(axis=1) / weights_idw.sum(axis=1)

d_nearest = dists[:, 0]
alpha     = np.exp(-d_nearest / SIGMA)

density_final = np.where(
    has_actual.values,
    hex_all["actual_density"].values,
    alpha * score_idw + (1 - alpha) * hex_all["pred_model"].values,
)

hex_all["density_hybrid_knn"] = density_final
hex_all["alpha"]        = alpha
hex_all["score_source"] = np.where(has_actual.values, "actual", "blend")

d_min, d_max            = density_final.min(), density_final.max()
hex_all["demand_score"] = (density_final - d_min) / (d_max - d_min)

print(f"  Density range: [{d_min:.6f}, {d_max:.6f}] trips/m²")

# ---------------------------------------------------------------------------
# 8. Attach geometry and save
# ---------------------------------------------------------------------------
print(f"Saving → {OUT_PATH}")

out_gdf = (
    scores_gdf[["h3_index", "geometry"]]
    .merge(
        hex_all[["h3_index", "density_hybrid_knn", "demand_score", "alpha", "score_source"]],
        on="h3_index", how="inner",
    )
    .rename(columns={"density_hybrid_knn": "pred_usage_density"})
    .dropna(subset=["geometry"])
)
out_gdf = gpd.GeoDataFrame(out_gdf, geometry="geometry", crs=scores_gdf.crs)
out_gdf.to_file(str(OUT_PATH), driver="GeoJSON")

print(f"Saved {len(out_gdf):,} hexagons → {OUT_PATH.name}")
print(f"Columns: {out_gdf.columns.tolist()}")
print("\nSource breakdown:")
print(out_gdf["score_source"].value_counts().to_string())
