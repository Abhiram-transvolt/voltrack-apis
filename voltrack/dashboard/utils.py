from django.contrib.gis.geoip2 import GeoIP2
from django.conf import settings

def get_location(ip):
    try:
        g = GeoIP2(path=settings.GEOIP_PATH)
        data = g.city(ip)

        return {
            "country": data.get("country_name"),
            "city": data.get("city"),
            "latitude": data.get("latitude"),
            "longitude": data.get("longitude"),
        }
    except Exception as e:
        # print("GeoIP ERROR:", e) 
        return None