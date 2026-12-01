import pytest
import duckdb
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from testcontainers.postgres import PostgresContainer

from main import app
from api_auth_service import get_db
from voltrack_job_apis.db_connection import get_telemetry_db
from aws_s3_service import AthenaService

# Setup Postgres Testcontainer
@pytest.fixture(scope="session")
def postgres_container():
    with PostgresContainer("postgres:15-alpine") as postgres:
        engine = create_engine(postgres.get_connection_url())
        
        # Create tables
        with engine.begin() as conn:
            conn.execute(text("""
                CREATE TABLE dashboard_vehicle (
                    registration_number VARCHAR(50) PRIMARY KEY,
                    project_name VARCHAR(100),
                    company_name VARCHAR(100),
                    location VARCHAR(100),
                    depot VARCHAR(100),
                    chassis_number VARCHAR(100),
                    motor_no VARCHAR(100),
                    mac_id VARCHAR(100),
                    vehicle_type VARCHAR(50),
                    vehicle_category VARCHAR(50),
                    seating_capacity INT,
                    length VARCHAR(50),
                    vehicle_registration_date DATE,
                    battery_type VARCHAR(50),
                    battery_capacity VARCHAR(50),
                    updated_date TIMESTAMP,
                    vendor_name VARCHAR(100),
                    specs VARCHAR(255),
                    model_number VARCHAR(100),
                    category VARCHAR(100)
                )
            """))
            conn.execute(text("""
                CREATE TABLE live_alerts (
                    vendor VARCHAR(100),
                    spv VARCHAR(100),
                    registration_number VARCHAR(50),
                    rule VARCHAR(100),
                    triggered_at TIMESTAMP,
                    received_at TIMESTAMP,
                    data JSONB
                )
            """))

            # Insert fake data
            conn.execute(text("""
                INSERT INTO dashboard_vehicle (registration_number, project_name, company_name, vendor_name, vehicle_registration_date)
                VALUES ('MH12AB1234', 'ULTRATECH', 'Ultra', 'intangles', '2026-06-30')
            """))
            conn.execute(text("""
                INSERT INTO live_alerts (registration_number, vendor, spv, rule, triggered_at, received_at, data)
                VALUES ('MH12AB1234', 'intangles', 'ULTRATECH', 'Overspeed', '2026-06-30 10:00:00', '2026-06-30 10:00:00', '{}')
            """))
            
        yield engine

@pytest.fixture(scope="function")
def db_session(postgres_container):
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=postgres_container)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()

# Setup DuckDB for Athena Mock
@pytest.fixture(scope="session")
def duckdb_con():
    # Setup DuckDB memory database
    con = duckdb.connect(database=':memory:')
    
    # Create tables that mimic Athena
    con.execute("""
        CREATE TABLE daily_soh (
            registration_number VARCHAR,
            dt DATE,
            soh DOUBLE,
            spv VARCHAR,
            vendor VARCHAR,
            source VARCHAR,
            odometer DOUBLE,
            health_status VARCHAR,
            distance DOUBLE,
            energy_consumed_kwh_soh DOUBLE,
            efficiency_kwh_per_km_soh DOUBLE,
            energy_idle_kwh DOUBLE,
            energy_moving_kwh DOUBLE
        )
    """)
    con.execute("""
        INSERT INTO daily_soh VALUES ('MH12AB1234', '2026-06-29', 98.5, 'ULTRATECH', 'intangles', 'raw_parsed', 1000.5, 'GOOD', 50.2, 10.5, 0.2, 1.0, 9.5)
    """)

    con.execute("""CREATE TABLE battery_voltage (registration_number VARCHAR, voltage_min DOUBLE, voltage_max DOUBLE, current_min DOUBLE, current_max DOUBLE, a_voltage_min DOUBLE, a_voltage_max DOUBLE, b_voltage_min DOUBLE, b_voltage_max DOUBLE, c_voltage_min DOUBLE, c_voltage_max DOUBLE, a_current_min DOUBLE, a_current_max DOUBLE, b_current_min DOUBLE, b_current_max DOUBLE, c_current_min DOUBLE, c_current_max DOUBLE, a_cell_voltage_minimum DOUBLE, a_cell_voltage_maximum DOUBLE, b_cell_voltage_minimum DOUBLE, b_cell_voltage_maximum DOUBLE, c_cell_voltage_minimum DOUBLE, source VARCHAR, dt DATE, vendor VARCHAR, spv VARCHAR)""")
    con.execute("""INSERT INTO battery_voltage VALUES ('MH12AB1234', 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 'raw_parsed', '2026-06-29', 'intangles', 'ULTRATECH')""")
    con.execute("""CREATE TABLE charging_sessions (registration_number VARCHAR, start_time TIMESTAMP, end_time TIMESTAMP, duration_seconds INT, start_soc DOUBLE, max_soc DOUBLE, end_soc DOUBLE, soc_gain DOUBLE, avg_current DOUBLE, avg_voltage DOUBLE, start_voltage DOUBLE, end_voltage DOUBLE, min_cell_temp DOUBLE, max_cell_temp DOUBLE, energy_charged DOUBLE, distance DOUBLE, avg_power DOUBLE, avg_charging_c_rate DOUBLE, fast_charging BOOLEAN, fully_charged BOOLEAN, end_reason VARCHAR, readings_count INT, merged_sessions_count INT, is_valid_session BOOLEAN, source VARCHAR, dt DATE, vendor VARCHAR, spv VARCHAR)""")
    con.execute("""INSERT INTO charging_sessions VALUES ('MH12AB1234', '2026-06-29 10:00:00', '2026-06-29 10:00:00', 1, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, true, true, 'test', 1, 1, true, 'raw_parsed', '2026-06-29', 'intangles', 'ULTRATECH')""")
    con.execute("""CREATE TABLE bms_stagnant_pack_sessions (registration_number VARCHAR, start_time TIMESTAMP, end_time TIMESTAMP, duration_seconds BIGINT, bms_soc_gain DOUBLE, pack_a_start DOUBLE, pack_a_end DOUBLE, pack_a_gain DOUBLE, pack_a_readings BIGINT, pack_b_start DOUBLE, pack_b_end DOUBLE, pack_b_gain DOUBLE, pack_b_readings BIGINT, pack_c_start DOUBLE, pack_c_end DOUBLE, pack_c_gain DOUBLE, pack_c_readings BIGINT, stagnant_packs VARCHAR, pack_gains_range DOUBLE, high_imbalance VARCHAR, stagnant_pack_duration_seconds BIGINT, dt DATE, vendor VARCHAR, spv VARCHAR)""")
    con.execute("""INSERT INTO bms_stagnant_pack_sessions VALUES ('MH12AB1234', '2026-06-29 10:00:00', '2026-06-29 11:00:00', 3600, 5.0, 20.0, 21.0, 1.0, 10, 30.0, 31.0, 1.0, 10, 40.0, 41.0, 1.0, 10, 'A', 0.0, 'false', 1800, '2026-06-29', 'intangles', 'ULTRATECH')""")
    con.execute("""CREATE TABLE high_temperature (registration_number VARCHAR, max_temperature DOUBLE, min_temperature DOUBLE, max_temp_time TIMESTAMP, source VARCHAR, dt DATE, vendor VARCHAR, spv VARCHAR)""")
    con.execute("""INSERT INTO high_temperature VALUES ('MH12AB1234', 1.0, 1.0, '2026-06-29 10:00:00', 'raw_parsed', '2026-06-29', 'intangles', 'ULTRATECH')""")
    con.execute("""CREATE TABLE low_soc_sessions (registration_number VARCHAR, start_time TIMESTAMP, end_time TIMESTAMP, lowest_soc_time TIMESTAMP, start_soc DOUBLE, min_soc DOUBLE, duration DOUBLE, readings_count INT, charging_status VARCHAR, source VARCHAR, dt DATE, vendor VARCHAR, spv VARCHAR)""")
    con.execute("""INSERT INTO low_soc_sessions VALUES ('MH12AB1234', '2026-06-29 10:00:00', '2026-06-29 10:00:00', '2026-06-29 10:00:00', 1.0, 1.0, 1.0, 1, 'test', 'raw_parsed', '2026-06-29', 'intangles', 'ULTRATECH')""")
    con.execute("""CREATE TABLE motor_temperature (registration_number VARCHAR, timestamp TIMESTAMP, max_motor_temperature DOUBLE, motor_torque DOUBLE, motor_power DOUBLE, source VARCHAR, traction_motor_coolant_temperature DOUBLE, dt DATE, vendor VARCHAR, spv VARCHAR)""")
    con.execute("""INSERT INTO motor_temperature VALUES ('MH12AB1234', '2026-06-29 10:00:00', 1.0, 1.0, 1.0, 'raw_parsed', 1.0, '2026-06-29', 'intangles', 'ULTRATECH')""")
    con.execute("""CREATE TABLE pack_voltage_differential (registration_number VARCHAR, max_imbalance_pack VARCHAR, diff_time TIMESTAMP, pack_a_voltage DOUBLE, pack_b_voltage DOUBLE, pack_c_voltage DOUBLE, max_voltage DOUBLE, min_voltage DOUBLE, voltage_pack_diff DOUBLE, status VARCHAR, source VARCHAR, imbalance_longest_session_min DOUBLE, imbalance_longest_session_start TIMESTAMP, imbalance_longest_session_end TIMESTAMP, imbalance_longest_session_status VARCHAR, dt DATE, vendor VARCHAR, spv VARCHAR)""")
    con.execute("""INSERT INTO pack_voltage_differential VALUES ('MH12AB1234', 'test', '2026-06-29 10:00:00', 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 'test', 'raw_parsed', 1.0, '2026-06-29 10:00:00', '2026-06-29 10:01:00', 'test', '2026-06-29', 'intangles', 'ULTRATECH')""")
    con.execute("""CREATE TABLE soc_differential (registration_number VARCHAR, max_imbalance_pack VARCHAR, diff_time TIMESTAMP, pack_a_soc DOUBLE, pack_b_soc DOUBLE, pack_c_soc DOUBLE, max_soc DOUBLE, min_soc DOUBLE, soc_pack_diff DOUBLE, status VARCHAR, source VARCHAR, imbalance_duration_min DOUBLE, imbalance_longest_session_min DOUBLE, imbalance_longest_session_start TIMESTAMP, imbalance_longest_session_end TIMESTAMP, imbalance_longest_session_status VARCHAR, dt DATE, vendor VARCHAR, spv VARCHAR)""")
    con.execute("""INSERT INTO soc_differential VALUES ('MH12AB1234', 'test', '2026-06-29 10:00:00', 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 'test', 'raw_parsed', 1.0, 1.0, '2026-06-29 10:00:00', '2026-06-29 10:01:00', 'test', '2026-06-29', 'intangles', 'ULTRATECH')""")
    con.execute("""CREATE TABLE soc_discharge (registration_number VARCHAR, dt DATE, total_discharge_pct DOUBLE, first_soc DOUBLE, last_soc DOUBLE, avg_soc DOUBLE, distance_km DOUBLE, distance_source VARCHAR, energy_consumed_kwh DOUBLE, efficiency_kwh_per_km DOUBLE, soc_efficiency_pct_per_km DOUBLE, energy_consumed_kwh_soh DOUBLE, efficiency_kwh_per_km_soh DOUBLE, energy_idle_kwh DOUBLE, energy_moving_kwh DOUBLE, start_time_ist TIMESTAMP, end_time_ist TIMESTAMP, battery_capacity_kwh DOUBLE, vendor VARCHAR, spv VARCHAR, source VARCHAR)""")
    con.execute("""INSERT INTO soc_discharge VALUES ('MH12AB1234', '2026-06-29', 1.0, 1.0, 1.0, 1.0, 1.0, 'test', 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, '2026-06-29 10:00:00', '2026-06-29 10:00:00', 1.0, 'intangles', 'ULTRATECH', 'raw_parsed')""")
    con.execute("""CREATE TABLE soc_jump_drop (registration_number VARCHAR, event_type VARCHAR, soc_before DOUBLE, soc_after DOUBLE, soc_change DOUBLE, rate_per_minute DOUBLE, time_before TIMESTAMP, time_after TIMESTAMP, gps_time_before TIMESTAMP, gps_time_after TIMESTAMP, time_delta_seconds DOUBLE, charging_status VARCHAR, source VARCHAR, dt DATE, vendor VARCHAR, spv VARCHAR)""")
    con.execute("""INSERT INTO soc_jump_drop VALUES ('MH12AB1234', 'test', 1.0, 1.0, 1.0, 1.0, '2026-06-29 10:00:00', '2026-06-29 10:00:00', '2026-06-29 10:00:00', '2026-06-29 10:00:00', 1.0, 'test', 'raw_parsed', '2026-06-29', 'intangles', 'ULTRATECH')""")
    con.execute("""CREATE TABLE speed_violations_summary (registration_number VARCHAR, start_time TIMESTAMP, end_time TIMESTAMP, duration DOUBLE, start_speed DOUBLE, max_speed DOUBLE, max_speed_time TIMESTAMP, latitude DOUBLE, longitude DOUBLE, gps_time TIMESTAMP, readings_count INT, speed_threshold DOUBLE, source VARCHAR, dt DATE, vendor VARCHAR, spv VARCHAR)""")
    con.execute("""INSERT INTO speed_violations_summary VALUES ('MH12AB1234', '2026-06-29 10:00:00', '2026-06-29 10:00:00', 1.0, 1.0, 1.0, '2026-06-29 10:00:00', 1.0, 1.0, '2026-06-29 10:00:00', 1, 1.0, 'raw_parsed', '2026-06-29', 'intangles', 'ULTRATECH')""")
    con.execute("""CREATE TABLE temperature_differential (registration_number VARCHAR, pack_a_highest_temp DOUBLE, pack_a_lowest_temp DOUBLE, pack_a_diff DOUBLE, pack_a_diff_time TIMESTAMP, pack_b_highest_temp DOUBLE, pack_b_lowest_temp DOUBLE, pack_b_diff DOUBLE, pack_b_diff_time TIMESTAMP, pack_c_highest_temp DOUBLE, pack_c_lowest_temp DOUBLE, pack_c_diff DOUBLE, pack_c_diff_time TIMESTAMP, source VARCHAR, high_diff_count INT, dt DATE, vendor VARCHAR, spv VARCHAR)""")
    con.execute("""INSERT INTO temperature_differential VALUES ('MH12AB1234', 1.0, 1.0, 1.0, '2026-06-29 10:00:00', 1.0, 1.0, 1.0, '2026-06-29 10:00:00', 1.0, 1.0, 1.0, '2026-06-29 10:00:00', 'raw_parsed', 1, '2026-06-29', 'intangles', 'ULTRATECH')""")
    con.execute("""CREATE TABLE voltage_differential (registration_number VARCHAR, max_imbalance_pack VARCHAR, diff_time TIMESTAMP, pack_a_max_cell_volt DOUBLE, pack_a_min_cell_volt DOUBLE, pack_a_diff DOUBLE, pack_a_diff_time TIMESTAMP, pack_b_max_cell_volt DOUBLE, pack_b_min_cell_volt DOUBLE, pack_b_diff DOUBLE, pack_b_diff_time TIMESTAMP, pack_c_max_cell_volt DOUBLE, pack_c_min_cell_volt DOUBLE, pack_c_diff DOUBLE, pack_c_diff_time TIMESTAMP, high_diff_count INT, high_diff_duration_min DOUBLE, high_diff_longest_session_min DOUBLE, high_diff_longest_session_start TIMESTAMP, high_diff_longest_session_end TIMESTAMP, high_diff_longest_session_status VARCHAR, source VARCHAR, dt DATE, vendor VARCHAR, spv VARCHAR)""")
    con.execute("""INSERT INTO voltage_differential VALUES ('MH12AB1234', 'test', '2026-06-29 10:00:00', 1.0, 1.0, 1.0, '2026-06-29 10:00:00', 1.0, 1.0, 1.0, '2026-06-29 10:00:00', 1.0, 1.0, 1.0, '2026-06-29 10:00:00', 1, 1.0, 1.0, '2026-06-29 10:00:00', '2026-06-29 10:01:00', 'test', 'raw_parsed', '2026-06-29', 'intangles', 'ULTRATECH')""")

    con.execute("""CREATE TABLE daily_distance (registration_number VARCHAR, haversine_distance_km DOUBLE, odometer_distance_km DOUBLE, distance_km DOUBLE, distance_source VARCHAR, start_odometer DOUBLE, end_odometer DOUBLE, dt DATE, vendor VARCHAR, spv VARCHAR)""")
    con.execute("""INSERT INTO daily_distance VALUES ('MH12AB1234', 1.0, 1.0, 1.0, 'test', 1.0, 1.0, '2026-06-29', 'intangles', 'ULTRATECH')""")
    
    yield con

class MockAthenaService:
    def __init__(self, duckdb_con):
        self.duckdb_con = duckdb_con

    def execute_query(self, query: str):
        # Transpile basic differences if necessary, but DuckDB is largely compatible
        # For our basic SELECTs, it should run directly.
        try:
            # duckdb returns list of tuples by default, we convert to list of dicts to mimic Athena service
            query = query.replace('voltrack_jobs.', '')
            query = query.replace('"voltrack_jobs".', '')
            query = query.replace('voltrack_silver.', '')
            query = query.replace('"voltrack_silver".', '')
            result = self.duckdb_con.execute(query).fetchall()
            columns = [desc[0] for desc in self.duckdb_con.description]
            
            # Athena returns everything as strings
            stringified_result = []
            for row in result:
                stringified_row = {}
                for col_idx, col_name in enumerate(columns):
                    val = row[col_idx]
                    stringified_row[col_name] = str(val) if val is not None else None
                stringified_result.append(stringified_row)
            return stringified_result
        except Exception as e:
            print(f"DuckDB Query Error: {e}")
            raise e

@pytest.fixture(scope="function")
def client(db_session, duckdb_con, monkeypatch):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_telemetry_db] = override_get_db
    
    # Mock Auth Middleware (Already done globally but let's make sure it's here too)
    async def mock_dispatch(self, request, call_next):
        request.state.user = {"sub": "123", "email": "test@example.com"}
        return await call_next(request)
    
    from api_auth_service import AuthMiddleware
    monkeypatch.setattr(AuthMiddleware, "dispatch", mock_dispatch)
    
    # Mock Athena Service completely
    mock_athena = MockAthenaService(duckdb_con)
    monkeypatch.setattr("aws_s3_service.AthenaService.execute_query", mock_athena.execute_query)
    
    with TestClient(app) as test_client:
        yield test_client
    
    app.dependency_overrides.clear()
