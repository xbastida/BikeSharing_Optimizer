"""
Compute drive time from every H3 hexagon centroid to the nearest secondary
(principal) road corridor, for resolution 10 and 11.

Method (mirrors Closeness_to_roads.ipynb):
  - Multi-source Dijkstra on the *reversed* OSM drive graph, with all nodes
    on/near secondary roads as sources → gives each node the shortest drive
    time *to* the corridor, respecting one-way rules.
  - Hex centroid is snapped to its nearest graph node; drive time is read off.

Inputs
------
  data/Initial_Explanatory_Datasets/Base_Hexagons/Base_Hexagons_{10,11}.geojson
  Operating_Cost_Prediction/Dist_Major_Roads/secondary_roads.gpkg

Graph cache (downloaded once, reused):
  Operating_Cost_Prediction/Dist_Major_Roads/drive_network_ss.graphml

Outputs
-------
  Operating_Cost_Prediction/Dist_Major_Roads/principal_corridor_distance_10.geojson
  Operating_Cost_Prediction/Dist_Major_Roads/principal_corridor_distance_11.geojson
"""

from pathlib import Path

import geopandas as gpd
import networkx as nx
import numpy as np
import osmnx as ox
from shapely.ops import transform

ox.settings.use_cache   = True
ox.settings.log_console = False

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
HERE       = Path(__file__).resolve().parent
BASE_HEX   = HERE.parent.parent / "data/Initial_Explanatory_Datasets/Base_Hexagons"
SECONDARY  = HERE / "secondary_roads.gpkg"
GRAPH_CACHE = HERE / "drive_network_ss.graphml"

RESOLUTIONS          = [10, 11]
BUFFER_M             = 800    # convex-hull buffer for graph download
SECONDARY_EDGE_BUF_M = 35     # buffer around secondary roads to find graph nodes
NORM_CAP_SEC         = 480    # seconds above which Normalized_Time = 1

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _swap_xy(geom):
    return transform(lambda x, y, z=None: (y, x) if z is None else (y, x, z), geom)

def _fix_coords(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Base_Hexagons_*.geojson stores (lat, lon) as (x, y) — fix if needed."""
    gdf = gdf.copy()
    minx = gdf.total_bounds[0]
    if minx > 30:                        # latitude on x-axis → swap
        gdf["geometry"] = gdf.geometry.map(_swap_xy)
        print("  Applied lat/lon coordinate swap.")
    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:4326")
    return gdf

# ---------------------------------------------------------------------------
# Load secondary roads
# ---------------------------------------------------------------------------
print(f"Loading secondary roads: {SECONDARY.name}")
secondary = gpd.read_file(SECONDARY).to_crs("EPSG:4326")
secondary_utm = secondary.to_crs("EPSG:25830")
print(f"  {len(secondary)} segments")

# ---------------------------------------------------------------------------
# Build / load drive graph (shared for both resolutions)
# ---------------------------------------------------------------------------
# Use res-10 hexagons to define the study area (larger set, same city)
hex10 = _fix_coords(gpd.read_file(BASE_HEX / "Base_Hexagons_10.geojson")).to_crs("EPSG:4326")
pts_3857 = hex10.to_crs("EPSG:3857")
hull_buf  = pts_3857.union_all().convex_hull.buffer(BUFFER_M)
poly_ll   = gpd.GeoSeries([hull_buf], crs="EPSG:3857").to_crs("EPSG:4326").iloc[0]

if GRAPH_CACHE.exists():
    print(f"Loading cached drive graph: {GRAPH_CACHE.name}")
    G = ox.load_graphml(GRAPH_CACHE)
else:
    print("Downloading drive network (may take a few minutes) …")
    G = ox.graph_from_polygon(poly_ll, network_type="drive", simplify=True)
    ox.save_graphml(G, GRAPH_CACHE)
    print(f"  Saved → {GRAPH_CACHE}")

G = ox.project_graph(G, to_crs="EPSG:25830")
G = ox.routing.add_edge_speeds(G)
G = ox.routing.add_edge_travel_times(G)

# Identify graph nodes on/near secondary roads
_, edges = ox.graph_to_gdfs(G)
sec_buf = secondary_utm.geometry.buffer(SECONDARY_EDGE_BUF_M).union_all()
on_sec  = edges.geometry.intersects(sec_buf)
u_arr   = edges.loc[on_sec].index.get_level_values("u").to_numpy()
v_arr   = edges.loc[on_sec].index.get_level_values("v").to_numpy()
secondary_nodes = {int(x) for x in np.unique(np.concatenate([u_arr, v_arr]))}
print(f"  Graph nodes on/near secondary roads: {len(secondary_nodes)}")

# Multi-source Dijkstra on reversed graph (drive *toward* corridors)
print("Running multi-source Dijkstra …")
Gr        = G.reverse()
time_dist = nx.multi_source_dijkstra_path_length(Gr, secondary_nodes, weight="travel_time")

# ---------------------------------------------------------------------------
# Per-resolution: snap centroids → read travel time → save GeoJSON
# ---------------------------------------------------------------------------
for res in RESOLUTIONS:
    print(f"\n── Resolution {res} ──────────────────────────────")
    hex_path = BASE_HEX / f"Base_Hexagons_{res}.geojson"
    hex_gdf  = _fix_coords(gpd.read_file(hex_path)).to_crs("EPSG:4326")
    hex_utm  = hex_gdf.to_crs("EPSG:25830")

    centroids_utm = gpd.GeoDataFrame(
        hex_gdf[["h3_index"]],
        geometry=hex_utm.geometry.centroid,
        crs="EPSG:25830",
    )

    # Snap each centroid to nearest drive-graph node
    nx_ids = ox.distance.nearest_nodes(
        G,
        centroids_utm.geometry.x.values,
        centroids_utm.geometry.y.values,
    )

    drive_time_sec = np.array(
        [time_dist.get(int(n), np.nan) for n in nx_ids], dtype=float
    )

    normalized = np.where(
        np.isnan(drive_time_sec),
        np.nan,
        np.minimum(drive_time_sec / NORM_CAP_SEC, 1.0),
    )

    centroids_utm = centroids_utm.assign(
        drive_time_sec=drive_time_sec,
        drive_time_min=drive_time_sec / 60.0,
        Normalized_Time=normalized,
    )

    missing = np.isnan(drive_time_sec).sum()
    print(f"  Hexagons: {len(hex_gdf):,}  |  no route: {missing}")
    print(f"  Drive time range: "
          f"[{np.nanmin(drive_time_sec):.1f}, {np.nanmax(drive_time_sec):.1f}] sec")

    # Attach polygon geometry (WGS84) and save
    out_gdf = hex_gdf.merge(
        centroids_utm[["h3_index", "drive_time_sec", "drive_time_min", "Normalized_Time"]],
        on="h3_index", how="left",
    )
    out_gdf = gpd.GeoDataFrame(out_gdf, geometry="geometry", crs="EPSG:4326")

    out_path = HERE / f"principal_corridor_distance_{res}.geojson"
    out_gdf.to_file(out_path, driver="GeoJSON")
    print(f"  Saved → {out_path.name}")

print("\nDone.")
