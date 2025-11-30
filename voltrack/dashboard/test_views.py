from django.shortcuts import render
from django.http import JsonResponse
from django.conf import settings
import msal


def test_microsoft_config(request):
    """Test Microsoft configuration without starting OAuth flow"""
    config_status = {
        "client_id_set": bool(
            settings.MICROSOFT_CLIENT_ID
            and settings.MICROSOFT_CLIENT_ID != "your-microsoft-app-client-id"
        ),
        "client_secret_set": bool(
            settings.MICROSOFT_CLIENT_SECRET
            and settings.MICROSOFT_CLIENT_SECRET != "your-microsoft-app-client-secret"
        ),
        "tenant_id_set": bool(
            settings.MICROSOFT_TENANT_ID
            and settings.MICROSOFT_TENANT_ID != "<YOUR_TENANT_ID>"
        ),
        "authority_url": settings.MICROSOFT_AUTHORITY,
        "redirect_uri": settings.MICROSOFT_REDIRECT_URI,
    }

    # Test MSAL app creation
    try:
        app = msal.ConfidentialClientApplication(
            settings.MICROSOFT_CLIENT_ID,
            authority=settings.MICROSOFT_AUTHORITY,
            client_credential=settings.MICROSOFT_CLIENT_SECRET,
        )
        config_status["msal_app_created"] = True
        config_status["error"] = None
    except Exception as e:
        config_status["msal_app_created"] = False
        config_status["error"] = str(e)

    return JsonResponse(config_status, indent=2)
