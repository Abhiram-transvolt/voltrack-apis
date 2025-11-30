# livetracker/context_processors.py
from django.conf import settings


def environment_variables(request):
    """
    Context processor to inject environment variables into all templates.
    Makes SMARTFASTAPI_DOMAIN available in templates as {{ SMARTFASTAPI_DOMAIN }}
    """
    return {
        "SMARTFASTAPI_DOMAIN": settings.SMARTFASTAPI_DOMAIN,
    }
