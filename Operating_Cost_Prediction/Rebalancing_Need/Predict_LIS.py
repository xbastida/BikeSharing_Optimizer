"""
LIS citywide prediction — KNN-IDW hybrid regression.

For each of the 6 explanatory datasets (res10/11 × 150/200/300 m buffer):
  1. Join observed LIS from current_LIS.geojson with station features.
  2. RepeatedKFold CV selects best model per target (default hyperparameters);
     Wilcoxon test confirms vs. runner-up.
  3. LOO validation reported.
  4. Best model predicts citywide; blended with KNN-IDW from station actuals.
     alpha = exp(-d_nearest / SIGMA);  hybrid = alpha*IDW + (1-alpha)*model
  5. Each target min-max normalised; main alias LIS_score = normalised
     Total_Redistribution_Burden_hrs.

Targets: Total_Redistribution_Burden_hrs, LIS_high_bike_hours, LIS_low_bike_hours
Output:  predicted_LIS_res{10|11}_{150|200|300}m.geojson  (6 files)
"""

import warnings
warnings.filterwarnings("ignore")

from pathlib import Path
import numpy as np
import pandas as pd
import geopandas as gpd
from scipy.spatial import cKDTree
from scipy.stats import skew, wilcoxon

from sklearn.base import clone
from sklearn.dummy import DummyRegressor
from sklearn.ensemble import (
    RandomForestRegressor, ExtraTreesRegressor, GradientBoostingRegressor,
)
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge, Lasso, ElasticNet, LinearRegression
from sklearn.model_selection import (
    cross_validate, RepeatedKFold, LeaveOneOut,
)
from sklearn.neighbors import KNeighborsRegressor
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVR

# ── Tuneable parameters ────────────────────────────────────────────────────────
K         = 5      # nearest stations used for IDW
SIGMA     = 600.0  # spatial decay radius in metres
IDW_POWER = 2

# ── Paths ─────────────────────────────────────────────────────────────────────
HERE         = Path(__file__).resolve().parent
PROJECT      = HERE.parent.parent
LIS_PATH     = HERE / "current_LIS.geojson"
DATASETS_DIR = PROJECT / "data" / "Initial_Explanatory_Datasets" / "Merged_Explanatory_Datasets"

DATASETS = [
    ("scores_10_150.geojson", 10, 150),
    ("scores_10_200.geojson", 10, 200),
    ("scores_10_300.geojson", 10, 300),
    ("scores_11_150.geojson", 11, 150),
    ("scores_11_200.geojson", 11, 200),
    ("scores_11_300.geojson", 11, 300),
]

X_COLUMNS = [
    "total_bike_lane_meters",
    "Effective Population",
    "altitude",
    "num_workers",
    "income_per_person",
    "city_center",
    "POI_Education_300m",
    "POI_Rest_300m",
    "num_entropy",
]

RAW_TARGETS = [
    "Total_Redistribution_Burden_hrs",
    "LIS_high_bike_hours",
    "LIS_low_bike_hours",
]

# ── Load station actuals (geometry used for KNN tree) ─────────────────────────
print("Loading current_LIS.geojson...")
lis_gdf   = gpd.read_file(str(LIS_PATH))
lis_gdf_m = lis_gdf.to_crs("EPSG:25830").copy()
lis_gdf_m["cx"] = lis_gdf_m.geometry.centroid.x
lis_gdf_m["cy"] = lis_gdf_m.geometry.centroid.y
station_coords  = lis_gdf_m[["cx", "cy"]].values
tree = cKDTree(station_coords)
print(f"  {len(lis_gdf)} stations loaded")

# ── Model zoo ─────────────────────────────────────────────────────────────────
def scaled_model(est):
    return Pipeline([
        ("imputer", SimpleImputer(strategy="median")),
        ("scaler",  StandardScaler()),
        ("model",   est),
    ])

def unscaled_model(est):
    return Pipeline([
        ("imputer", SimpleImputer(strategy="median")),
        ("model",   est),
    ])

MODELS = {
    "DummyMean":        unscaled_model(DummyRegressor(strategy="mean")),
    "LinearRegression": scaled_model(LinearRegression()),
    "Ridge":            scaled_model(Ridge()),
    "Lasso":            scaled_model(Lasso(max_iter=20000)),
    "ElasticNet":       scaled_model(ElasticNet(max_iter=20000)),
    "KNN":              scaled_model(KNeighborsRegressor()),
    "SVR_RBF":          scaled_model(SVR(kernel="rbf")),
    "RandomForest":     unscaled_model(RandomForestRegressor(random_state=42)),
    "ExtraTrees":       unscaled_model(ExtraTreesRegressor(random_state=42)),
    "GradientBoosting": unscaled_model(GradientBoostingRegressor(random_state=42)),
}

outer_cv = RepeatedKFold(n_splits=5, n_repeats=5, random_state=42)
scoring  = {"rmse": "neg_root_mean_squared_error", "r2": "r2"}


def fit_best_model(X_t, y_t, name):
    pipe = clone(MODELS[name])
    pipe.fit(X_t, y_t)
    return pipe


# ── Per-dataset loop ───────────────────────────────────────────────────────────
for fname, res, radius in DATASETS:
    SEP = "=" * 70
    print(f"\n{SEP}")
    print(f"Dataset: {fname}  (H3 res-{res}, {radius} m buffer)")
    print(SEP)

    dataset_all = gpd.read_file(str(DATASETS_DIR / fname))
    h3_col      = f"h3_{res}"   # 'h3_10' or 'h3_11'

    # ── Build training set ─────────────────────────────────────────────────────
    merged = (
        lis_gdf[["Nombre", h3_col] + RAW_TARGETS]
        .rename(columns={h3_col: "h3_index"})
        .merge(dataset_all[["h3_index"] + X_COLUMNS], on="h3_index", how="left")
    )
    print(f"  Training rows: {len(merged)}  "
          f"(features matched: {merged[X_COLUMNS[0]].notna().sum()})")

    # ── Target transform ───────────────────────────────────────────────────────
    transform_decision = {}
    y_column_map       = {}
    for col in RAW_TARGETS:
        sk = skew(merged[col].dropna())
        if abs(sk) > 1:
            transform_decision[col] = "log1p"
            merged[col + "_log"] = np.log1p(merged[col])
            y_column_map[col + "_log"] = col
            print(f"  {col}: skew={sk:.2f} → log1p")
        else:
            transform_decision[col] = "none"
            y_column_map[col] = col
            print(f"  {col}: skew={sk:.2f} → no transform")

    y_columns = list(y_column_map.keys())
    X_train   = merged[X_COLUMNS].apply(pd.to_numeric, errors="coerce")
    Y_train   = merged[y_columns].apply(pd.to_numeric, errors="coerce")

    # ── Nested CV ─────────────────────────────────────────────────────────────
    print("\n  Nested CV model selection:")
    results_rows = []
    fold_scores  = {}

    for target in y_columns:
        y_t   = Y_train[target]
        valid = y_t.notna()
        X_t   = X_train.loc[valid]
        y_tv  = y_t.loc[valid]

        for name, base_model in MODELS.items():
            cv_out = cross_validate(
                clone(base_model), X_t, y_tv,
                cv=outer_cv, scoring=scoring,
                n_jobs=1, return_train_score=False,
            )
            r2_vals   =  cv_out["test_r2"]
            rmse_vals = -cv_out["test_rmse"]
            fold_scores[(target, name)] = r2_vals
            results_rows.append({
                "target":    target,
                "model":     name,
                "r2_mean":   r2_vals.mean(),
                "r2_std":    r2_vals.std(),
                "rmse_mean": rmse_vals.mean(),
            })

    results = (
        pd.DataFrame(results_rows)
        .sort_values(["target", "rmse_mean"])
        .reset_index(drop=True)
    )

    # ── Best model selection (Wilcoxon) ────────────────────────────────────────
    best_model_lookup = {}
    for target in y_columns:
        target_res = results[results["target"] == target]
        best_name  = target_res.iloc[0]["model"]
        best_model_lookup[target] = best_name
        if len(target_res) > 1:
            runner = target_res.iloc[1]
            try:
                _, p = wilcoxon(
                    fold_scores[(target, best_name)] - fold_scores[(target, runner["model"])],
                    alternative="greater",
                )
                sig = "sig" if p < 0.05 else "not sig"
            except ValueError:
                p, sig = 1.0, "test failed"
            print(f"    {target}: {best_name} R²={target_res.iloc[0]['r2_mean']:.3f}  "
                  f"runner-up {runner['model']} R²={runner['r2_mean']:.3f}  p={p:.4f} ({sig})")

    # ── LOO validation ─────────────────────────────────────────────────────────
    print("\n  LOO validation:")
    loo = LeaveOneOut()
    for target in y_columns:
        y_t   = Y_train[target]
        valid = y_t.notna()
        X_t   = X_train.loc[valid]
        y_tv  = y_t.loc[valid]
        name  = best_model_lookup[target]
        fm    = fit_best_model(X_t, y_tv, name)
        loo_out  = cross_validate(fm, X_t, y_tv, cv=loo, scoring=scoring, n_jobs=1)
        r2_loo   =  loo_out["test_r2"].mean()
        rmse_loo = -loo_out["test_rmse"].mean()
        print(f"    {target} ({name}): LOO R²={r2_loo:.3f}  RMSE={rmse_loo:.4f}")

    # ── Domain check & citywide model predictions ─────────────────────────────
    X_city       = dataset_all[X_COLUMNS].apply(pd.to_numeric, errors="coerce")
    X_train_desc = X_train.describe().loc[["min", "max"]]
    in_range     = pd.DataFrame(index=X_city.index)
    for col in X_COLUMNS:
        lo, hi = X_train_desc[col]["min"], X_train_desc[col]["max"]
        in_range[col] = X_city[col].between(lo, hi) | X_city[col].isna()

    pred_city = dataset_all[["h3_index"]].copy()
    pred_city["in_training_domain"] = in_range.all(axis=1).values

    for target in y_columns:
        y_t   = Y_train[target]
        valid = y_t.notna()
        fm    = fit_best_model(X_train.loc[valid], y_t.loc[valid], best_model_lookup[target])
        pred_city[f"pred_{target}"] = fm.predict(X_city)

    # ── KNN-IDW hybrid ─────────────────────────────────────────────────────────
    city_m    = dataset_all.to_crs("EPSG:25830").copy()
    city_m["cx"] = city_m.geometry.centroid.x
    city_m["cy"] = city_m.geometry.centroid.y
    all_coords   = city_m[["cx", "cy"]].values

    k_actual    = min(K, len(lis_gdf))
    dists, idxs = tree.query(all_coords, k=k_actual)
    if k_actual == 1:
        dists = dists[:, np.newaxis]
        idxs  = idxs[:, np.newaxis]

    eps         = 1e-6
    weights_idw = 1.0 / np.maximum(dists, eps) ** IDW_POWER
    alpha_idw   = np.exp(-dists[:, 0] / SIGMA)

    pred_city["alpha_idw"] = alpha_idw

    station_h3_set = set(lis_gdf[h3_col].astype(str))
    pred_city["score_source"] = np.where(
        pred_city["h3_index"].isin(station_h3_set), "actual", "blend"
    )

    for raw_target in RAW_TARGETS:
        y_col    = raw_target + "_log" if transform_decision[raw_target] == "log1p" else raw_target
        pred_col = f"pred_{y_col}"

        actual_vals_for_idw = (
            lis_gdf[raw_target]
            .fillna(lis_gdf[raw_target].median())
            .values
        )
        score_idw = (
            (weights_idw * actual_vals_for_idw[idxs]).sum(axis=1)
            / weights_idw.sum(axis=1)
        )

        if transform_decision[raw_target] == "log1p":
            model_raw = np.expm1(pred_city[pred_col].values).clip(0)
        else:
            model_raw = pred_city[pred_col].values.clip(0)

        actual_series = lis_gdf.set_index(h3_col)[raw_target]
        actual_mapped = pred_city["h3_index"].map(actual_series).fillna(
            pd.Series(model_raw, index=pred_city.index)
        )

        hybrid_raw = np.where(
            pred_city["h3_index"].isin(station_h3_set),
            actual_mapped.values,
            alpha_idw * score_idw + (1 - alpha_idw) * model_raw,
        )
        pred_city[f"hybrid_{raw_target}"] = hybrid_raw

        v_min, v_max = hybrid_raw.min(), hybrid_raw.max()
        pred_city[f"{raw_target}_score"] = (hybrid_raw - v_min) / (v_max - v_min)

    pred_city["LIS_score"] = pred_city["Total_Redistribution_Burden_hrs_score"]

    print(f"\n  Source breakdown: {pred_city['score_source'].value_counts().to_dict()}")

    # ── Save ───────────────────────────────────────────────────────────────────
    out_cols = (
        ["h3_index"] +
        [f"hybrid_{t}" for t in RAW_TARGETS] +
        [f"{t}_score"  for t in RAW_TARGETS] +
        ["LIS_score", "alpha_idw", "score_source", "in_training_domain"]
    )
    out_gdf = gpd.GeoDataFrame(
        pred_city[out_cols],
        geometry=dataset_all["geometry"].values,
        crs=dataset_all.crs,
    )
    out_path = HERE / f"predicted_LIS_res{res}_{radius}m.geojson"
    out_gdf.to_file(str(out_path), driver="GeoJSON")
    print(f"  Saved {len(out_gdf):,} hexagons → {out_path.name}")

print("\nAll done.")
