import requests
from django.conf import settings


def fetch_alerts(vendor, page=1, vehicle_number=None):
    """
    Fetch alerts from webhook with pagination.
    
    Args:
        vendor: Vendor name (e.g., "INTANGLES")
        page: Page number (default: 1)
        vehicle_number: Optional vehicle number filter (default: None)
        
    Returns:
        dict: {
            "success": bool,
            "results": list,  # Alert objects
            "count": int,  # Total count
            "next": str,  # Next page URL
            "previous": str,  # Previous page URL
            "error": str
        }
    """
    try:
        params = {"vendor": vendor, "page": page}
        if vehicle_number:
            params["vehicle_number"] = vehicle_number
            
        response = requests.get(
            f"{settings.WEBHOOK_URL_ALERT}/events",
            params=params,
            headers={"Authorization": f"Bearer {settings.WEBHOOK_API_KEY}"},
            timeout=30
        )
        response.raise_for_status()
        data = response.json()
        
        return {
            "success": True,
            "results": data.get("results", []),
            "count": data.get("count", 0),
            "next": data.get("next"),
            "previous": data.get("previous")
        }
    except Exception as e:
        return {"success": False, "results": [], "error": str(e)}
