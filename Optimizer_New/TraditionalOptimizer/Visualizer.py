"""
Visualizer.py
=============
Generates one HTML map for every stations_N*_W*_R*.geojson file found in
the Results1 folder next to this script.

Usage:
    uv run python Visualizer.py

Requirements (already in project):
    folium
"""

import json
import re
from pathlib import Path

import geopandas as gpd

try:
    import folium
    from folium.plugins import MiniMap
except ImportError:
    raise SystemExit("Missing dependency: folium\nRun: uv add folium")

# ── Paths ─────────────────────────────────────────────────────────────────────
SCRIPT_DIR  = Path(__file__).resolve().parent
RESULTS_DIR = SCRIPT_DIR / "Results1"

# ── Colour scheme ─────────────────────────────────────────────────────────────
STATUS_COLORS = {
    "new":     "#2ECC71",
    "kept":    "#3498DB",
    "removed": "#E74C3C",
}
STATUS_LABELS = {
    "new":     "New station",
    "kept":    "Retained (mandatory)",
    "removed": "Removed",
}
MANDATORY_BORDER = "#F39C12"


# ── File discovery ────────────────────────────────────────────────────────────

def scan_results(folder: Path):
    """Return list of (N, W, R_REF, cov, path) tuples sorted by filename."""
    combos = []
    for path in sorted(folder.glob("stations_N*_W*_R*.geojson")):
        m = re.search(r"stations_N(\d+)_W([\d.]+)_R(\d+)(?:_COV(\d+))?\.geojson", path.name)
        if m:
            cov = int(m[4]) if m[4] is not None else None
            combos.append((int(m[1]), float(m[2]), int(m[3]), cov, path))
    return combos


def load_summary(folder: Path):
    json_path = folder / "optimisation_summary.json"
    csv_path  = folder / "optimisation_summary.csv"
    if json_path.exists():
        return json.loads(json_path.read_text())
    if csv_path.exists():
        import csv
        rows = []
        with open(csv_path) as f:
            for row in csv.DictReader(f):
                for k, v in row.items():
                    try:
                        row[k] = float(v) if "." in str(v) else int(v)
                    except (ValueError, TypeError):
                        pass
                rows.append(row)
        return rows
    return []


def find_summary_row(summary, N, W, R, cov=None):
    for row in summary:
        try:
            if (int(row.get("N", -1)) == N
                    and float(row.get("W", -1)) == W
                    and int(row.get("R_REF", -1)) == R):
                row_cov = row.get("coverage_target_pct")
                row_cov_int = int(row_cov) if row_cov is not None else None
                if cov == row_cov_int:
                    return row
        except (TypeError, ValueError):
            pass
    return None


# ── Map building ──────────────────────────────────────────────────────────────

def build_map(geojson_path: Path, summary_row: dict | None) -> folium.Map:
    # Read and reproject to WGS84 regardless of source CRS
    gdf = gpd.read_file(geojson_path).to_crs("EPSG:4326")

    centroid = gdf.geometry.centroid
    centre_lat = centroid.y.mean()
    centre_lon = centroid.x.mean()

    m = folium.Map(
        location=[centre_lat, centre_lon],
        zoom_start=14,
        tiles="CartoDB positron",
        control_scale=True,
    )
    MiniMap(toggle_display=True).add_to(m)

    groups = {
        status: folium.FeatureGroup(name=label, show=True)
        for status, label in STATUS_LABELS.items()
    }

    for _, row in gdf.iterrows():
        props   = row.to_dict()
        status  = props.get("status", "kept")
        color   = STATUS_COLORS.get(status, "#888888")
        is_mand = props.get("mandatory", False)
        border  = MANDATORY_BORDER if is_mand else color
        weight  = 2.5 if is_mand else 1.5

        coords = list(row.geometry.exterior.coords)
        locations = [[lat, lon] for lon, lat in coords]

        tooltip_html = (
            f"<b>{STATUS_LABELS.get(status, status)}</b><br>"
            f"H3 index: {props.get('h3_index', '–')}<br>"
            f"Dock count: {props.get('dock_count', '–')}<br>"
            f"Demand (norm): {props.get('demand_norm', 0):.3f}<br>"
            f"Rebal (norm): {props.get('rebal_norm', 0):.3f}<br>"
            f"Combined score: {props.get('combined_score', 0):.3f}<br>"
            f"Radius: {props.get('radius', 0):.1f} m<br>"
            f"Mandatory: {'Yes' if is_mand else 'No'}"
        )

        folium.Polygon(
            locations=locations,
            color=border,
            weight=weight,
            fill=True,
            fill_color=color,
            fill_opacity=0.55,
            tooltip=folium.Tooltip(tooltip_html, sticky=True),
        ).add_to(groups.get(status, groups["kept"]))

    for g in groups.values():
        g.add_to(m)
    folium.LayerControl(collapsed=False).add_to(m)

    # ── Summary panel ─────────────────────────────────────────────────────
    if summary_row:
        def fmt(v, d=2):
            if v is None:
                return "–"
            return f"{v:.{d}f}" if isinstance(v, float) else str(v)

        panel_html = f"""
        <div style="position:fixed;top:10px;right:10px;z-index:9999;
            background:rgba(255,255,255,0.93);border-radius:10px;
            padding:14px 18px;font-family:'Segoe UI',sans-serif;
            box-shadow:0 4px 18px rgba(0,0,0,0.18);min-width:210px;
            border-left:5px solid #3498DB;">
          <div style="font-size:14px;font-weight:700;margin-bottom:8px;color:#2C3E50;">
            Optimisation Summary</div>
          <table style="font-size:12px;border-collapse:collapse;width:100%">
            <tr><td style="color:#666;padding:2px 6px 2px 0">Scenario</td>
                <td style="font-weight:600">N={summary_row.get('N')} W={summary_row.get('W')} R={summary_row.get('R_REF')}</td></tr>
            <tr><td style="color:#666;padding:2px 6px 2px 0">Solver</td>
                <td style="color:#27AE60;font-weight:600">{summary_row.get('solver_status', '–')}</td></tr>
            <tr><td style="color:#666;padding:2px 6px 2px 0">ILP score</td>
                <td><b>{fmt(summary_row.get('ilp_score'), 4)}</b></td></tr>
            <tr><td style="color:#666;padding:2px 6px 2px 0">Current score</td>
                <td>{fmt(summary_row.get('current_score'), 4)}</td></tr>
            <tr><td style="color:#666;padding:2px 6px 2px 0">Improvement</td>
                <td style="color:#E67E22;font-weight:600">{fmt(summary_row.get('improvement_pct'), 1)}%</td></tr>
            <tr><td style="color:#666;padding:2px 6px 2px 0">Retained</td>
                <td>{summary_row.get('retained', '–')}</td></tr>
            <tr><td style="color:#666;padding:2px 6px 2px 0">New stations</td>
                <td style="color:#2ECC71;font-weight:600">{summary_row.get('new_stations', '–')}</td></tr>
            <tr><td style="color:#666;padding:2px 6px 2px 0">Removed</td>
                <td style="color:#E74C3C">{summary_row.get('removed', '–')}</td></tr>
            <tr><td style="color:#666;padding:2px 6px 2px 0">Total docks</td>
                <td>{summary_row.get('total_docks', '–')}</td></tr>
            <tr><td style="color:#666;padding:2px 6px 2px 0">Avg demand</td>
                <td>{fmt(summary_row.get('avg_demand'), 4)}</td></tr>
            <tr><td style="color:#666;padding:2px 6px 2px 0">Avg rebal</td>
                <td>{fmt(summary_row.get('avg_rebal'), 4)}</td></tr>
            {(
              f'<tr><td style="color:#666;padding:2px 6px 2px 0">Cov. target</td>'
              f'<td>{fmt(summary_row.get("coverage_target_pct"), 1)}%</td></tr>'
              f'<tr><td style="color:#666;padding:2px 6px 2px 0">Cov. achieved</td>'
              f'<td style="color:#27AE60;font-weight:600">{fmt(summary_row.get("coverage_achieved_pct"), 2)}%</td></tr>'
            ) if summary_row.get("coverage_target_pct") is not None else ""}
          </table>
          <div style="margin-top:10px;font-size:11px;color:#999">
            Hover hexagons for details · toggle layers top-left
          </div>
        </div>"""
        m.get_root().html.add_child(folium.Element(panel_html))

    # ── Legend ────────────────────────────────────────────────────────────
    legend_html = """
    <div style="position:fixed;bottom:30px;left:10px;z-index:9999;
        background:rgba(255,255,255,0.93);border-radius:8px;
        padding:10px 14px;font-family:'Segoe UI',sans-serif;
        box-shadow:0 2px 10px rgba(0,0,0,0.15);font-size:12px;">
      <b style="font-size:13px">Legend</b><br>"""
    for status, color in STATUS_COLORS.items():
        legend_html += (
            f'<div style="display:flex;align-items:center;margin-top:5px">'
            f'<span style="width:16px;height:16px;border-radius:3px;background:{color};'
            f'display:inline-block;margin-right:7px;border:2px solid {color}88"></span>'
            f'{STATUS_LABELS[status]}</div>'
        )
    legend_html += (
        f'<div style="display:flex;align-items:center;margin-top:5px">'
        f'<span style="width:16px;height:16px;border-radius:3px;background:transparent;'
        f'display:inline-block;margin-right:7px;border:2px solid {MANDATORY_BORDER}"></span>'
        f'Mandatory (orange border)</div></div>'
    )
    m.get_root().html.add_child(folium.Element(legend_html))

    return m


# ── Entry point ───────────────────────────────────────────────────────────────

def main():
    if not RESULTS_DIR.exists():
        raise SystemExit(f"Results directory not found: {RESULTS_DIR}\nRun Optimizer.py first.")

    combos = scan_results(RESULTS_DIR)
    if not combos:
        raise SystemExit(f"No stations_N*_W*_R*.geojson files found in: {RESULTS_DIR}")

    summary = load_summary(RESULTS_DIR)
    print(f"Found {len(combos)} scenario(s) in {RESULTS_DIR}\n")

    for i, (N, W, R, cov, geojson_path) in enumerate(combos, 1):
        summary_row = find_summary_row(summary, N, W, R, cov)
        cov_suffix  = f"_COV{cov}" if cov is not None else ""
        out_path    = RESULTS_DIR / f"map_N{N}_W{W}_R{R}{cov_suffix}.html"

        cov_label = f"  COV={cov}%" if cov is not None else ""
        print(f"  [{i}/{len(combos)}]  N={N}  W={W}  R={R}{cov_label} … ", end="", flush=True)

        m = build_map(geojson_path, summary_row)
        m.save(str(out_path))

        extra = ""
        if summary_row:
            imp = summary_row.get("improvement_pct")
            if imp is not None:
                extra = f"  (+{imp:.1f}% vs current)"
            cov_ach = summary_row.get("coverage_achieved_pct")
            if cov_ach is not None:
                extra += f"  cov={cov_ach:.1f}%"
        print(f"saved → {out_path.name}{extra}")

    print(f"\nDone. {len(combos)} map(s) in {RESULTS_DIR}")


if __name__ == "__main__":
    main()
