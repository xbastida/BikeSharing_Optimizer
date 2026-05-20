"""
Download secondary roads for Donostia-San Sebastián from OpenStreetMap via OSMnx.

Keeps highway=secondary and highway=secondary_link line geometries,
saves to EPSG:25830 (UTM) GeoPackage.

Output: Operating_Cost_Prediction/secondary_roads.gpkg
"""

from pathlib import Path

import osmnx as ox

PLACE = "Donostia-San Sebastián, Gipuzkoa, Spain"
OUT   = Path(__file__).resolve().parent / "secondary_roads.gpkg"

SECONDARY_TYPES = {"secondary", "secondary_link"}

ox.settings.use_cache   = True
ox.settings.log_console = False

print("Fetching city boundary …")
boundary = ox.geocode_to_gdf(PLACE).geometry.iloc[0]

print("Downloading road features from OSM …")
gdf_hw = ox.features_from_polygon(boundary, tags={"highway": True})
print(f"  Total features: {len(gdf_hw):,}")

# Keep line geometries only
lines = gdf_hw[gdf_hw.geometry.geom_type.isin(["LineString", "MultiLineString"])].copy()

# Normalise the highway tag (can be a list when multiple values are set)
def _first(val):
    if isinstance(val, list):
        return val[0] if val else None
    return val

lines["highway_type"] = lines["highway"].map(_first)

# Filter to secondary roads
secondary = lines[lines["highway_type"].isin(SECONDARY_TYPES)].copy()
print(f"  Secondary road segments: {len(secondary):,}")

# Project to UTM and save
secondary_utm = secondary.to_crs("EPSG:25830")
save_cols = [c for c in ["name", "highway_type", "geometry"] if c in secondary_utm.columns]
secondary_utm[save_cols].to_file(OUT, driver="GPKG")

print(f"\nSaved → {OUT}")
