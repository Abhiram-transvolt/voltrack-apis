"""
Data sources module for flexible API integration.

Provides adapters and managers for different data source backends:
- TWINS API (new primary source)
- SmartFastAPI (legacy, can be used as fallback)
- Telemetry API (historical data source)
"""

try:
    from .livetracker.data_sources.twins_adapter import TwinsAPIAdapter
    from .livetracker.data_sources.telemetry_adapter import TelemetryAPIAdapter
    from .livetracker.data_sources.data_source_manager import DataSourceManager, get_all_vehicles, get_vehicle_data
    
    __all__ = [
        'TwinsAPIAdapter',
        'TelemetryAPIAdapter',
        'DataSourceManager',
        'get_all_vehicles',
        'get_vehicle_data',
    ]
except ImportError:
    # If data sources not available, define empty placeholders
    __all__ = []

