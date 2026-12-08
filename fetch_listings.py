# Fetch stored link
# Send GET request
# Parse response
# Perform basic filtering
# Store into SQLIte database

import json
import os
import time
import requests
from pathlib import Path

import logging
log = logging.getLogger(__name__)

URL = "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/.github/scripts/listings.json"

DATA_DIR = Path(__file__).parent / "data"
LISTINGS_FILE = DATA_DIR / "listings.json"
METADATA_FILE = DATA_DIR / "metadata.json"

TIMEOUT = (10, 30)              # (connect, read gap)
RETRY_WAITS = [30, 60, 120]     # seconds between attempts
REQUIRED_KEYS = {"id", "company_name", "title", "url", "locations", "terms", "active"}
MIN_RATIO = 0.8  

def get_with_retries(headers):
    # Retry the request on server errors and network failures
    for attempt, wait in enumerate([0, *RETRY_WAITS], start=1):
        if wait:
            log.info("Retrying in %ss (attempt %d)", wait, attempt)
            time.sleep(wait)
        try:
            response = requests.get(URL, headers=headers, timeout=TIMEOUT)
            if response.status_code < 500:
                return response
            log.warning("Server error %s", response.status_code)
        except (requests.ConnectionError, requests.Timeout) as e:
            log.warning("Network error: %s", e)
    raise RuntimeError("Could not fetch listings after retries")

def validate(rows, previous_count):
    # Validate the structure and row count of the listings data
    if not isinstance(rows, list) or not rows:
        raise ValueError("listings.json is not a non-empty list")
    missing = REQUIRED_KEYS - rows[0].keys()
    if missing:
        raise ValueError(f"listings.json rows missing keys: {missing}")
    if previous_count and len(rows) < previous_count * MIN_RATIO:
        raise ValueError(f"Row count fell from {previous_count} to {len(rows)}")

def fetch_listings():
    # Download listings if json has changed
    DATA_DIR.mkdir(exist_ok=True)
    metadata = json.loads(METADATA_FILE.read_text()) if METADATA_FILE.exists() else {}

    headers = {"If-None-Match": metadata["etag"]} if metadata.get("etag") else {}
    response = get_with_retries(headers)

    if response.status_code == 304:
        log.info("Listings unchanged (304)")
        return False

    # Raise an exception if the response status code indicates an error
    response.raise_for_status()

    rows = json.loads(response.content)
    validate(rows, metadata.get("row_count"))

    # Write to a temporary file first to ensure atomicity
    tmp = LISTINGS_FILE.with_suffix(".json.tmp")
    tmp.write_bytes(response.content)
    os.replace(tmp, LISTINGS_FILE)

    METADATA_FILE.write_text(json.dumps({
        "etag": response.headers.get("etag"),
        "row_count": len(rows),
    }, indent=2))

    log.info("Updated listings with %d rows", len(rows))

    return True

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    fetch_listings()
    