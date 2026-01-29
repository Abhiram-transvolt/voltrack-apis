from aws_s3_service import AthenaService
import json

# Initialize Athena service
athena = AthenaService()

# Your query
query = """
SELECT registration_number,gps_time,event_datetime,latitude,longitude,altitude,head,speed,vendor,spv
FROM "unified"."location"
WHERE spv = 'ULTRATECH'
  AND lower(vendor) = lower('intangles')
  AND gps_time >= CAST(to_unixtime(TIMESTAMP '2026-01-27 00:00:00') * 1000 AS BIGINT)
  AND gps_time <  CAST(to_unixtime(TIMESTAMP '2026-01-28 00:00:00') * 1000 AS BIGINT)
  AND gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)
"""

print("Executing Athena query...")
print("-" * 80)

try:
    # Execute the query
    results = athena.execute_query(query)
    
    # Display results
    print(f"\nQuery completed successfully!")
    print(f"Total rows returned: {len(results)}\n")
    
    if results:
        # Print results in a readable format
        print(json.dumps(results, indent=2))
    else:
        print("No results found matching the criteria.")
        
except Exception as e:
    print(f"Error executing query: {str(e)}")
