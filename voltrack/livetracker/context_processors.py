# livetracker/context_processors.py
from django.conf import settings
from .vehicle_mapping import get_display_vehicle_number


def environment_variables(request):
    """
    Context processor to inject environment variables into all templates.
    Makes SMARTFASTAPI_DOMAIN and SMARTFASTAPI_ACCESS_KEY available in templates.
    """
    return {
        "SMARTFASTAPI_DOMAIN": settings.SMARTFASTAPI_DOMAIN,
        "SMARTFASTAPI_ACCESS_KEY": settings.SMARTFASTAPI_ACCESS_KEY,
    }


def vehicle_mapping(request):
    """
    Context processor to make vehicle mapping functions available in all templates.
    Provides get_display_vehicle_number function to convert trolley numbers to truck numbers.
    """
    return {
        "get_display_vehicle_number": get_display_vehicle_number,
    }
