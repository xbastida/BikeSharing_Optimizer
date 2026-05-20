import pandas as pd
import geopandas as gpd
from pathlib import Path
import numpy as np

trip_data_path = Path(__file__).parent
station_data_path = trip_data_path.parent / "Station_Data"

stations = gpd.read_file(station_data_path / "stations.gpkg")

trips = pd.read_csv(trip_data_path / "trips.csv", encoding="utf-8")
trips["Fecha de inicio"] = pd.to_datetime(trips["Fecha de inicio"], format="%Y-%m-%d %H:%M:%S", errors="coerce")
trips["Fecha de fin"] = pd.to_datetime(trips["Fecha de fin"], format="%Y-%m-%d %H:%M:%S", errors="coerce")

full_stations = pd.read_csv(trip_data_path / "Full_Stations_2024.csv", encoding="utf-16le")
empty_stations = pd.read_csv(trip_data_path / "Empty_Stations_2024.csv", encoding="utf-16le")
full_stations["Start"] = pd.to_datetime(full_stations["Start"], errors="coerce")
full_stations["End"] = pd.to_datetime(full_stations["End"], errors="coerce")
empty_stations["Start"] = pd.to_datetime(empty_stations["Start"], errors="coerce")
empty_stations["End"] = pd.to_datetime(empty_stations["End"], errors="coerce")

# Build date list from the trips date range
min_date = trips["Fecha de inicio"].dropna().dt.date.min()
max_date = trips["Fecha de inicio"].dropna().dt.date.max()
date_range = pd.date_range(start=min_date, end=max_date, freq="D")
Dias = [(d.strftime("%d/%m/%Y"), d.strftime("%A")) for d in date_range]

estaciones_dataframe = trips["Nombre de estación de inicio"].unique()
print(estaciones_dataframe)


def calculate_station_timeseries(selected_station, selected_date, weekday, trips_df, beginning_bikes=0):
    if isinstance(selected_date, str):
        selected_date_dt = pd.to_datetime(selected_date, format="%d/%m/%Y")
    else:
        selected_date_dt = pd.to_datetime(selected_date)

    selected_date_str = selected_date_dt.strftime("%d/%m/%Y")

    trips_date = trips_df[trips_df["Fecha de inicio"].dt.date == selected_date_dt.date()]

    events = []

    start_trips = trips_date[trips_date["Nombre de estación de inicio"] == selected_station]
    for _, trip in start_trips.iterrows():
        if pd.notna(trip["Fecha de inicio"]):
            events.append((trip["Fecha de inicio"], -1))

    end_trips = trips_date[trips_date["Nombre de estación de fin de viaje"] == selected_station]
    for _, trip in end_trips.iterrows():
        if pd.notna(trip["Fecha de fin"]):
            events.append((trip["Fecha de fin"], 1))

    events.sort(key=lambda x: x[0])

    current_bikes = beginning_bikes

    if events:
        times = [events[0][0]]
        bike_counts = [beginning_bikes]
        changes = []

        for time, change in events:
            current_bikes += change
            times.append(time)
            bike_counts.append(current_bikes)
            changes.append(change)
    else:
        day_start = selected_date_dt
        day_end = day_start + pd.Timedelta(days=1)
        times = [day_start, day_end]
        bike_counts = [beginning_bikes, beginning_bikes]
        changes = [0, 0]

    selected_date_start = selected_date_dt
    selected_date_end = selected_date_dt + pd.Timedelta(days=1)

    full_periods = full_stations[
        (full_stations["Station Name"] == selected_station) &
        (full_stations["Start"] >= selected_date_start) &
        (full_stations["Start"] < selected_date_end)
    ].copy()

    empty_periods = empty_stations[
        (empty_stations["Station Name"] == selected_station) &
        (empty_stations["Start"] >= selected_date_start) &
        (empty_stations["Start"] < selected_date_end)
    ].copy()

    # Capacity: prefer full/empty event data, fall back to stations.gpkg
    station_capacity = None
    if len(full_periods) > 0:
        station_capacity = full_periods["Station nominal dock capacity"].iloc[0]
    elif len(empty_periods) > 0:
        station_capacity = empty_periods["Station nominal dock capacity"].iloc[0]
    else:
        station_rows_full = full_stations[full_stations["Station Name"] == selected_station]
        station_rows_empty = empty_stations[empty_stations["Station Name"] == selected_station]
        if len(station_rows_full) > 0:
            station_capacity = station_rows_full["Station nominal dock capacity"].iloc[0]
        elif len(station_rows_empty) > 0:
            station_capacity = station_rows_empty["Station nominal dock capacity"].iloc[0]
        else:
            gpkg_rows = stations[stations["Nombre"] == selected_station]
            if len(gpkg_rows) > 0:
                station_capacity = gpkg_rows["Total de anclajes"].iloc[0]

    initial_occupation = bike_counts[0] if bike_counts else beginning_bikes
    final_occupation = bike_counts[-1] if bike_counts else beginning_bikes
    num_departures = len(start_trips)
    num_arrivals = len(end_trips)

    if events:
        timeseries_occupation = list(zip(times, bike_counts, changes))
    else:
        timeseries_occupation = [(times[0], bike_counts[0], changes[0])]

    return {
        'Station_Name': selected_station,
        'Date': selected_date_str,
        'Weekday': weekday,
        'Initial occupation': initial_occupation,
        'Final occupation': final_occupation,
        'Station capacity': station_capacity,
        'Number of departures': num_departures,
        'Number of arrivals': num_arrivals,
        'Timeseries': timeseries_occupation,
    }


all_station_dataseries = []

total_combinations = len(estaciones_dataframe) * len(Dias)
print(f"\nProcessing {total_combinations} station-day combinations...")
print("This may take a while...\n")

processed = 0
for station in estaciones_dataframe:
    station_rows = stations[stations["Nombre"] == station]
    if len(station_rows) == 0:
        print(f"Warning: Station '{station}' not found in stations dataframe. Skipping...")
        continue

    beginning_bikes = 0

    for day, weekday in Dias:
        result = calculate_station_timeseries(station, day, weekday, trips, beginning_bikes)
        if result is not None:
            all_station_dataseries.append(result)
        processed += 1
        if processed % 100 == 0:
            print(f"Processed {processed}/{total_combinations} combinations...")

all_station_dataseries = pd.DataFrame(all_station_dataseries)

output_path = trip_data_path / "Occupancy.csv"
output_path.parent.mkdir(parents=True, exist_ok=True)
all_station_dataseries.to_csv(output_path, index=False, encoding="utf-8")
print(f"\nSaved to {output_path}")
