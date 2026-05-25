import re
import requests
from django.conf import settings
import logging
from collections import Counter

logger = logging.getLogger(__name__)

BASE_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/analytics/soc-jump-drop"
TOKEN = settings.VOLTRACK_API_TOKEN


def fetch_soc_jumps_and_drops(**params):
    """
    Fetch SOC jumps and drops data from the base API.
    
    Args:
        **params: Query parameters to pass to the API (e.g., project, vehicle_search, etc.)
    
    Returns:
        dict: Response data from the API, or None if request fails
    
    Example:
        response = fetch_soc_jumps_and_drops(project='MBMT', vehicle_search='MH18BZ3028')
    """
    try:
        headers = {
            'x-api-key': TOKEN,
            'Content-Type': 'application/json'
        }
        
        response = requests.get(
            BASE_API_URL,
            headers=headers,
            params=params,
            timeout=30
        )
        response.raise_for_status()
        
        return response.json()
    
    except requests.exceptions.RequestException as e:
        logger.error(f"Error fetching SOC jumps and drops data: {str(e)}")
        return None
    except Exception as e:
        logger.error(f"Unexpected error in fetch_soc_jumps_and_drops: {str(e)}")
        return None


def process_soc_data(api_response):
    """
    Process SOC jumps and drops API response for template rendering.
    
    Args:
        api_response (dict): Response from fetch_soc_jumps_and_drops() API
    
    Returns:
        dict: Processed data containing:
            - events: List of events with unnecessary columns removed
            - event_counts: Dictionary with counts of 'jump' and 'drop' events
            - total_events: Total number of events
            - summary: Summary statistics by event type
    
    Example:
        api_response = fetch_soc_jumps_and_drops(project='MBMT')
        processed = process_soc_data(api_response)
    """
    if not api_response or 'data' not in api_response:
        return {
            'events': [],
            'event_counts': {'jump': 0, 'drop': 0},
            'total_events': 0,
            'summary': {}
        }
    
    events = api_response.get('data', [])
    
    # Columns to remove (keep time_before, time_after, time_delta_seconds for display)
    columns_to_remove = {'vendor', 'source', 'gps_time_before', 'gps_time_after'}
    
    # Process events - remove unnecessary columns but keep time-related columns
    # Kept columns include: time_before, time_after, time_delta_seconds
    processed_events = []
    for event in events:
        cleaned_event = {k: v for k, v in event.items() if k not in columns_to_remove}

        # Remove milliseconds from ISO timestamp strings for display
        for time_key in ('time_before', 'time_after'):
            time_value = cleaned_event.get(time_key)
            if isinstance(time_value, str):
                cleaned_event[time_key] = re.sub(r'\.(\d+)(?=(?:Z|[+-]|$))', '', time_value)

        processed_events.append(cleaned_event)
    
    # Count event types
    event_types = [event.get('event_type', 'unknown') for event in events]
    event_counts = Counter(event_types)
    
    # Convert Counter to regular dict for template
    event_counts_dict = {
        'jump': event_counts.get('jump', 0),
        'drop': event_counts.get('drop', 0),
        'total': len(events)
    }
    
    # Calculate summary statistics
    summary = {
        'total_events': len(events),
        'jump_count': event_counts_dict['jump'],
        'drop_count': event_counts_dict['drop'],
        'jump_percentage': round((event_counts_dict['jump'] / len(events) * 100), 2) if len(events) > 0 else 0,
        'drop_percentage': round((event_counts_dict['drop'] / len(events) * 100), 2) if len(events) > 0 else 0
    }

    print(f"Processed {len(events)} events: {event_counts_dict['jump']} jumps, {event_counts_dict['drop']} drops")
    
    return {
        'events': processed_events,
        'event_counts': event_counts_dict,
        'total_events': len(events),
        'summary': summary
    }

