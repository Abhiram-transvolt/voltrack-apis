"""
Athena BMS Service
==================
Wrapper service for querying BMS (Battery Management System) data from AWS Athena.

Queries unified.bms table for SOC, voltage, and current data.

Configuration via environment variables:
    AWS_ACCESS_KEY_ID: AWS IAM access key
    AWS_SECRET_ACCESS_KEY: AWS IAM secret key
    AWS_REGION: AWS region (default: ap-south-1)
    ATHENA_DATABASE: Athena database name (default: unified)
    ATHENA_OUTPUT_LOCATION: S3 bucket for query output
"""

import logging
import re
import boto3
import time
import os
import pandas as pd
from typing import Optional
from datetime import datetime, date

# logger = logging.getLogger(__name__)


class AthenaBMSService:
    """Service for querying BMS data from AWS Athena."""
    
    # AWS Configuration from environment variables
    AWS_ACCESS_KEY_ID = os.environ.get('AWS_ATHENA_ACCESS_KEY_ID')
    AWS_SECRET_ACCESS_KEY = os.environ.get('AWS_ATHENA_SECRET_ACCESS_KEY')
    AWS_REGION = os.environ.get('AWS_ATHENA_REGION')
    ATHENA_DATABASE = os.environ.get('ATHENA_DATABASE')
    ATHENA_OUTPUT_LOCATION = os.environ.get('ATHENA_OUTPUT_LOCATION')
    
    def __init__(self):
        """Initialize Athena client.
        
        Raises:
            ValueError: If required AWS credentials are not configured
            Exception: If boto3 client initialization fails
        """
        # Validate required credentials
        if not self.AWS_ACCESS_KEY_ID:
            raise ValueError("AWS_ACCESS_KEY_ID environment variable is not set")
        if not self.AWS_SECRET_ACCESS_KEY:
            raise ValueError("AWS_SECRET_ACCESS_KEY environment variable is not set")
        if not self.ATHENA_OUTPUT_LOCATION:
            raise ValueError("ATHENA_OUTPUT_LOCATION environment variable is not set")
        
        try:
            self.client = boto3.client(
                'athena',
                aws_access_key_id=self.AWS_ACCESS_KEY_ID,
                aws_secret_access_key=self.AWS_SECRET_ACCESS_KEY,
                region_name=self.AWS_REGION
            )
            # logger.info(f"Athena client initialized successfully (region: {self.AWS_REGION}, database: {self.ATHENA_DATABASE})")
        except Exception as e:
            # logger.error(f"Failed to initialize Athena client: {e}")
            raise
    
    def execute_query(self, query: str, max_wait_seconds: int = 300) -> str:
        """
        Execute an Athena query and return the query execution ID.
        
        Args:
            query: SQL query string
            max_wait_seconds: Maximum time to wait for query completion
            
        Returns:
            Query execution ID
            
        Raises:
            Exception: If query fails or times out
        """
        try:
            response = self.client.start_query_execution(
                QueryString=query,
                QueryExecutionContext={'Database': self.ATHENA_DATABASE},
                ResultConfiguration={'OutputLocation': self.ATHENA_OUTPUT_LOCATION}
            )
            
            query_execution_id = response['QueryExecutionId']
            # logger.info(f"Query execution started: {query_execution_id}")
            
            # Wait for query to complete
            state = 'RUNNING'
            start_time = time.time()
            
            while state in ['RUNNING', 'QUEUED']:
                if max_wait_seconds > 0 and (time.time() - start_time) > max_wait_seconds:
                    raise TimeoutError(f"Query timed out after {max_wait_seconds} seconds")
                
                response = self.client.get_query_execution(QueryExecutionId=query_execution_id)
                state = response['QueryExecution']['Status']['State']
                
                if state == 'FAILED':
                    reason = response['QueryExecution']['Status'].get('StateChangeReason', 'Unknown')
                    raise Exception(f"Query failed: {reason}")
                elif state == 'CANCELLED':
                    raise Exception("Query was cancelled")
                
                time.sleep(2)  # Poll every 2 seconds
            
            # logger.info(f"Query completed successfully: {query_execution_id}")
            return query_execution_id
            
        except Exception as e:
            # logger.error(f"Error executing query: {e}")
            raise
    
    def get_query_results(self, query_execution_id: str) -> pd.DataFrame:
        """
        Get results from a completed query as DataFrame.
        
        Args:
            query_execution_id: The query execution ID
            
        Returns:
            pandas DataFrame with results
        """
        try:
            results = []
            next_token = None
            
            while True:
                kwargs = {'QueryExecutionId': query_execution_id}
                if next_token:
                    kwargs['NextToken'] = next_token
                
                response = self.client.get_query_results(**kwargs)
                results.extend(response['ResultSet']['Rows'])
                
                next_token = response.get('NextToken')
                if not next_token:
                    break
            
            if len(results) < 2:
                # logger.warning("No results returned from query")
                return pd.DataFrame()
            
            # First row is header
            headers = [col.get('VarCharValue', '') for col in results[0]['Data']]
            
            # Rest are data rows
            data_rows = []
            for row in results[1:]:
                data_rows.append([
                    col.get('VarCharValue', None) for col in row['Data']
                ])
            
            df = pd.DataFrame(data_rows, columns=headers)
            # logger.info(f"Retrieved {len(df)} rows from Athena")
            
            return df
            
        except Exception as e:
            # logger.error(f"Error getting query results: {e}")
            raise
    
    def query_and_fetch(self, query: str, max_wait_seconds: int = 300) -> pd.DataFrame:
        """
        Execute query and fetch results in one call.
        
        Args:
            query: SQL query string
            max_wait_seconds: Maximum time to wait
            
        Returns:
            pandas DataFrame with results
        """
        try:
            query_execution_id = self.execute_query(query, max_wait_seconds)
            return self.get_query_results(query_execution_id)
        except Exception as e:
            # logger.error(f"Error in query_and_fetch: {e}")
            raise
    
    def fetch_bms_data_by_date_range(
        self,
        start_date: str,
        end_date: str,
        vehicle_no: Optional[str] = None
    ) -> pd.DataFrame:
        """
        Fetch BMS data for a date range, optionally filtered by vehicle.
        
        Args:
            start_date: Start date in 'YYYY-MM-DD' format
            end_date: End date in 'YYYY-MM-DD' format
            vehicle_no: Optional registration number to filter by
            
        Returns:
            DataFrame with columns: registration_number, gps_time, soc, voltage, current
        """
        try:
            # Validate inputs before embedding in SQL to prevent injection.
            # Dates must match YYYY-MM-DD; registration numbers are alphanumeric + hyphens.
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', start_date):
                raise ValueError(f"Invalid start_date: {start_date!r}")
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', end_date):
                raise ValueError(f"Invalid end_date: {end_date!r}")
            if vehicle_no and not re.fullmatch(r'[A-Z0-9\-]+', vehicle_no, re.IGNORECASE):
                raise ValueError(f"Invalid vehicle_no: {vehicle_no!r}")

            # Convert dates to Athena timestamp format
            start_ts = f"TIMESTAMP '{start_date} 00:00:00'"
            end_ts = f"TIMESTAMP '{end_date} 23:59:59'"

            vehicle_filter = f"AND lower(registration_number) = lower('{vehicle_no}')" if vehicle_no else ""
            
            query = f"""
            SELECT 
                registration_number, 
                gps_time, 
                soc, 
                voltage, 
                current
            FROM "{self.ATHENA_DATABASE}"."bms"
            WHERE 
                gps_time >= CAST(to_unixtime({start_ts}) * 1000 AS BIGINT)
                AND gps_time < CAST(to_unixtime({end_ts}) * 1000 AS BIGINT)
                AND lower(vendor) = lower('intangles')
                AND lower(spv) = lower('MBMT')
                {vehicle_filter}
            ORDER BY registration_number, gps_time ASC
            """
            
            # logger.info(f"Fetching BMS data from {start_date} to {end_date}, vehicle: {vehicle_no or 'all'}")
            
            df = self.query_and_fetch(query)
            
            # Convert gps_time from milliseconds to datetime
            if not df.empty and 'gps_time' in df.columns:
                df['gps_time'] = pd.to_datetime(pd.to_numeric(df['gps_time'], errors='coerce'), unit='ms')
            
            return df
            
        except Exception as e:
            # logger.error(f"Error fetching BMS data: {e}")
            raise
    
    def fetch_bms_data_by_vehicle(
        self,
        registration_number: str,
        start_date: str,
        end_date: str
    ) -> pd.DataFrame:
        """
        Fetch BMS data for a specific vehicle and date range.
        
        Args:
            registration_number: Vehicle registration number
            start_date: Start date in 'YYYY-MM-DD' format
            end_date: End date in 'YYYY-MM-DD' format
            
        Returns:
            DataFrame with BMS data for the vehicle
        """
        return self.fetch_bms_data_by_date_range(start_date, end_date, registration_number)
