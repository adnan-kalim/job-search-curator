"""Fetch job descriptions for new postings that passed the rules stage.

Workday, Greenhouse, Lever, Ashby and Oracle Cloud have JSON endpoints; every other site
falls back to the page's visible text.
"""

import hashlib
import html
import sys
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import urlparse, parse_qs

import requests
from bs4 import BeautifulSoup

import logging
log = logging.getLogger(__name__)

import db

# The first ingest stored 17,756 postings at this time. That backlog is
# skipped on purpose: only postings first seen after it are fetched and judged.
NEW_SINCE = "2026-12-01T22:11:34+00:00"

MAX_PER_RUN = 100
MIN_TEXT = 500          # shorter than this is a login wall, error page or JS shell
TIMEOUT = (10, 30)
WORKERS = 6              # parallel fetches; postings are spread over many hosts
PAUSE = 1                # seconds each worker waits after a request
HEADERS = {"User-Agent": "Mozilla/5.0 (job-search-curator)"}

TO_FETCH = """
SELECT p.id, p.company, p.title, p.url
FROM postings p
JOIN verdicts v ON v.posting_id = p.id AND v.stage = 'rules'
LEFT JOIN descriptions d ON d.posting_id = p.id
WHERE v.decision = 'pending_judge'
  AND p.first_seen > :since
  AND p.closed_at IS NULL
  AND d.posting_id IS NULL
ORDER BY p.date_posted DESC
LIMIT :limit
"""

SAVE = """
INSERT OR REPLACE INTO descriptions (posting_id, status, content_hash, text_compressed, fetched_at)
VALUES (?, ?, ?, ?, ?)
"""


class Gone(Exception):
    """The job page no longer exists."""


class Unreadable(Exception):
    """The page answered, but we can't get a description out of it."""


def get(url):
    response = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    if response.status_code in (404, 410):
        raise Gone(f"HTTP {response.status_code}")
    # Too many requests is temporary: raise an HTTPError so the posting is
    # retried next run rather than saved as unreadable for good
    if response.status_code == 429:
        response.raise_for_status()
    if 400 <= response.status_code < 500:
        raise Unreadable(f"HTTP {response.status_code}")
    # 5xx raises a plain HTTPError, which means "try again next run"
    response.raise_for_status()
    return response


def html_to_text(markup):
    soup = BeautifulSoup(markup, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    lines = [line.strip() for line in soup.get_text("\n").splitlines()]
    return "\n".join(line for line in lines if line)


def fetch_workday(url):
    # https://{tenant}.wd5.myworkdayjobs.com/[en-US/]{site}/job/{location}/{slug}
    # -> https://{host}/wday/cxs/{tenant}/{site}/job/{location}/{slug}
    parsed = urlparse(url)
    parts = parsed.path.strip("/").split("/")
    if "job" not in parts or parts.index("job") == 0:
        return fetch_page(url)
    i = parts.index("job")
    tenant = parsed.netloc.split(".")[0]
    site = parts[i - 1]
    rest = "/".join(parts[i + 1:])
    api = f"https://{parsed.netloc}/wday/cxs/{tenant}/{site}/job/{rest}"
    info = get(api).json()["jobPostingInfo"]
    return html_to_text(info.get("jobDescription", ""))


def fetch_greenhouse(url):
    # job-boards.greenhouse.io/{board}/jobs/{id}, or the embed form
    # boards.greenhouse.io/embed/job_app?for={board}&token={id}
    parsed = urlparse(url)
    parts = parsed.path.strip("/").split("/")
    query = parse_qs(parsed.query)
    if "jobs" in parts and 0 < parts.index("jobs") < len(parts) - 1:
        i = parts.index("jobs")
        board, job_id = parts[i - 1], parts[i + 1]
    elif "for" in query and "token" in query:
        board, job_id = query["for"][0], query["token"][0]
    else:
        return fetch_page(url)
    api = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}"
    content = get(api).json().get("content", "")
    # Greenhouse returns the HTML entity-escaped
    return html_to_text(html.unescape(content))


def fetch_lever(url):
    # jobs.lever.co/{company}/{id}[/apply]; the EU site has its own API host
    parsed = urlparse(url)
    parts = parsed.path.strip("/").split("/")
    if len(parts) < 2:
        return fetch_page(url)
    api_host = "api.eu.lever.co" if ".eu." in parsed.netloc else "api.lever.co"
    job = get(f"https://{api_host}/v0/postings/{parts[0]}/{parts[1]}").json()
    sections = [job.get("descriptionPlain", "")]
    for item in job.get("lists", []):
        sections.append(item.get("text", ""))
        sections.append(html_to_text(item.get("content", "")))
    sections.append(job.get("additionalPlain", ""))
    return "\n".join(s for s in sections if s)


def fetch_ashby(url):
    # jobs.ashbyhq.com/{org}/{id}[/application]; the API only serves whole boards
    parts = urlparse(url).path.strip("/").split("/")
    if len(parts) < 2:
        return fetch_page(url)
    org, job_id = parts[0], parts[1]
    board = get(f"https://api.ashbyhq.com/posting-api/job-board/{org}").json()
    for job in board.get("jobs", []):
        if job["id"] == job_id:
            return job.get("descriptionPlain", "")
    raise Gone("not on the Ashby board")


def fetch_oracle(url):
    # https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{id}
    parsed = urlparse(url)
    parts = parsed.path.strip("/").split("/")
    if "sites" not in parts or "job" not in parts or parts.index("job") == len(parts) - 1:
        return fetch_page(url)
    site = parts[parts.index("sites") + 1]
    job_id = parts[parts.index("job") + 1]
    api = (f"https://{parsed.netloc}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
           f'?expand=all&onlyData=true&finder=ById;Id="{job_id}",siteNumber={site}')
    items = get(api).json().get("items", [])
    if not items:
        raise Gone("not on the Oracle site")
    job = items[0]
    sections = [job.get("ExternalDescriptionStr"), job.get("ExternalResponsibilitiesStr"),
                job.get("ExternalQualificationsStr")]
    return "\n".join(html_to_text(s) for s in sections if s)


def fetch_page(url):
    return html_to_text(get(url).text)


def fetch_text(url):
    """Return the description text for a job URL.

    Raises Gone, Unreadable, or a requests error (worth retrying later).
    """
    host = urlparse(url).netloc
    if "myworkdayjobs.com" in host:
        text = fetch_workday(url)
    elif "greenhouse.io" in host:
        text = fetch_greenhouse(url)
    elif "lever.co" in host:
        text = fetch_lever(url)
    elif host == "jobs.ashbyhq.com":
        text = fetch_ashby(url)
    elif host.endswith("oraclecloud.com"):
        text = fetch_oracle(url)
    else:
        text = fetch_page(url)
    if len(text) < MIN_TEXT:
        raise Unreadable(f"only {len(text)} characters of text")
    return text


def load_text(row):
    """Decompress a descriptions row's text."""
    return zlib.decompress(row["text_compressed"]).decode("utf-8")


def fetch_one(posting):
    """Fetch one posting's description. Runs in a worker thread, so it doesn't touch the database.

    Returns (status, text_or_reason): status is ok, gone, unreadable or retry later.
    """
    try:
        return "ok", fetch_text(posting["url"])
    except Gone as e:
        return "gone", str(e)
    except Unreadable as e:
        return "unreadable", str(e)
    except (requests.RequestException, ValueError, KeyError) as e:
        # Network trouble, a 5xx or an unexpected response
        return "retry later", str(e)
    finally:
        time.sleep(PAUSE)


def fetch_descriptions(limit=MAX_PER_RUN):
    conn = db.connect()
    postings = conn.execute(TO_FETCH, {"since": NEW_SINCE, "limit": limit}).fetchall()
    log.info("Fetching descriptions for %d postings, %d at a time", len(postings), WORKERS)

    counts = {"ok": 0, "unreadable": 0, "gone": 0, "retry later": 0}
    # Workers only fetch; results are saved here, on the thread that owns the connection
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for posting, (status, payload) in zip(postings, pool.map(fetch_one, postings)):
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            if status == "gone":
                log.info("Gone: %s, %s (%s)", posting["company"], posting["title"], payload)
                with conn:
                    conn.execute(SAVE, (posting["id"], "gone", None, None, now))
                    conn.execute("UPDATE postings SET closed_at = ? WHERE id = ?", (now, posting["id"]))
            elif status == "unreadable":
                log.info("Unreadable: %s (%s)", posting["url"], payload)
                with conn:
                    conn.execute(SAVE, (posting["id"], "unreadable", None, None, now))
            elif status == "retry later":
                # No row is saved, so the next run tries this posting again
                log.warning("Will retry %s: %s", posting["url"], payload)
            else:
                content_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
                with conn:
                    conn.execute(SAVE, (posting["id"], "ok", content_hash,
                                        zlib.compress(payload.encode("utf-8")), now))
            counts[status] += 1

    conn.close()
    log.info("Descriptions: %s", counts)

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    # py descriptions.py <url>   prints one description, saves nothing
    if len(sys.argv) > 1:
        sys.stdout.reconfigure(encoding="utf-8")
        print(fetch_text(sys.argv[1]))
    else:
        fetch_descriptions()
