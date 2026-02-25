"""
Simple manual test for batch export
Step-by-step guide
"""

# STEP 1: Start the export
# Copy this URL to your browser or use curl:

curl -X POST "http://localhost:8000/api/v1/batch/location/export?vendor=intangles&spv=ULTRATECH&start_date=2026-01-01&end_date=2026-01-31" \
  -H "Authorization: Bearer YOUR_TOKEN"

# Expected response:
# {
#   "job_id": "abc-123-xyz",
#   "status": "RUNNING",
#   "message": "Export started. Use /batch/status/{job_id} to check progress."
# }


# STEP 2: Check status (replace {job_id} with actual ID)

curl "http://localhost:8000/api/v1/batch/status/{job_id}" \
  -H "Authorization: Bearer YOUR_TOKEN"

# While RUNNING, keep checking every 5-10 seconds
# When SUCCEEDED, you'll get download_urls


# STEP 3: Download files
# Copy each download_url from the response and download:

curl -o file1.parquet "https://s3.amazonaws.com/presigned-url-here..."
curl -o file2.parquet "https://s3.amazonaws.com/presigned-url-here..."


# STEP 4: Read the data
# Python script:

import pandas as pd

# Read single file
df = pd.read_parquet('file1.parquet')
print(df.head())

# Or combine all files
import glob
files = glob.glob('*.parquet')
dfs = [pd.read_parquet(f) for f in files]
combined = pd.concat(dfs, ignore_index=True)
print(f"Total records: {len(combined):,}")
