import folium
import geopandas as gpd
from pathlib import Path

BASE = Path(__file__).resolve().parent
RADIUS_M = 300

stations = gpd.read_file(BASE / "Station_Data/stations.gpkg")
if stations.crs is None or stations.crs.to_epsg() != 4326:
    stations = stations.to_crs("EPSG:4326")

stations_utm = stations.to_crs("EPSG:25830")
buffers_utm  = stations_utm.copy()
buffers_utm["geometry"] = buffers_utm.geometry.buffer(RADIUS_M)
buffers_wgs  = buffers_utm.to_crs("EPSG:4326")

centre = stations.geometry.union_all().centroid
m = folium.Map(location=[centre.y, centre.x], zoom_start=14, tiles="CartoDB positron")

for _, row in buffers_wgs.iterrows():
    folium.GeoJson(
        row.geometry.__geo_interface__,
        style_function=lambda _: {
            "fillColor": "#3388ff",
            "color":     "#1a5fa8",
            "weight":    1.5,
            "fillOpacity": 0.15,
        },
        tooltip=folium.Tooltip(f"<b>{row['Nombre']}</b>"),
    ).add_to(m)

for _, row in stations.iterrows():
    folium.CircleMarker(
        location=[row.geometry.y, row.geometry.x],
        radius=5,
        color="#1a5fa8",
        fill=True,
        fill_color="#3388ff",
        fill_opacity=0.9,
        tooltip=folium.Tooltip(f"<b>{row['Nombre']}</b>"),
    ).add_to(m)

out = BASE / "catchment_300m.html"
m.save(str(out))
print(f"Saved → {out}")
