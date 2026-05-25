import logging
import numpy as np
import pandas as pd
from math import radians, cos, sin, asin, sqrt
from typing import Optional

logger = logging.getLogger("livetracker.analytics.distance")


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """
    Calculate the great circle distance in meters between two points
    on the earth (specified in decimal degrees).

    Args:
        lat1: Latitude of first point in decimal degrees
        lon1: Longitude of first point in decimal degrees
        lat2: Latitude of second point in decimal degrees
        lon2: Longitude of second point in decimal degrees

    Returns:
        Distance in meters between the two points
    """
    # Convert decimal degrees to radians
    lat1, lon1, lat2, lon2 = map(radians, [lat1, lon1, lat2, lon2])

    # Haversine formula
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
    c = 2 * asin(sqrt(a))

    # Radius of earth in meters
    r = 6371000
    return c * r


def compute_segment_distances(
    sub: pd.DataFrame, lat_col="lat", lon_col="lng"
) -> pd.Series:
    """
    Compute Haversine distances (in kilometers) between consecutive GPS points.
    No filtering applied — use compute_filtered_segment_distances for noise reduction.
    """
    n = len(sub)
    seg = np.zeros(n, dtype=float)
    for i in range(1, n):
        lat1, lon1 = sub.iloc[i - 1][lat_col], sub.iloc[i - 1][lon_col]
        lat2, lon2 = sub.iloc[i][lat_col], sub.iloc[i][lon_col]
        if pd.notna(lat1) and pd.notna(lon1) and pd.notna(lat2) and pd.notna(lon2):
            seg[i] = haversine_m(lat1, lon1, lat2, lon2) / 1000.0
    return pd.Series(seg, index=sub.index)


def compute_filtered_segment_distances(
    sub: pd.DataFrame, lat_col="lat", lon_col="lng", speed_col="speed",
    max_segment_km: float = 0.833,
) -> pd.Series:
    """
    Compute Haversine distances (km) between consecutive GPS points with two filters:
      1. Skip segments where BOTH endpoints have speed=0 (stationary GPS drift).
      2. Skip segments > max_segment_km (GPS coordinate jump / teleport noise).
         At 30-second ping intervals, 100 km/h = 0.833 km max realistic hop.

    Args:
        sub: DataFrame in chronological order with lat/lon and optionally speed.
        lat_col: Latitude column name.
        lon_col: Longitude column name.
        speed_col: Speed column name. If absent, speed filter is skipped.
        max_segment_km: Hard cap per segment in km. Default 1.0 km.

    Returns:
        Series of per-segment distances in km (0 for skipped/invalid segments).
    """
    n = len(sub)
    seg = np.zeros(n, dtype=float)
    has_speed = speed_col in sub.columns
    skipped_stationary = 0
    skipped_jump = 0
    skipped_invalid = 0
    counted = 0
    for i in range(1, n):
        lat1, lon1 = sub.iloc[i - 1][lat_col], sub.iloc[i - 1][lon_col]
        lat2, lon2 = sub.iloc[i][lat_col], sub.iloc[i][lon_col]
        if not (pd.notna(lat1) and pd.notna(lon1) and pd.notna(lat2) and pd.notna(lon2)):
            skipped_invalid += 1
            continue
        # Filter 1: skip if both endpoints are stationary
        if has_speed:
            spd1 = float(sub.iloc[i - 1][speed_col] or 0)
            spd2 = float(sub.iloc[i][speed_col] or 0)
            if spd1 == 0 and spd2 == 0:
                skipped_stationary += 1
                continue
        dist_km = haversine_m(lat1, lon1, lat2, lon2) / 1000.0
        # Filter 2: skip GPS coordinate jumps
        if dist_km > max_segment_km:
            skipped_jump += 1
            logger.debug("[GPS SEG %d] SKIP jump %.4f km > %.1f km cap  (%.5f,%.5f)->(%.5f,%.5f)",
                         i, dist_km, max_segment_km, lat1, lon1, lat2, lon2)
            continue
        seg[i] = dist_km
        counted += 1
        logger.debug("[GPS SEG %d] %.4f km  spd=(%.1f,%.1f)  (%.5f,%.5f)->(%.5f,%.5f)",
                     i, dist_km,
                     float(sub.iloc[i-1][speed_col] or 0) if has_speed else -1,
                     float(sub.iloc[i][speed_col] or 0) if has_speed else -1,
                     lat1, lon1, lat2, lon2)
    total = float(np.sum(seg))
    logger.info("[GPS SUMMARY] total=%.4f km | counted=%d | skipped_stationary=%d | skipped_jump=%d | skipped_invalid=%d",
                total, counted, skipped_stationary, skipped_jump, skipped_invalid)
    return pd.Series(seg, index=sub.index)


def _odometer_distance_km(vehicle_data: list) -> Optional[float]:
    """
    Calculate trip distance from cumulative odometer readings.
    Returns max_odom - min_odom across all valid readings, or None if insufficient data.
    """
    odom_values = []
    for point in vehicle_data:
        odom = point.get("odometer")
        if odom is not None:
            try:
                v = float(odom)
                if v > 0:
                    odom_values.append(v)
            except (TypeError, ValueError):
                pass

    logger.info("[ODOMETER] Collected %d valid readings out of %d points",
                 len(odom_values), len(vehicle_data))
    if odom_values:
        logger.info("[ODOMETER] min=%.2f  max=%.2f  spread=%.2f km",
                    min(odom_values), max(odom_values), max(odom_values) - min(odom_values))

    if len(odom_values) < 2:
        logger.info("[ODOMETER] Insufficient readings (%d) — falling back to GPS", len(odom_values))
        return None
    dist = max(odom_values) - min(odom_values)
    # Sanity check: positive and under 1000 km/day
    if 0 < dist < 1000:
        logger.info("[ODOMETER] Distance accepted: %.2f km", dist)
        return round(dist, 2)
    logger.info("[ODOMETER] Distance %.2f km failed sanity check (must be 0 < d < 1000) — falling back to GPS", dist)
    return None


def parse_gps_location(gps_location: str) -> tuple:
    """
    Parse GPS location string in format "lat,lng" to tuple of floats.

    Args:
        gps_location: String in format "21.87020,75.21392"

    Returns:
        Tuple of (latitude, longitude) as floats
    """
    try:
        lat_str, lng_str = gps_location.split(",")
        return float(lat_str.strip()), float(lng_str.strip())
    except (ValueError, AttributeError):
        return None, None


def calculate_trip_analytics(vehicle_data: list) -> dict:
    """
    Calculate trip analytics from vehicle telemetry data.

    Args:
        vehicle_data: List of vehicle data dictionaries (in descending time order - newest first)
                     with structure:
                     {
                       "vehicle_id": 36077,
                       "vehicle_no": "MH18BZ2873",
                       "gps_location": "21.87020,75.21392",
                       "soc": 55,
                       "vehicle_status": "Stop",
                       "last_connected": "2025-11-05T18:25:00+05:30",
                       "driver_name": "DRI36077"
                     }

    Returns:
        Dictionary with trip analytics including total distance, average SOC, etc.
    """
    if not vehicle_data:
        return {
            "total_distance": 0.0,
            "average_soc": 0.0,
            "status_summary": {},
            "total_points": 0,
        }

    # Convert to DataFrame for easier processing
    df_data = []
    for point in vehicle_data:
        # Prefer direct lat/lng fields; fall back to gps_location string
        lat = point.get("latitude")
        lng = point.get("longitude")
        if not lat or not lng:
            lat, lng = parse_gps_location(point.get("gps_location", ""))
        if lat is not None and lng is not None:
            df_data.append(
                {
                    "lat": float(lat),
                    "lng": float(lng),
                    "speed": float(point.get("speed") or point.get("gps_speed") or 0),
                    "soc": point.get("soc", 0),
                    "vehicle_status": point.get("vehicle_status", "Unknown"),
                    "last_connected": point.get("last_connected", ""),
                }
            )

    if not df_data:
        return {
            "total_distance": 0.0,
            "average_soc": 0.0,
            "status_summary": {},
            "total_points": 0,
        }

    df = pd.DataFrame(df_data)

    # Reverse to chronological order (oldest first) — API returns newest-first
    df = df.iloc[::-1].reset_index(drop=True)

    vehicle_no = vehicle_data[0].get("vehicle_no", "?") if vehicle_data else "?"
    logger.debug("[TRIP] vehicle=%s  total_raw_points=%d  gps_valid_points=%d",
                 vehicle_no, len(vehicle_data), len(df_data))

    # ---- Distance: odometer first, filtered GPS fallback ----
    odom_dist = _odometer_distance_km(vehicle_data)
    if odom_dist is not None:
        total_distance = odom_dist
        logger.info("[TRIP][%s] distance=%.2f km (SOURCE: odometer)", vehicle_no, total_distance)
    else:
        logger.info("[TRIP][%s] No usable odometer — using filtered GPS segments", vehicle_no)
        distances = compute_filtered_segment_distances(df, lat_col="lat", lon_col="lng", speed_col="speed")
        total_distance = distances.sum()
        logger.info("[TRIP][%s] distance=%.2f km (SOURCE: filtered GPS)", vehicle_no, total_distance)

    # Calculate average SOC
    average_soc = df["soc"].mean()

    # Status summary
    status_counts = df["vehicle_status"].value_counts().to_dict()

    return {
        "total_distance": round(total_distance, 2),
        "average_soc": round(average_soc, 1),
        "status_summary": status_counts,
        "total_points": len(df_data),
    }
