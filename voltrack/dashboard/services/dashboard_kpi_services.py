import requests
from django.conf import settings
from django.core.cache import cache
import logging
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed

logger = logging.getLogger(__name__)

TOKEN = settings.VOLTRACK_API_TOKEN


# ----------------------------------------
# 1. PER PROJECT KPI (FIXED)
# ----------------------------------------
def fetch_high_temperature_kpi(**params):
    """
    Returns:
        {
            'max_temperature': float,
            'average_temperature': float,
            'sum_temperature': float,
            'count': int
        }
    """

    try:
        cache_key = "high_temp_kpi:" + "|".join(
            f"{k}={params[k]}" for k in sorted(params)
        )
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        headers = {
            'x-api-key': TOKEN,
            'Content-Type': 'application/json'
        }

        response = requests.get(
            f"{settings.VOLTRACK_API_BASE_URL}/analytics/high-temperature",
            headers=headers,
            params=params,
            timeout=30
        )
        response.raise_for_status()

        api_response = response.json()

        data = api_response.get('data', []) if isinstance(api_response, dict) else api_response

        max_temps = []

        for record in data:
            if isinstance(record, dict):
                val = record.get('max_temperature')
                if val is not None:
                    try:
                        max_temps.append(float(val))
                    except (ValueError, TypeError):
                        continue

        if not max_temps:
            return {
                "max_temperature": 0,
                "average_temperature": 0,
                "sum_temperature": 0,
                "count": 0
            }

        total_sum = sum(max_temps)
        count = len(max_temps)

        result = {
            "max_temperature": round(max(max_temps), 2),
            "average_temperature": round(total_sum / count, 2),
            "sum_temperature": total_sum,  
            "count": count                 
        }

        cache.set(cache_key, result, 300)
        return result

    except requests.exceptions.RequestException as e:
        logger.error(f"Error fetching high temperature data: {str(e)}")
        return None
    except Exception as e:
        logger.error(f"Unexpected error: {str(e)}")
        return None


# ----------------------------------------
# 2. FLEET LEVEL KPI 
# ----------------------------------------
def fetch_fleet_average_temperature(projects: list, start_date: str = None, end_date: str = None):
    """
    Returns:
        {
            'fleet_average_temperature': float,
            'fleet_max_temperature': float,
            'project_temperatures': {...},
            'date': str
        }
    """

    try:
        # Default to yesterday
        if not start_date or not end_date:
            yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')
            start_date = start_date or yesterday
            end_date = end_date or yesterday

        project_temps = {}

        # 🔥 GLOBAL aggregation (correct way)
        total_sum = 0
        total_count = 0
        all_max_temps = []

        max_workers = min(len(projects), 4) or 1
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_map = {
                executor.submit(
                    fetch_high_temperature_kpi,
                    spv=project,
                    start_date=start_date,
                    end_date=end_date
                ): project
                for project in projects
            }

            for future in as_completed(future_map):
                project = future_map[future]
                try:
                    temp_data = future.result()
                except Exception:
                    temp_data = None

                if temp_data:
                    project_temps[project] = {
                        "max": temp_data["max_temperature"],
                        "avg": temp_data["average_temperature"]
                    }

                    total_sum += temp_data["sum_temperature"]
                    total_count += temp_data["count"]

                    if temp_data["max_temperature"] > 0:
                        all_max_temps.append(temp_data["max_temperature"])
                else:
                    project_temps[project] = {"max": 0, "avg": 0}


        fleet_avg = round(total_sum / total_count, 2) if total_count else 0
        fleet_max = round(max(all_max_temps), 2) if all_max_temps else 0

        return {
            "fleet_average_temperature": fleet_avg,
            "fleet_max_temperature": fleet_max,
            "project_temperatures": project_temps,
            "date": end_date
        }

    except Exception as e:
        logger.error(f"Unexpected error in fleet calculation: {str(e)}")
        return None