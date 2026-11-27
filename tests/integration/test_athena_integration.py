import pytest

# Common parameter combinations to test for most analytics endpoints
COMMON_COMBINATIONS = [
    "?registration_number=MH12AB1234",
    "?spv=ULTRATECH",
    "?vendor=intangles",
    "?spv=ULTRATECH&vendor=intangles",
    "?start_date=2026-06-01&end_date=2026-06-30",
    "?registration_number=MH12AB1234&spv=ULTRATECH&vendor=intangles&start_date=2026-06-01&end_date=2026-06-30",
]

# For motor-temperature, source validation requires vendor
MOTOR_TEMP_COMBINATIONS = COMMON_COMBINATIONS + [
    "?vendor=intangles&source=mcu",
    "?registration_number=MH12AB1234&vendor=intangles&spv=ULTRATECH&source=mcu_raw_parsed"
]

def run_combinations(client, base_url, combinations=COMMON_COMBINATIONS):
    for combo in combinations:
        response = client.get(f"{base_url}{combo}")
        assert response.status_code == 200, f"Failed for URL: {base_url}{combo} - Response: {response.text}"
        # We don't assert length == 1 for all because some combinations might return 0 based on mock data filtering,
        # but the query MUST execute successfully (status 200).
        assert "data" in response.json()

def test_battery_voltage_integration(client):
    run_combinations(client, "/api/v1/analytics/battery-voltage")

def test_charging_sessions_integration(client):
    run_combinations(client, "/api/v1/analytics/charging-sessions")

def test_bms_stagnant_pack_sessions_integration(client):
    run_combinations(client, "/api/v1/analytics/bms-stagnant-pack-sessions")

def test_high_temperature_integration(client):
    run_combinations(client, "/api/v1/analytics/high-temperature")

def test_low_soc_sessions_integration(client):
    run_combinations(client, "/api/v1/analytics/low-soc-sessions")

def test_motor_temperature_integration(client):
    run_combinations(client, "/api/v1/analytics/motor-temperature", MOTOR_TEMP_COMBINATIONS)

def test_pack_voltage_differential_integration(client):
    run_combinations(client, "/api/v1/analytics/pack-voltage-imbalance")

def test_soc_differential_integration(client):
    run_combinations(client, "/api/v1/analytics/soc-imbalance")

def test_soc_discharge_integration(client):
    run_combinations(client, "/api/v1/analytics/soc-discharge")

def test_soc_jump_drop_integration(client):
    # event_type is a valid filter here
    combos = COMMON_COMBINATIONS + ["?event_type=JUMP", "?event_type=DROP&registration_number=MH12AB1234"]
    run_combinations(client, "/api/v1/analytics/soc-jump-drop", combos)

def test_speed_violations_summary_integration(client):
    run_combinations(client, "/api/v1/analytics/speed-violations")

def test_temperature_differential_integration(client):
    run_combinations(client, "/api/v1/analytics/temperature-differential")

def test_voltage_differential_integration(client):
    run_combinations(client, "/api/v1/analytics/voltage-differential")

def test_daily_bms_charging_session_integration(client):
    run_combinations(client, "/api/v1/analytics/daily-distance-baseline")
