"""Reverse geocoding helpers (wrapper around geopy.Nominatim).

This module centralises reverse geocoding so it can be cached or rate-limited
in one place.
"""

import time
from typing import Optional
from geopy.geocoders import Nominatim
from geopy.exc import GeocoderTimedOut, GeocoderServiceError

geolocator = Nominatim(user_agent="fleet_dashboard_app", timeout=10)


def reverse_geocode(lat: float, lng: float, retries: int = 3) -> Optional[str]:
    """Convert latitude/longitude to human-readable address.

    Returns None on failure. Retries transient geocoder errors a few times.
    """
    for attempt in range(retries):
        try:
            location = geolocator.reverse((lat, lng), exactly_one=True)
            if location:
                return location.address
            return None

        except (GeocoderTimedOut, GeocoderServiceError):
            if attempt < retries - 1:
                time.sleep(1)
                continue
            return None
        except Exception:
            return None
    return None
