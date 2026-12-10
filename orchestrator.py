import logging
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path

import db
from fetch_listings import fetch_listings
from ingest import ingest
from descriptions import fetch_descriptions, TO_FETCH, NEW_SINCE
from judge import judge, TO_JUDGE, JUDGE_VERSION
from digest import write_digest

LOG_FILE = Path(__file__).parent / "data" / "watcher.log"
# Holds the date of the last run that finished without errors
LAST_RUN_FILE = Path(__file__).parent / "data" / "last_run.txt"
NOTIFY_SCRIPT = Path(__file__).parent / "scripts" / "notify.ps1"
# No scheduled run starts before this time of day (hour, minute)
EARLIEST_START = (8, 30)


def too_early():
    now = datetime.now()
    return (now.hour, now.minute) < EARLIEST_START


def already_ran_today():
    if not LAST_RUN_FILE.exists():
        return False
    return LAST_RUN_FILE.read_text(encoding="utf-8").strip() == date.today().isoformat()


def setup_logging():
    LOG_FILE.parent.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(LOG_FILE, encoding="utf-8"),
            logging.StreamHandler(),
        ],
    )


def run_step(name, step):
    """Run one step; return (whether it succeeded, what it returned)."""
    started = time.monotonic()
    try:
        return True, step()
    except Exception:
        logging.exception("Step failed: %s", name)
        return False, None
    finally:
        # stats.py reads this line: keep its format
        logging.info("Step %s took %.0fs", name, time.monotonic() - started)


def log_backlog():
    """Log how much work is left over, to see whether the per-run caps keep up."""
    conn = db.connect()
    # LIMIT -1 means no limit in SQLite
    waiting_description = len(conn.execute(TO_FETCH, {"since": NEW_SINCE, "limit": -1}).fetchall())
    waiting_judge = len(conn.execute(TO_JUDGE, {"version": JUDGE_VERSION, "limit": -1}).fetchall())
    conn.close()
    # stats.py reads this line: keep its format
    logging.info("Backlog: %d waiting for a description, %d waiting for the judge",
                 waiting_description, waiting_judge)


def notify(title, message, link):
    """Show a Windows notification; clicking it opens link. Never fails the run."""
    command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(NOTIFY_SCRIPT),
               "-Title", title, "-Message", message, "-Link", link]
    try:
        # No console window: the scheduled task runs windowless pyw
        subprocess.run(command, capture_output=True, timeout=30, check=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    except (subprocess.SubprocessError, OSError) as e:
        logging.warning("Couldn't show the notification: %s", e)


def notify_run(ok, judge_counts, digest_summary):
    """Tell the user the run is over: what the digest holds, or that something went wrong."""
    if digest_summary is None:
        notify("Job search run failed", "No digest today. Click to open the log.", LOG_FILE.as_uri())
        return

    message = (f"{digest_summary['keep']} to read, {digest_summary['maybe']} maybe, "
               f"{digest_summary['check']} to check by hand")
    # Judge failures don't fail the run, so this is the only place they show up
    if judge_counts and judge_counts["failed"]:
        message += f". {judge_counts['failed']} postings couldn't be judged; see the log"
    title = "Job digest ready" if ok else "Job digest ready, with errors"
    notify(title, message, digest_summary["path"].as_uri())


def main():
    # The task fires on every sign-in and unlock; only the first good run of the day
    # at or after 8:30 counts. Exit before logging so skipped unlocks leave no trace.
    if "--force" not in sys.argv:
        if too_early() or already_ran_today():
            sys.exit(0)

    setup_logging()
    logging.info("Run started")

    ok = True
    changed = False
    try:
        changed = fetch_listings()
    except Exception:
        logging.exception("Step failed: fetch listings")
        ok = False

    if changed:
        ingest_ok, _ = run_step("ingest", ingest)
        ok = ok and ingest_ok
    else:
        logging.info("No new listings file, skipping ingest")

    # These run even when nothing new was downloaded or a step above failed:
    # each one picks up unfinished work left in the database by earlier runs
    descriptions_ok, _ = run_step("descriptions", fetch_descriptions)
    judge_ok, judge_counts = run_step("judge", judge)
    digest_ok, digest_summary = run_step("digest", write_digest)
    backlog_ok, _ = run_step("backlog", log_backlog)
    ok = ok and descriptions_ok and judge_ok and digest_ok and backlog_ok

    logging.info("Run finished %s", "OK" if ok else "with errors")
    notify_run(ok, judge_counts, digest_summary)
    # After errors the date isn't written, so the next unlock tries again
    if ok:
        LAST_RUN_FILE.write_text(date.today().isoformat(), encoding="utf-8")
    # A non-zero exit shows up as the task's "Last Run Result" in Task Scheduler
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
