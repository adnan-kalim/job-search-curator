import json
from datetime import datetime, timezone
from pathlib import Path

import logging
log = logging.getLogger(__name__)

import db
from rules import RULES_VERSION, rules_verdict

LISTINGS_FILE = Path(__file__).parent / "data" / "listings.json"

UPSERT = """
INSERT INTO postings
    (id, company, title, url, locations, terms, active, date_posted,
     first_seen, last_seen, closed_at)
VALUES
    (:id, :company, :title, :url, :locations, :terms, :active, :date_posted,
     :now, :now, NULL)
ON CONFLICT(id) DO UPDATE SET
    company     = excluded.company,
    title       = excluded.title,
    url         = excluded.url,
    locations   = excluded.locations,
    terms       = excluded.terms,
    active      = excluded.active,
    date_posted = excluded.date_posted,
    last_seen   = excluded.last_seen
"""

SAVE_VERDICT = """
INSERT INTO verdicts (posting_id, stage, filter_version, decision, reason, created_at)
VALUES (:posting_id, 'rules', :version, :decision, :reason, :now)
ON CONFLICT(posting_id, stage) DO UPDATE SET
    filter_version = excluded.filter_version,
    decision       = excluded.decision,
    reason         = excluded.reason,
    created_at     = excluded.created_at
WHERE verdicts.decision != excluded.decision
   OR verdicts.filter_version != excluded.filter_version
"""

def ingest():
    rows = json.loads(LISTINGS_FILE.read_text(encoding="utf-8"))
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # Prepare parameters for database operations
    # Check against Location and Term rules
    # Store Verdicts of the static rules
    postings = []
    verdicts = []
    for row in rows:
        postings.append({
            "id": row["id"],
            "company": row.get("company_name"),
            "title": row.get("title"),
            "url": row.get("url"),
            "locations": json.dumps(row.get("locations", [])),
            "terms": json.dumps(row.get("terms", [])),
            "active": int(bool(row.get("active"))),
            "date_posted": row.get("date_posted"),
            "now":now
        })
        decision, reason = rules_verdict(row)
        verdicts.append({
            "posting_id": row["id"],
            "version": RULES_VERSION,
            "decision": decision,
            "reason": reason,
            "now": now
        })

    # Open connection and store records
    conn = db.connect()

    with conn:
        before = conn.execute("SELECT COUNT(*) FROM postings").fetchone()[0]
        conn.executemany(UPSERT, postings)
        after = conn.execute("SELECT COUNT(*) FROM postings").fetchone()[0]
        conn.executemany(SAVE_VERDICT, verdicts)
        # Every posting still in listings.json just got last_seen = now, so an older
        # last_seen means it dropped out of the file. Simplify also keeps most closed
        # postings in the file, with active false. A closed posting is never reopened.
        closed = conn.execute(
            "UPDATE postings SET closed_at = ? WHERE closed_at IS NULL AND (last_seen < ? OR active = 0)",
            (now, now),
        ).rowcount

    # Close connection
    conn.close()

    new = after - before
    rejected = sum(1 for v in verdicts if v["decision"] == "reject")
    log.info("Read %d listings: %d new, %d already known", len(rows), new, len(rows) - new)
    log.info("Rules: %d rejected, %d sent to judge", rejected, len(verdicts) - rejected)
    log.info("Marked %d postings closed (gone from listings.json or marked inactive)", closed)

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    ingest()
