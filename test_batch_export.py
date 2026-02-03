"""
Test script for batch export flow
Run: python test_batch_export.py
"""

import requests
import time
import pandas as pd
from pathlib import Path

# Configuration
BASE_URL = "http://localhost:8000/api/v1"
AUTH_TOKEN = "u4rHeMZAJ5lZoKscbupq"  # Update with your actual token

HEADERS = {
    "x-api-key": f"{AUTH_TOKEN}"
}

# Test parameters
TEST_PARAMS = {
    "vendor": "intangles",
    "spv": "ULTRATECH",
    "start_date": "2026-01-01",
    "end_date": "2026-01-31"
}

def test_location_batch_export():
    """Test complete batch export flow for location data"""
    
    print("=" * 60)
    print("🚀 BATCH EXPORT TEST - LOCATION DATA")
    print("=" * 60)
    
    # Step 1: Start the export
    print("\n[Step 1] Starting batch export...")
    response = requests.post(
        f"{BASE_URL}/batch/location/export",
        params=TEST_PARAMS,
        headers=HEADERS
    )
    
    if response.status_code != 200:
        print(f"❌ Failed to start export: {response.text}")
        return
    
    job_info = response.json()
    job_id = job_info["job_id"]
    print(f"✅ Export started!")
    print(f"   Job ID: {job_id}")
    print(f"   Status: {job_info['status']}")
    
    # Step 2: Poll status until complete
    print(f"\n[Step 2] Polling status (checking every 5 seconds)...")
    max_attempts = 60  # 5 minutes max
    attempt = 0
    
    while attempt < max_attempts:
        attempt += 1
        time.sleep(5)
        
        status_response = requests.get(
            f"{BASE_URL}/batch/status/{job_id}",
            headers=HEADERS
        )
        
        if status_response.status_code != 200:
            print(f"❌ Failed to check status: {status_response.text}")
            return
        
        status_data = status_response.json()
        current_status = status_data["status"]
        
        print(f"   Attempt {attempt}: Status = {current_status}")
        
        if current_status == "SUCCEEDED":
            print(f"✅ Export completed!")
            print(f"   Files found: {len(status_data.get('download_urls', []))}")
            
            # Calculate total size
            total_mb = sum(f['size_bytes'] for f in status_data['download_urls']) / (1024 * 1024)
            print(f"   Total size: {total_mb:.2f} MB")
            
            # Step 3: Download files
            print(f"\n[Step 3] Downloading files...")
            download_dir = Path("test_downloads")
            download_dir.mkdir(exist_ok=True)
            
            all_dataframes = []
            for idx, file_info in enumerate(status_data['download_urls'], 1):
                filename = file_info['file']
                size_mb = file_info['size_bytes'] / (1024 * 1024)
                
                print(f"   [{idx}/{len(status_data['download_urls'])}] Downloading {filename} ({size_mb:.2f} MB)...")
                
                # Download file
                file_response = requests.get(file_info['download_url'])
                
                if file_response.status_code != 200:
                    print(f"      ❌ Failed to download")
                    continue
                
                # Save file
                filepath = download_dir / f"{filename}.parquet"
                with open(filepath, 'wb') as f:
                    f.write(file_response.content)
                
                # Read and validate
                try:
                    df = pd.read_parquet(filepath)
                    all_dataframes.append(df)
                    print(f"      ✅ Downloaded and loaded {len(df):,} records")
                except Exception as e:
                    print(f"      ⚠️ Downloaded but failed to read: {e}")
            
            # Step 4: Combine and analyze
            if all_dataframes:
                print(f"\n[Step 4] Combining and analyzing data...")
                combined_df = pd.concat(all_dataframes, ignore_index=True)
                
                print(f"✅ Data combined successfully!")
                print(f"   Total records: {len(combined_df):,}")
                print(f"   Unique vehicles: {combined_df['registration_number'].nunique()}")
                print(f"   Columns: {list(combined_df.columns)}")
                
                # Save combined file
                combined_path = download_dir / "combined_location_data.parquet"
                combined_df.to_parquet(combined_path)
                print(f"   Saved to: {combined_path}")
                
                # Show sample
                print(f"\n📊 Sample data (first 3 records):")
                print(combined_df.head(3).to_string())
                
                print(f"\n✅ TEST PASSED! All {len(status_data['download_urls'])} files downloaded and combined.")
            else:
                print(f"⚠️ No data files were successfully loaded")
            
            return
        
        elif current_status == "FAILED":
            print(f"❌ Export failed!")
            print(f"   Error: {status_data.get('error', 'Unknown error')}")
            return
        
        elif current_status in ["RUNNING", "QUEUED"]:
            continue  # Keep polling
    
    print(f"❌ Timeout: Export did not complete within {max_attempts * 5} seconds")


def test_bms_batch_export():
    """Test batch export for BMS data"""
    
    print("\n\n" + "=" * 60)
    print("🚀 BATCH EXPORT TEST - BMS DATA")
    print("=" * 60)
    
    print("\n[Step 1] Starting batch export...")
    response = requests.post(
        f"{BASE_URL}/batch/bms/export",
        params=TEST_PARAMS,
        headers=HEADERS
    )
    
    if response.status_code != 200:
        print(f"❌ Failed to start export: {response.text}")
        return
    
    job_info = response.json()
    print(f"✅ Export started!")
    print(f"   Job ID: {job_info['job_id']}")
    print(f"   (Use same polling process as location test)")


def test_download_endpoint():
    """Test the download endpoint for getting fresh URLs"""
    
    print("\n\n" + "=" * 60)
    print("🚀 TEST - DOWNLOAD ENDPOINT")
    print("=" * 60)
    
    # First get all jobs
    print("\n[Step 1] Listing all jobs...")
    response = requests.get(f"{BASE_URL}/batch/jobs", headers=HEADERS)
    
    if response.status_code != 200:
        print(f"❌ Failed to list jobs: {response.text}")
        return
    
    jobs_data = response.json()
    print(f"✅ Found {jobs_data['total']} job(s)")
    
    if jobs_data['total'] == 0:
        print("⚠️ No jobs found. Run export test first.")
        return
    
    # Get the first completed job
    completed_jobs = [j for j in jobs_data['jobs'] if j['status'] == 'SUCCEEDED']
    
    if not completed_jobs:
        print("⚠️ No completed jobs found.")
        return
    
    job_id = completed_jobs[0]['job_id']
    print(f"\n[Step 2] Getting fresh download URLs for job: {job_id}")
    
    response = requests.get(
        f"{BASE_URL}/batch/download/{job_id}",
        headers=HEADERS
    )
    
    if response.status_code != 200:
        print(f"❌ Failed to get download URLs: {response.text}")
        return
    
    download_data = response.json()
    print(f"✅ Download URLs refreshed!")
    print(f"   Files: {download_data['files_count']}")
    print(f"   Total size: {download_data['total_size_mb']} MB")
    print(f"   Expires in: {download_data['expires_in']}")


if __name__ == "__main__":
    try:
        import pandas  # Check if pandas is installed
        
        # Run tests
        print("\n🧪 Starting Batch Export Tests...\n")
        
        # Test 1: Location export (full flow)
        test_location_batch_export()
        
        # Test 2: BMS export (quick start)
        # Uncomment to test BMS:
        # test_bms_batch_export()
        
        # Test 3: Download endpoint
        # test_download_endpoint()
        
        print("\n\n" + "=" * 60)
        print("✅ ALL TESTS COMPLETED")
        print("=" * 60)
        
    except ImportError:
        print("❌ Error: pandas is required. Install with: pip install pandas pyarrow")
    except Exception as e:
        print(f"❌ Test failed with error: {e}")
        import traceback
        traceback.print_exc()
