
import boto3
import time
from typing import List, Dict, Optional
from dotenv import load_dotenv
import os

import request_timing

load_dotenv()

# Singleton pattern - reuse client across requests
_athena_client = None

def get_athena_client(
    region_name: str,
    aws_access_key_id: Optional[str] = None,
    aws_secret_access_key: Optional[str] = None
):
    """Get or create a reusable Athena client"""
    global _athena_client
    
    if _athena_client is None:
        client_kwargs = {
            "service_name": "athena",
            "region_name": region_name,
        }
        
        if aws_access_key_id and aws_secret_access_key:
            client_kwargs.update({
                "aws_access_key_id": aws_access_key_id,
                "aws_secret_access_key": aws_secret_access_key,
            })
        
        _athena_client = boto3.client(**client_kwargs)
    
    return _athena_client


class AthenaService:
    """
    Service class for querying AWS Athena
    """

    def __init__(
        self,
        region_name: str = os.getenv("AWS_REGION"),
        database: str = os.getenv("ATHENA_DATABASE"),
        output_location: str = os.getenv("ATHENA_OUTPUT_S3"),
        aws_access_key_id: Optional[str] = os.getenv("ACCESS_KEY"),
        aws_secret_access_key: Optional[str] = os.getenv("SECRET_KEY"),
    ):
        # Reuse client instead of creating new one
        self.client = get_athena_client(region_name, aws_access_key_id, aws_secret_access_key)
        self.database = database
        self.output_location = output_location

    # --------------------------------------------------
    # Core query execution
    # --------------------------------------------------
    def execute_query(self, query: str) -> List[Dict]:
        """
        Execute Athena query and return rows as list of dicts
        """

        # Credited to the current request's athena_ms (see request_timing.py).
        with request_timing.timed("athena"):
            # 1️⃣ Start query
            response = self.client.start_query_execution(
                QueryString=query,
                QueryExecutionContext={"Database": self.database},
                ResultConfiguration={"OutputLocation": self.output_location},
            )

            query_execution_id = response["QueryExecutionId"]

            # 2️⃣ Wait for query to complete
            self._wait_for_query(query_execution_id)

            # 3️⃣ Fetch results
            return self._get_query_results(query_execution_id)

    # --------------------------------------------------
    # Internal helpers
    # --------------------------------------------------
    def _wait_for_query(self, query_execution_id: str):

        while True:
            response = self.client.get_query_execution(
                QueryExecutionId=query_execution_id
            )

            status = response["QueryExecution"]["Status"]["State"]

            if status in ("SUCCEEDED", "FAILED", "CANCELLED"):
                break

            time.sleep(1)

        if status != "SUCCEEDED":

            reason = response["QueryExecution"]["Status"].get(
                "StateChangeReason", "Unknown Athena Error"
            )

            raise RuntimeError(f"Athena query failed: {reason}")

    def _get_query_results(self, query_execution_id: str) -> List[Dict]:
        """
        Fetch all results using pagination and return list of dicts
        """
        paginator = self.client.get_paginator("get_query_results")
        pages = paginator.paginate(QueryExecutionId=query_execution_id)

        rows: List[Dict] = []
        columns = []

        for page in pages:
            for row in page["ResultSet"]["Rows"]:
                values = [col.get("VarCharValue") for col in row["Data"]]

                # First row is header
                if not columns:
                    columns = values
                    continue

                rows.append(dict(zip(columns, values)))

        return rows
