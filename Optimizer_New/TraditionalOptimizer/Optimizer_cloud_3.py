import warnings
warnings.filterwarnings('ignore')

import argparse
import itertools
import json
import time
from pathlib import Path
import h3 as _h3
import numpy as np
import pandas as pd
import geopandas as gpd
import pulp
from shapely.geometry import Polygon


# ═══════════════════════════════════════════════════════════
#  DEFAULT PARAMETER GRID  —  edit here
# ═══════════════════════════════════════════════════════════
DEFAULT_N_VALUES     = [110,120]
DEFAULT_W_VALUES     = [1]
DEFAULT_R_REF_VALUES = [170]

# Population coverage constraint values to sweep — None disables coverage for that run.
# 100% means all buildings inside the Accounted Area are covered.
DEFAULT_COVERAGE_PCT_VALUES = [0.85, 0.90]

# Fixed parameters
N_REF                = 70    # reference station count for adaptive radius scaling
RADIUS_DECAY_EXPONENT = 0.33  # how fast exclusion radius shrinks as N grows
                               # 0.5 = sqrt (constant area), 0.25 = slower decay, 0.0 = flat
TIME_LIMIT = 300  # ILP solver time limit (seconds)

H3_RES = 11
CAPTURING_RADIUS = 150

DOCK_MIN = 15
DOCK_MAX = 23

# ═══════════════════════════════════════════════════════════
#  PATHS  —  relative to this script's location
# ═══════════════════════════════════════════════════════════
SCRIPT_DIR = Path(__file__).resolve().parent
BASE       = SCRIPT_DIR

DEMAND_SCORE_PATH     = BASE / "Data" / "Demand" / f'demand_predictions_{H3_RES}_{CAPTURING_RADIUS}.geojson'
OPCOST_PATH           = BASE / "Data" / "Operating_Cost" / f'operating_cost_res{H3_RES}_{CAPTURING_RADIUS}m.geojson'
FEASIBILITY_PATH      = BASE / "Data" / "Possible_Area" / f'Feasibility_{H3_RES}.geojson'
ACCOUNTED_AREA_PATH   = BASE / "Data" / "Possible_Area" / "Accounted_Area.geojson"
STATIONS_PATH         = BASE / "Data" / 'stations.gpkg'

OUTPUT_DIR = SCRIPT_DIR / 'Results' / '8c'

COVERAGE_RADIUS = 200  # metres — a building is "covered" if a station is within this distance

BUILDINGS_PATH = BASE / 'Data' / 'Coverage' / 'buildings_with_population.gpkg'


# ═══════════════════════════════════════════════════════════
#  DATA LOADING (done once, reused across all runs)
# ═══════════════════════════════════════════════════════════

def load_data(load_coverage=False):
    """Load and merge all data needed for the optimizer. Returns a dict."""
    print('Loading data …')

    feasibility = gpd.read_file(str(FEASIBILITY_PATH))[['h3_index', 'geometry']]
    print(f'  Feasibility field : {len(feasibility)} res{H3_RES} hexagons')
    # --- Demand score ---
    demand_gdf = gpd.read_file(str(DEMAND_SCORE_PATH))[['h3_index', 'demand_score']]
    print(f'  Demand: regression  ({len(demand_gdf)} hexagons)')

    # --- Rebalancing burden ---
    rebal_gdf = gpd.read_file(str(OPCOST_PATH))[['h3_index', 'operational_cost']]
    print(f'  Rebalancing: {OPCOST_PATH.name}  ({len(rebal_gdf)} hexagons)')

    # --- Merge to feasibility field ---
    hexagons = (
        feasibility
        .merge(demand_gdf, on='h3_index', how='inner')
        .merge(rebal_gdf,  on='h3_index', how='inner')
    ).reset_index(drop=True)
    print(f'  Merged field      : {len(hexagons)} hexagons')

    # --- Current stations ---
    current_stations = gpd.read_file(str(STATIONS_PATH))
    TOTAL_DOCK_BUDGET = int(current_stations['Total de anclajes'].sum())
    current_h3 = set(current_stations[f'h3_res_{H3_RES}'].dropna())
    print(f'  Current stations  : {len(current_stations)} (dock budget={TOTAL_DOCK_BUDGET})')

    # --- Mandatory stations: electrical hookup OR intermodal node ---
    mandatory_h3 = set()
    if 'Acometida_binario' in current_stations.columns:
        mask = current_stations['Acometida_binario'].astype(bool)
        mandatory_h3 |= set(current_stations.loc[mask, f'h3_res_{H3_RES}'].dropna())
        print(f'  Mandatory (Acometida_binario=True)  : {mask.sum()}')
    else:
        print('  WARNING: column "Acometida_binario" not found — skipped.')
    if 'Intermodal_Node' in current_stations.columns:
        mask = current_stations['Intermodal_Node'].astype(bool)
        mandatory_h3 |= set(current_stations.loc[mask, f'h3_res_{H3_RES}'].dropna())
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

    if load_coverage:
        # --- Load accounted area and filter buildings to it ---
        print('  Loading accounted area …')
        accounted = gpd.read_file(str(ACCOUNTED_AREA_PATH)).to_crs('EPSG:25830')
        accounted_union = accounted.geometry.unary_union

        print('  Loading buildings for population coverage …')
        buildings = gpd.read_file(str(BUILDINGS_PATH))[['Total_building', 'geometry']]
        buildings_proj = buildings.to_crs('EPSG:25830')

        # Keep only buildings whose centroid falls inside the accounted area
        bld_centroids_geom = buildings_proj.geometry.centroid
        inside_mask = bld_centroids_geom.within(accounted_union)
        buildings_proj = buildings_proj[inside_mask].reset_index(drop=True)
        print(f'  Buildings in accounted area: {len(buildings_proj)} '
              f'(of {len(buildings)} total)')

        bld_centroids = np.column_stack([
            buildings_proj.geometry.centroid.x.values,
            buildings_proj.geometry.centroid.y.values,
        ])
        building_pops = buildings_proj['Total_building'].fillna(0).values.astype(float)
        total_pop = float(building_pops.sum())
        if total_pop == 0:
            raise ValueError(
                f"No population found in accounted area — check {BUILDINGS_PATH} "
                f"and {ACCOUNTED_AREA_PATH}"
            )

        # Shape (H, B): distance from each hexagon centroid to each building centroid
        diff = centroids[:, np.newaxis, :] - bld_centroids[np.newaxis, :, :]  # (H, B, 2)
        bld_dist_matrix = np.sqrt((diff ** 2).sum(axis=2))                    # (H, B)
        del diff

        # coverage_sets[b] = indices of hexagons within COVERAGE_RADIUS of building b
        coverage_sets = [
            np.where(bld_dist_matrix[:, b] <= COVERAGE_RADIUS)[0].tolist()
            for b in range(len(buildings_proj))
        ]

        coverable_pop = float(sum(
            building_pops[b] for b in range(len(buildings_proj)) if coverage_sets[b]
        ))
        print(f'  Accounted area pop  : {total_pop:.0f}  (= 100% coverage target)')
        print(f'  Geometrically reachable: {coverable_pop:.0f} '
              f'({100*coverable_pop/total_pop:.1f}% of accounted area)')
        coverable_frac = coverable_pop / total_pop

    if not load_coverage:
        building_pops  = None
        coverage_sets  = None
        total_pop      = None
        coverable_frac = None

    print('Data loading complete.\n')

    return {
        'hexagons':          hexagons,
        'current_stations':  current_stations,
        'current_h3':        current_h3,
        'mandatory_idx':     mandatory_idx,
        'TOTAL_DOCK_BUDGET': TOTAL_DOCK_BUDGET,
        'hex_dist_matrix':   hex_dist_matrix,
        'centroids':         centroids,
        # coverage (None when load_coverage=False)
        'building_pops':     building_pops,
        'coverage_sets':     coverage_sets,
        'total_pop':         total_pop,
        'coverable_frac':    coverable_frac,
    }


def _check_mandatory_separation(mandatory_idx, hex_dist_matrix, R_REF_values, N_values, demand_norm):
    """
    Warn if any pair of mandatory stations violates the minimum separation
    for the tightest (largest R_REF, smallest N) configuration in the grid.
    Uses max() (Approach 5 stricter rule): conflict when dist < max(ri, rj).
    """
    if len(mandatory_idx) < 2:
        return True

    R_ref_max = max(R_REF_values) * (N_REF / min(N_values)) ** RADIUS_DECAY_EXPONENT
    R_min_global = (2 / 3) * R_ref_max

    ok = True
    for a, i in enumerate(mandatory_idx):
        for b, j in enumerate(mandatory_idx):
            if b <= a:
                continue
            dist = hex_dist_matrix[i, j]
            ri = R_ref_max * 2 - (R_ref_max * 2 - R_min_global) * demand_norm[i]
            rj = R_ref_max * 2 - (R_ref_max * 2 - R_min_global) * demand_norm[j]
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

def run_optimisation(data, N, W, R_REF, coverage_pct=None):
    """
    Run one ILP optimisation for a given (N, W, R_REF) triple.
    Mandatory stations are fixed via x[i] == 1 constraints.

    Population coverage (when --coverage is set) is computed relative to
    buildings inside the Accounted Area only. 100% = full accounted-area coverage.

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
    b = hexagons['operational_cost'].values

    demand_norm = d
    rebal_norm  = b

    combined_score = W * demand_norm - (1 - W) * rebal_norm

    # ── Adaptive radius ──────────────────────────────────
    R_ref = R_REF * (N_REF / N) ** RADIUS_DECAY_EXPONENT
    R_min = (2 / 3) * R_ref
    R_max = 2 * R_ref
    radii = R_max - (R_max - R_min) * demand_norm

    # ── Conflict pairs (max instead of min) ──────────────
    r_max_pair = np.maximum(radii[:, np.newaxis], radii[np.newaxis, :])
    conflict = hex_dist_matrix < r_max_pair
    np.fill_diagonal(conflict, False)

    # ── Build ILP ────────────────────────────────────────
    cov_suffix = f'_COV{int(coverage_pct * 100)}' if coverage_pct is not None else ''
    tag = f'N{N}_W{W}_R{R_REF}{cov_suffix}'
    print(f'\n{"="*60}')
    print(f'  Building ILP  —  N={N}  W={W}  R_REF={R_REF}')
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
    n_excl = 0
    for i in range(H):
        for j in range(i + 1, H):
            if conflict[i, j] and not (i in mandatory_set and j in mandatory_set):
                prob += x[i] + x[j] <= 1
                n_excl += 1
    print(f'  Exclusion constraints : {n_excl}')
    print(f'  Mandatory constraints : {len(mandatory_idx)}')
    print(f'  Total constraints     : {n_excl + 1 + len(mandatory_idx)}')

    # 4. Population coverage constraint (optional)
    # Coverage is relative to buildings inside the Accounted Area.
    n_cov = 0
    y_bld = {}
    if coverage_pct is not None:
        building_pops = data['building_pops']
        coverage_sets = data['coverage_sets']
        total_pop     = data['total_pop']

        for b, cset in enumerate(coverage_sets):
            valid = [i for i in cset if i < H]
            if not valid:
                continue
            y_bld[b] = pulp.LpVariable(f'y_{b}', cat='Binary')
            prob += y_bld[b] <= pulp.lpSum(x[i] for i in valid)
            n_cov += 1

        prob += (
            pulp.lpSum(building_pops[b] * y_bld[b] for b in y_bld)
            >= coverage_pct * total_pop
        )
        print(f'  Coverage target     : {coverage_pct*100:.1f}% of {total_pop:.0f} accounted-area pop')
        print(f'  Coverage variables  : {n_cov} buildings with reachable hexagons')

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
    violations = []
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

    # Coverage achieved (relative to accounted area)
    if coverage_pct is not None and y_bld:
        covered_pop = sum(
            data['building_pops'][b]
            for b, yb in y_bld.items()
            if pulp.value(yb) is not None and pulp.value(yb) > 0.5
        )
        summary['coverage_target_pct']   = round(coverage_pct * 100, 1)
        summary['coverage_achieved_pct'] = round(100 * covered_pop / data['total_pop'], 2)
    else:
        summary['coverage_target_pct']   = None
        summary['coverage_achieved_pct'] = None

    print(f'\n  ILP score       : {summary["ilp_score"]}')
    print(f'  Current score   : {summary["current_score"]}')
    print(f'  Improvement     : {summary["improvement_pct"]}%')
    print(f'  Retained / New  : {summary["retained"]} / {summary["new_stations"]}')
    print(f'  Total docks     : {summary["total_docks"]}')
    if coverage_pct is not None:
        print(f'  Coverage achieved   : {summary["coverage_achieved_pct"]}%  '
              f'(target {summary["coverage_target_pct"]}% of accounted area)')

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
        description='ILP Station Optimizer — accounted-area population coverage')
    parser.add_argument('--n', type=int,   nargs='+', default=None,
                        help='Number of stations (space-separated list)')
    parser.add_argument('--w', type=float, nargs='+', default=None,
                        help='Demand weight (space-separated list)')
    parser.add_argument('--r', type=int,   nargs='+', default=None,
                        help='Reference exclusion radius in metres (space-separated list)')
    parser.add_argument('--coverage', type=float, nargs='+', default=None,
                        help='Coverage fraction(s) to sweep (space-separated, 0.0–1.0), '
                             'e.g. --coverage 0.80 0.85 0.90')
    args = parser.parse_args()

    if args.coverage is not None:
        for v in args.coverage:
            if not (0.0 < v <= 1.0):
                parser.error(f'--coverage values must be in the range (0.0, 1.0], got {v}')

    n_values              = args.n        if args.n        else DEFAULT_N_VALUES
    w_values              = args.w        if args.w        else DEFAULT_W_VALUES
    r_ref_values          = args.r        if args.r        else DEFAULT_R_REF_VALUES
    coverage_pct_values   = args.coverage if args.coverage else DEFAULT_COVERAGE_PCT_VALUES

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    any_coverage = any(v is not None for v in coverage_pct_values)
    data = load_data(load_coverage=any_coverage)

    if any_coverage and data['coverable_frac'] is not None:
        for v in coverage_pct_values:
            if v is not None and v > data['coverable_frac']:
                print(
                    f'  WARNING: coverage target {v*100:.1f}% exceeds geometrically '
                    f'coverable accounted-area population ({data["coverable_frac"]*100:.1f}%). '
                    f'Runs with this target will likely be infeasible.'
                )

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

    param_grid = list(itertools.product(n_values, w_values, r_ref_values, coverage_pct_values))
    total_runs = len(param_grid)
    print(f'\n{"#"*60}')
    print(f'  Parameter grid: {total_runs} combinations')
    print(f'    N values        : {n_values}')
    print(f'    W values        : {w_values}')
    print(f'    R_REF values    : {r_ref_values}')
    print(f'    Coverage values : {coverage_pct_values}')
    print(f'    Mandatory       : {len(mandatory_idx)} stations fixed')
    print(f'    Separation      : STRICT (max of pairwise radii)')
    print(f'{"#"*60}\n')

    all_summaries = []

    for run_idx, (N, W, R_REF, coverage_pct) in enumerate(param_grid, 1):
        cov_label = f'{coverage_pct*100:.0f}%' if coverage_pct is not None else 'none'
        print(f'\n>>> Run {run_idx}/{total_runs}  —  N={N}, W={W}, R_REF={R_REF}, COV={cov_label}')

        result = run_optimisation(data, N, W, R_REF, coverage_pct=coverage_pct)

        if result is None:
            all_summaries.append({
                'N': N, 'W': W, 'R_REF': R_REF,
                'coverage_target_pct': round(coverage_pct * 100, 1) if coverage_pct else None,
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
