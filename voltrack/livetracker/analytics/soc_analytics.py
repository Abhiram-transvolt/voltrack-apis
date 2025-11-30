"""
SOC (State of Charge) Analytics Module
Contains all battery/SOC related calculations and analytics.
"""

import numpy as np
import pandas as pd
from typing import Dict, List, Any, Optional


# Constants for SOC calculations
EPSILON_SOC_STEP = 0.5  # Minimum SOC drop to consider as discharge (0.5%)


def compute_soc_discharge_from_series(
    s: pd.Series, epsilon: float = EPSILON_SOC_STEP
) -> float:
    """
    Compute the total State of Charge (SOC) discharge from a pandas Series
    of SOC values. It sums up all downward changes in SOC that are greater
     than a specified epsilon.

    Args:
        s: A pandas Series containing SOC values, typically for a single
           vehicle and day, sorted by time.
        epsilon: The minimum percentage drop in SOC to consider as discharge
                 in a single step. Smaller drops are ignored to filter noise.
                 Defaults to EPSILON_SOC_STEP (0.5%).

    Returns:
        The total SOC discharge in percentage points as a float. Returns np.nan
        if the input Series is empty or has only one data point after dropping NaNs.
    """
    # Drop NaN values and reset index to ensure contiguous access for iteration.
    s = s.dropna().astype(float).reset_index(drop=True)
    # If there are 1 or fewer valid SOC points, discharge cannot be calculated.
    if len(s) <= 1:
        return np.nan
    # Calculate the difference between consecutive SOC values (previous - current).
    drops = [s.iloc[i] - s.iloc[i + 1] for i in range(len(s) - 1)]
    # Sum only the positive drops (discharge) that are greater than epsilon.
    total_drop = sum(d for d in drops if d > epsilon)
    return float(total_drop)


def calculate_soc_analytics(vehicle_data: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Calculate comprehensive SOC (State of Charge) analytics from vehicle data.

    Args:
        vehicle_data: List of vehicle data points with SOC information
                     (in descending order - newest first, as received from API)

    Returns:
        Dictionary containing detailed SOC analytics
    """
    if not vehicle_data:
        return {
            "current_soc": 0,
            "starting_soc": 0,
            "start_soc": 0,
            "end_soc": 0,
            "soc_change": 0,
            "soc_change_type": "No Data",
            "avg_soc": 0,
            "min_soc": 0,
            "max_soc": 0,
            "total_discharge": 0,
            "discharge_events": 0,
            "charge_events": 0,
            "soc_stability": "Unknown",
        }

    # Extract SOC values in CHRONOLOGICAL ORDER (oldest to newest)
    # API gives us data in descending order, so we reverse it for proper analysis
    soc_values = []
    for point in reversed(vehicle_data):  # REVERSE to get chronological order
        soc = point.get("soc")
        if soc is not None and isinstance(soc, (int, float)) and soc >= 0:
            soc_values.append(soc)

    if not soc_values:
        return {
            "current_soc": 0,
            "starting_soc": 0,
            "start_soc": 0,
            "end_soc": 0,
            "soc_change": 0,
            "soc_change_type": "No Data",
            "avg_soc": 0,
            "min_soc": 0,
            "max_soc": 0,
            "total_discharge": 0,
            "discharge_events": 0,
            "charge_events": 0,
            "soc_stability": "No Valid Data",
        }

    # Convert to pandas Series for advanced calculations (already in chronological order)
    soc_series = pd.Series(soc_values)

    # Basic SOC metrics - now in CHRONOLOGICAL order
    # vehicle_data[0] = newest (END of trip)
    # vehicle_data[-1] = oldest (START of trip)
    start_soc = vehicle_data[-1].get("soc", 0)  # Trip START (oldest point)
    end_soc = vehicle_data[0].get("soc", 0)  # Trip END (newest point)
    current_soc = end_soc  # Current SOC is the most recent value
    starting_soc = start_soc  # Starting SOC is the oldest value

    # Calculate change from START to END
    soc_change = end_soc - start_soc

    # Determine change type
    if soc_change > 1:  # More than 1% increase
        change_type = "Charged"
    elif soc_change < -1:  # More than 1% decrease
        change_type = "Discharged"
    else:
        change_type = "Stable"

    # Statistical metrics
    avg_soc = soc_series.mean()
    min_soc = soc_series.min()
    max_soc = soc_series.max()

    # Advanced discharge calculation using the specialized function
    # soc_series is already in chronological order (oldest to newest)
    total_discharge = compute_soc_discharge_from_series(soc_series)
    if pd.isna(total_discharge):
        total_discharge = 0

    # Count discharge and charge events
    discharge_events = 0
    charge_events = 0

    for i in range(1, len(soc_values)):
        diff = soc_values[i - 1] - soc_values[i]  # Previous - Current
        if diff > EPSILON_SOC_STEP:  # Discharge event
            discharge_events += 1
        elif diff < -EPSILON_SOC_STEP:  # Charge event (negative discharge)
            charge_events += 1

    # Determine SOC stability
    soc_range = max_soc - min_soc
    if soc_range <= 5:
        stability = "Very Stable"
    elif soc_range <= 15:
        stability = "Stable"
    elif soc_range <= 30:
        stability = "Moderate"
    else:
        stability = "Variable"

    return {
        "current_soc": current_soc,
        "starting_soc": starting_soc,
        "start_soc": start_soc,  # Trip START SOC
        "end_soc": end_soc,  # Trip END SOC
        "soc_change": abs(soc_change),
        "soc_change_type": change_type,
        "avg_soc": round(avg_soc, 1),
        "min_soc": min_soc,
        "max_soc": max_soc,
        "total_discharge": round(total_discharge, 2),
        "discharge_events": discharge_events,
        "charge_events": charge_events,
        "soc_stability": stability,
        "soc_range": round(soc_range, 1) if "soc_range" in locals() else 0,
    }


def get_soc_insights(soc_analytics: Dict[str, Any]) -> List[str]:
    """
    Generate human-readable insights from SOC analytics.

    Args:
        soc_analytics: SOC analytics dictionary from calculate_soc_analytics()

    Returns:
        List of insight strings
    """
    insights = []

    # Battery level insights
    current_soc = soc_analytics.get("current_soc", 0)
    if current_soc < 20:
        insights.append("⚠️ Low battery - needs charging soon")
    elif current_soc < 50:
        insights.append("🔋 Moderate battery level")
    else:
        insights.append("✅ Good battery level")

    # Discharge insights
    total_discharge = soc_analytics.get("total_discharge", 0)
    if total_discharge > 20:
        insights.append(
            f"🔋 High energy consumption: {total_discharge:.1f}% discharged"
        )
    elif total_discharge > 10:
        insights.append(f"⚡ Moderate energy use: {total_discharge:.1f}% discharged")
    elif total_discharge > 0:
        insights.append(f"💚 Light energy use: {total_discharge:.1f}% discharged")

    # Charging insights
    charge_events = soc_analytics.get("charge_events", 0)
    if charge_events > 0:
        insights.append(f"🔌 {charge_events} charging session(s) detected")

    # Stability insights
    stability = soc_analytics.get("soc_stability", "Unknown")
    if stability == "Very Stable":
        insights.append("📊 Very consistent battery usage")
    elif stability == "Variable":
        insights.append("📈 Variable battery usage pattern")

    return insights


def format_soc_summary(soc_analytics: Dict[str, Any]) -> str:
    """
    Create a formatted summary string of SOC analytics.

    Args:
        soc_analytics: SOC analytics dictionary

    Returns:
        Formatted summary string
    """
    current = soc_analytics.get("current_soc", 0)
    change_type = soc_analytics.get("soc_change_type", "Unknown")
    total_discharge = soc_analytics.get("total_discharge", 0)

    if change_type == "Charged":
        return f"Battery at {current}% (+{soc_analytics.get('soc_change', 0)}% charged)"
    elif change_type == "Discharged":
        return f"Battery at {current}% (-{total_discharge:.1f}% used)"
    else:
        return f"Battery at {current}% (stable)"
