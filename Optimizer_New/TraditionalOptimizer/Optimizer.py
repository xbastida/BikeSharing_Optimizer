import warnings
warnings.filterwarnings('ignore')

import argparse
import itertools
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
import geopandas as gpd
import h3
import pulp

# ═══════════════════════════════════════════════════════════
#  DEFAULT PARAMETER GRID  —  edit here
# ═══════════════════════════════════════════════════════════
DEFAULT_N_VALUES     = [80, 85]
DEFAULT_W_VALUES     = [0.8, 1]
DEFAULT_R_REF_VALUES = [100, 150]

# Fixed parameters
N_REF      = 70   # reference station count for adaptive radius scaling
TIME_LIMIT = 300  # ILP solver time limit (seconds)

H3_RESOLUTION = 11  # H3 resolution of the hexagonal grid
SURROUNDING_RADIUS = 200  # radius in metres for demand and cost calculations

DOCK_MIN = 15
DOCK_MAX = 23

# ═══════════════════════════════════════════════════════════
#  PATHS  —  relative to this script's location
# ═══════════════════════════════════════════════════════════
SCRIPT_DIR  = Path(__file__).resolve().parent
PROJECT_DIR = SCRIPT_DIR.parent.parent

DEMAND_PATH       = PROJECT_DIR / f'Demand_Prediction/demand_predictions_{H3_RESOLUTION}_{SURROUNDING_RADIUS}.geojson'
COST_PATH         = PROJECT_DIR / f'Operating_Cost_Prediction/operating_cost_res{H3_RESOLUTION}_{SURROUNDING_RADIUS}m.geojson'
STATIONS_PATH     = PROJECT_DIR / 'data' / 'Dependent_Datasets' / 'Station_Data' / 'stations.gpkg'
FEASIBILITY_PATH  = PROJECT_DIR / 'Optimizer' / 'Station_location_boundary' / 'Possible_station_locations.geojson'
H3_COL            = f'h3_res_{H3_RESOLUTION}'

OUTPUT_DIR = SCRIPT_DIR / 'Results1'


# ═══════════════════════════════════════════════════════════
#  DATA LOADING (done once, reused across all runs)
# ═══════════════════════════════════════════════════════════

def load_data():
    """Load and merge all data needed for the optimizer. Returns a dict."""
    print('Loading data …')

    # --- Feasibility mask (physically placeable locations) ---
    # The mask is stored at res10; expand to H3_RESOLUTION children if needed.
    feas_gdf = gpd.read_file(str(FEASIBILITY_PATH))[['h3_index']]
    feas_res = h3.get_resolution(feas_gdf['h3_index'].iloc[0])
    if feas_res == H3_RESOLUTION:
        feasible_set = set(feas_gdf['h3_index'])
    else:
        feasible_set = set()
        for cell in feas_gdf['h3_index']:
            feasible_set.update(h3.cell_to_children(cell, H3_RESOLUTION))
    print(f'  Feasibility mask  : {len(feas_gdf)} res{feas_res} hexagons → {len(feasible_set)} res{H3_RESOLUTION} cells')

    # --- Demand score ---
    demand_gdf = gpd.read_file(str(DEMAND_PATH))[['h3_index', 'demand_score', 'geometry']]
    print(f'  Demand field      : {len(demand_gdf)} hexagons  ({DEMAND_PATH.name})')

    # --- Operating cost (renamed to rebalancing_burden for internal use) ---
    cost_gdf = gpd.read_file(str(COST_PATH))[['h3_index', 'operational_cost']]
    cost_gdf = cost_gdf.rename(columns={'operational_cost': 'rebalancing_burden'})
    print(f'  Operating cost    : {len(cost_gdf)} hexagons  ({COST_PATH.name})')

    # --- Merge demand + cost + feasibility ---
    hexagons = (
        demand_gdf[demand_gdf['h3_index'].isin(feasible_set)]
        .merge(cost_gdf, on='h3_index', how='inner')
    ).reset_index(drop=True)
    print(f'  Merged field      : {len(hexagons)} hexagons (after feasibility filter)')

    # --- Current stations ---
    current_stations = gpd.read_file(str(STATIONS_PATH))
    TOTAL_DOCK_BUDGET = int(current_stations['Total de anclajes'].sum())
    current_h3 = set(current_stations[H3_COL].dropna())
    print(f'  Current stations  : {len(current_stations)} (dock budget={TOTAL_DOCK_BUDGET})')

    # --- Mandatory stations: electrical hookup OR intermodal node ---
    mandatory_h3 = set()
    if 'Acometida_binario' in current_stations.columns:
        mask = current_stations['Acometida_binario'].astype(bool)
        mandatory_h3 |= set(current_stations.loc[mask, H3_COL].dropna())
        print(f'  Mandatory (Acometida_binario=True)  : {mask.sum()}')
    else:
        print('  WARNING: column "Acometida_binario" not found — skipped.')
    if 'Intermodal_Node' in current_stations.columns:
        mask = current_stations['Intermodal_Node'].astype(bool)
        mandatory_h3 |= set(current_stations.loc[mask, H3_COL].dropna())
        print(f'  Mandatory (Intermodal_Node=True)    : {mask.sum()}')
    else:
        print('  WARNING: column "Intermodal_Node" not found — skipped.')
    print(f'  Mandatory stations total (union)    : {len(mandatory_h3)}')

    mandatory_idx_list = hexagons.index[hexagons['h3_index'].isin(mandatory_h3)].tolist()
    mandatory_present  = set(hexagons.loc[mandatory_idx_list, 'h3_index'])
    mandatory_missing  = mandatory_h3 - mandatory_present
    if mandatory_missing:
        print(
            f'  WARNING: {len(mandatory_missing)} mandatory h3 code(s) are NOT in the '
            f'merged feasibility/demand/rebal field and cannot be enforced.'
        )
    mandatory_idx = np.array(mandatory_idx_list, dtype=np.int64)
    print(f'  Mandatory hexagon indices enforceable: {len(mandatory_idx)}')

    # --- Pairwise hex-to-hex distance matrix ---
    print('  Computing hex-to-hex distance matrix …')
    hex_proj = hexagons.to_crs('EPSG:25830')
    centroids = np.column_stack([
        hex_proj.geometry.centroid.x.values,
        hex_proj.geometry.centroid.y.values,
    ])
    diff = centroids[:, np.newaxis, :] - centroids[np.newaxis, :, :]
    hex_dist_matrix = np.sqrt((diff ** 2).sum(axis=2))

    print('Data loading complete.\n')

    return {
        'hexagons':          hexagons,
        'current_stations':  current_stations,
        'current_h3':        current_h3,
        'mandatory_idx':     mandatory_idx,
        'TOTAL_DOCK_BUDGET': TOTAL_DOCK_BUDGET,
        'hex_dist_matrix':   hex_dist_matrix,
        'centroids':         centroids,
    }


def _check_mandatory_separation(mandatory_idx, hex_dist_matrix, R_REF_values, N_values, demand_norm):
    """
    Warn if any pair of mandatory stations violates the minimum separation
    for the tightest (largest R_REF, smallest N) configuration in the grid.
    Uses max() (Approach 5 stricter rule): conflict when dist < max(ri, rj).
    """
    if len(mandatory_idx) < 2:
        return True

    R_ref_max = max(R_REF_values) * np.sqrt(N_REF / min(N_values))
    R_min_global = (2 / 3) * R_ref_max

    ok = True
    for a, i in enumerate(mandatory_idx):
        for b, j in enumerate(mandatory_idx):
            if b <= a:
                continue
            dist = hex_dist_matrix[i, j]
            ri = R_ref_max * 2 - (R_ref_max * 2 - R_min_global) * demand_norm[i]
            rj = R_ref_max * 2 - (R_ref_max * 2 - R_min_global) * demand_norm[j]
            # Approach 5: stricter — use max of the two radii
            min_sep = max(ri, rj)
            if dist < min_sep:
                print(
                    f'  ⚠ CONFLICT between mandatory stations idx={i} and idx={j}: '
                    f'dist={dist:.0f}m < min_sep={min_sep:.0f}m '
                    f'(worst-case R_REF={max(R_REF_values)}, N={min(N_values)}). '
                    f'These runs will be infeasible.'
                )
                ok = False
    return ok


# ═══════════════════════════════════════════════════════════
#  SINGLE OPTIMISATION RUN
# ═══════════════════════════════════════════════════════════

def run_optimisation(data, N, W, R_REF):
    """
    Run one ILP optimisation for a given (N, W, R_REF) triple.
    Mandatory stations are fixed via x[i] == 1 constraints.

    Approach 5 difference from Approach 4:
      Conflict criterion uses max(radii[i], radii[j]) instead of min().
      Both stations must agree on the separation distance — the stricter
      (larger) radius always wins.  Low-demand hexagons keep their large
      exclusion zone even when a high-demand neighbour is nearby.

    Returns a dict with results or None if infeasible.
    """
    hexagons          = data['hexagons']
    current_h3        = data['current_h3']
    mandatory_idx     = data['mandatory_idx']
    TOTAL_DOCK_BUDGET = data['TOTAL_DOCK_BUDGET']
    hex_dist_matrix   = data['hex_dist_matrix']

    H = len(hexagons)

    if len(mandatory_idx) > N:
        print(f'  *** N={N} is smaller than the number of mandatory stations '
              f'({len(mandatory_idx)}). Skipping. ***')
        return None

    # ── Normalise ────────────────────────────────────────
    d = hexagons['demand_score'].values
    b = hexagons['rebalancing_burden'].values

    demand_norm = (d - d.min()) / (d.max() - d.min())
    rebal_norm  = (b - b.min()) / (b.max() - b.min())

    combined_score = W * demand_norm - (1 - W) * rebal_norm

    # ── Adaptive radius ──────────────────────────────────
    R_ref = R_REF * np.sqrt(N_REF / N)
    R_min = (2 / 3) * R_ref
    R_max = 2 * R_ref
    radii = R_max - (R_max - R_min) * demand_norm

    # ── Conflict pairs (Approach 5: max instead of min) ──
    # A pair conflicts when dist < max(radii[i], radii[j]).
    # The station with the larger exclusion zone determines the required gap.
    r_max_pair = np.maximum(radii[:, np.newaxis], radii[np.newaxis, :])
    conflict = hex_dist_matrix < r_max_pair
    np.fill_diagonal(conflict, False)

    # ── Build ILP ────────────────────────────────────────
    tag = f'N{N}_W{W}_R{R_REF}'
    print(f'\n{"="*60}')
    print(f'  Building ILP  —  N={N}  W={W}  R_REF={R_REF}  [Approach 6: max separation + mandatory-only kept]')
    print(f'  Mandatory stations: {len(mandatory_idx)}  |  free slots: {N - len(mandatory_idx)}')
    print(f'{"="*60}')

    prob = pulp.LpProblem(f'StationPlacement_{tag}', pulp.LpMaximize)
    x = {i: pulp.LpVariable(f'x_{i}', cat='Binary') for i in range(H)}

    # Objective
    prob += pulp.lpSum(combined_score[i] * x[i] for i in range(H))

    # 1. Cardinality — exactly N stations
    prob += pulp.lpSum(x[i] for i in range(H)) == N

    # 2. Mandatory stations — force selection
    mandatory_set = set(mandatory_idx.tolist())
    for i in mandatory_idx:
        prob += x[i] == 1

    # 3. Exclusion (conflict) constraints
    # Both-mandatory pairs are skipped — they are forced to coexist by design.
    n_excl = 0
    for i in range(H):
        for j in range(i + 1, H):
            if conflict[i, j] and not (i in mandatory_set and j in mandatory_set):
                prob += x[i] + x[j] <= 1
                n_excl += 1
    print(f'  Exclusion constraints : {n_excl}')
    print(f'  Mandatory constraints : {len(mandatory_idx)}')
    print(f'  Total constraints     : {n_excl + 1 + len(mandatory_idx)}')

    # ── Solve ────────────────────────────────────────────
    t0 = time.time()
    solver = pulp.PULP_CBC_CMD(msg=0, timeLimit=TIME_LIMIT)
    prob.solve(solver)
    elapsed = time.time() - t0

    status    = pulp.LpStatus[prob.status]
    obj_value = pulp.value(prob.objective)

    # MIP gap
    best_bound = getattr(prob, 'bestBound', None)
    if best_bound is not None and obj_value is not None and abs(obj_value) > 1e-9:
        mip_gap = abs(best_bound - obj_value) / abs(obj_value)
    else:
        mip_gap = 0.0 if status == 'Optimal' else float('nan')

    print(f'\n  Status       : {status}')
    print(f'  Objective    : {obj_value}')
    print(f'  MIP gap      : {mip_gap*100:.3f}%')
    print(f'  Solve time   : {elapsed:.1f} s')

    if status not in ('Optimal', 'Not Solved'):
        print(f'  *** Solver returned status={status}. Skipping this configuration. ***')
        return None

    # ── Extract selected stations ────────────────────────
    selected_idx = [i for i in range(H) if pulp.value(x[i]) > 0.5]
    print(f'  Stations selected : {len(selected_idx)}  '
          f'(mandatory confirmed: {sum(1 for i in selected_idx if i in mandatory_set)})')

    # ── Post-solve separation check ──────────────────────
    # Verify the solution respects the max-radius pairwise constraint.
    violations = []
    sel_set = set(selected_idx)
    for a, i in enumerate(selected_idx):
        for b, j in enumerate(selected_idx):
            if b <= a:
                continue
            d_ij = hex_dist_matrix[i, j]
            required = max(radii[i], radii[j])
            if d_ij < required:
                violations.append((i, j, d_ij, required))
    if violations:
        print(f'  ⚠ SEPARATION VIOLATIONS in solution: {len(violations)} pairs')
        for i, j, d_ij, req in violations[:5]:
            print(f'    idx {i}↔{j}: dist={d_ij:.0f}m < required={req:.0f}m')
    else:
        print(f'  ✓ All separation constraints satisfied.')

    # ── Compare to current layout ────────────────────────
    current_in_field = hexagons[hexagons['h3_index'].isin(current_h3)].copy()
    current_in_field['demand_norm']    = demand_norm[current_in_field.index]
    current_in_field['rebal_norm']     = rebal_norm[current_in_field.index]
    current_in_field['combined_score'] = combined_score[current_in_field.index]

    current_score = current_in_field['combined_score'].sum()
    ilp_score     = obj_value if obj_value is not None else 0
    improvement   = (ilp_score - current_score) / abs(current_score) * 100 if current_score != 0 else 0

    selected_h3  = set(hexagons.iloc[selected_idx]['h3_index'])
    # "kept" = only stations the optimizer was forced to include (mandatory).
    # A freely-chosen station that coincidentally lands on a former location is "new".
    retained     = {hexagons.iloc[i]['h3_index'] for i in selected_idx if i in mandatory_set}
    new_stations = selected_h3 - retained
    removed      = current_h3  - selected_h3

    # ── Dock count assignment ────────────────────────────
    sel_demand_norm = demand_norm[selected_idx]
    raw_docks   = DOCK_MIN + (DOCK_MAX - DOCK_MIN) * sel_demand_norm
    dock_counts = np.round(raw_docks).astype(int).clip(DOCK_MIN, DOCK_MAX)

    current_total = dock_counts.sum()
    diff = TOTAL_DOCK_BUDGET - current_total
    if diff != 0:
        slack_upper = DOCK_MAX - dock_counts
        slack_lower = dock_counts - DOCK_MIN
        order = np.argsort(-sel_demand_norm)
        for idx in np.tile(order, 10):
            if diff == 0:
                break
            if diff > 0 and slack_upper[idx] > 0:
                add = min(diff, slack_upper[idx])
                dock_counts[idx] += add
                slack_upper[idx] -= add
                diff -= add
            elif diff < 0 and slack_lower[idx] > 0:
                remove = min(-diff, slack_lower[idx])
                dock_counts[idx] -= remove
                slack_lower[idx] -= remove
                diff += remove

    # ── Build per-station output ─────────────────────────
    selected_gdf = hexagons.iloc[selected_idx].copy().reset_index(drop=True)
    selected_gdf['demand_norm']    = sel_demand_norm
    selected_gdf['rebal_norm']     = rebal_norm[selected_idx]
    selected_gdf['combined_score'] = combined_score[selected_idx]
    selected_gdf['radius']         = radii[selected_idx]
    selected_gdf['dock_count']     = dock_counts
    selected_gdf['mandatory']      = [i in mandatory_set for i in selected_idx]
    selected_gdf['status']         = [
        'kept' if i in mandatory_set else 'new' for i in selected_idx]

    # ── Summary ──────────────────────────────────────────
    summary = {
        'N':                 N,
        'W':                 W,
        'R_REF':             R_REF,
        'mandatory_stations': int(len(mandatory_idx)),
        'solver_status':     status,
        'mip_gap_pct':       round(mip_gap * 100, 3),
        'solve_time_s':      round(elapsed, 1),
        'ilp_score':         round(ilp_score, 4) if ilp_score else None,
        'current_score':     round(current_score, 4),
        'improvement_pct':   round(improvement, 1),
        'retained':          len(retained),
        'new_stations':      len(new_stations),
        'removed':           len(removed),
        'total_docks':       int(dock_counts.sum()),
        'avg_demand':        round(float(sel_demand_norm.mean()), 4),
        'avg_rebal':         round(float(rebal_norm[selected_idx].mean()), 4),
    }

    print(f'\n  ILP score       : {summary["ilp_score"]}')
    print(f'  Current score   : {summary["current_score"]}')
    print(f'  Improvement     : {summary["improvement_pct"]}%')
    print(f'  Retained / New  : {summary["retained"]} / {summary["new_stations"]}')
    print(f'  Total docks     : {summary["total_docks"]}')

    return {
        'summary':  summary,
        'stations': selected_gdf[['h3_index', 'geometry', 'demand_norm', 'rebal_norm',
                                   'combined_score', 'radius', 'dock_count',
                                   'mandatory', 'status']],
        'tag':      tag,
    }


# ═══════════════════════════════════════════════════════════
#  MAIN — LOOP OVER PARAMETER GRID
# ═══════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(
        description='ILP Station Optimizer — Approach 6 (mandatory stations + strict max-separation + mandatory-only kept)')
    parser.add_argument('--n', type=int,   nargs='+', default=None,
                        help='Number of stations (space-separated list)')
    parser.add_argument('--w', type=float, nargs='+', default=None,
                        help='Demand weight (space-separated list)')
    parser.add_argument('--r', type=int,   nargs='+', default=None,
                        help='Reference exclusion radius in metres (space-separated list)')
    args = parser.parse_args()

    n_values     = args.n if args.n else DEFAULT_N_VALUES
    w_values     = args.w if args.w else DEFAULT_W_VALUES
    r_ref_values = args.r if args.r else DEFAULT_R_REF_VALUES

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    data = load_data()

    mandatory_idx = data['mandatory_idx']
    print(f'\n  Mandatory stations: {len(mandatory_idx)} enforceable '
          f'(Acometida_binario OR Intermodal_Node).')
    if len(mandatory_idx) > 0:
        d = data['hexagons']['demand_score'].values
        demand_norm_pre = (d - d.min()) / (d.max() - d.min())
        _check_mandatory_separation(
            mandatory_idx, data['hex_dist_matrix'],
            r_ref_values, n_values, demand_norm_pre,
        )

    param_grid = list(itertools.product(n_values, w_values, r_ref_values))
    total_runs = len(param_grid)
    print(f'\n{"#"*60}')
    print(f'  Parameter grid: {total_runs} combinations')
    print(f'    N values      : {n_values}')
    print(f'    W values      : {w_values}')
    print(f'    R_REF values  : {r_ref_values}')
    print(f'    Mandatory     : {len(mandatory_idx)} stations fixed')
    print(f'    Separation    : STRICT (max of pairwise radii)')
    print(f'    Kept def.     : mandatory-only (not coincidental reuse)')
    print(f'{"#"*60}\n')

    all_summaries = []

    for run_idx, (N, W, R_REF) in enumerate(param_grid, 1):
        print(f'\n>>> Run {run_idx}/{total_runs}  —  N={N}, W={W}, R_REF={R_REF}')

        result = run_optimisation(data, N, W, R_REF)

        if result is None:
            all_summaries.append({
                'N': N, 'W': W, 'R_REF': R_REF,
                'mandatory_stations': int(len(mandatory_idx)),
                'solver_status': 'Infeasible/Error',
            })
            continue

        stations_file = OUTPUT_DIR / f'stations_{result["tag"]}.geojson'
        result['stations'].to_file(str(stations_file), driver='GeoJSON')
        print(f'  Saved → {stations_file.name}')

        all_summaries.append(result['summary'])

    # ── Save consolidated summary ────────────────────────
    summary_df   = pd.DataFrame(all_summaries)
    summary_file = OUTPUT_DIR / 'optimisation_summary.csv'
    summary_df.to_csv(str(summary_file), index=False)
    print(f'\n{"="*60}')
    print(f'  All runs complete.  Summary → {summary_file}')
    print(f'{"="*60}')

    json_file = OUTPUT_DIR / 'optimisation_summary.json'
    with open(str(json_file), 'w') as f:
        json.dump(all_summaries, f, indent=2)
    print(f'  JSON summary → {json_file}\n')


if __name__ == '__main__':
    main()
