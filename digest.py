"""Write today's digest to data/digests/YYYY-MM-DD.html (to read) and .txt (to search).

Covers judge verdicts made today, descriptions we couldn't read today (or
that the judge found weren't job descriptions), and
new postings the rules rejected today. Postings closed since they were judged
are left out. Re-running it rewrites the same file.
"""

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import logging
log = logging.getLogger(__name__)

import db
import digest_html

DIGEST_DIR = Path(__file__).parent / "data" / "digests"

JUDGED = """
SELECT p.company, p.title, p.url, p.locations, v.decision, v.reason, v.score, v.evidence
FROM verdicts v JOIN postings p ON p.id = v.posting_id
JOIN verdicts r ON r.posting_id = p.id AND r.stage = 'rules' AND r.decision = 'pending_judge'
WHERE v.stage = 'judge' AND v.created_at >= :since
  AND p.closed_at IS NULL
ORDER BY v.score DESC
"""

UNREADABLE = """
SELECT p.company, p.title, p.url
FROM descriptions d JOIN postings p ON p.id = d.posting_id
JOIN verdicts r ON r.posting_id = p.id AND r.stage = 'rules' AND r.decision = 'pending_judge'
WHERE d.status = 'unreadable' AND d.fetched_at >= :since
  AND p.closed_at IS NULL
"""

RULES_REJECTED = """
SELECT v.reason
FROM verdicts v JOIN postings p ON p.id = v.posting_id
WHERE v.stage = 'rules' AND v.decision = 'reject' AND p.first_seen >= :since
"""


def start_of_today_utc():
    # Stored times are UTC; "today" means the local calendar day
    local_midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    return local_midnight.astimezone(timezone.utc).isoformat(timespec="seconds")


def headline(row):
    locations = ", ".join(json.loads(row["locations"]))
    return f"{row['company']} — {row['title']}, {locations}"


def work_auth_line(result):
    if result.get("work_auth_quote"):
        return f'Work auth: "{result["work_auth_quote"]}"'
    return "Work auth: no restriction found."


def write_digest():
    since = start_of_today_utc()
    conn = db.connect()
    judged = conn.execute(JUDGED, {"since": since}).fetchall()
    unreadable = conn.execute(UNREADABLE, {"since": since}).fetchall()
    rules_rejected = conn.execute(RULES_REJECTED, {"since": since}).fetchall()
    conn.close()

    keep = [r for r in judged if r["decision"] == "keep"]
    maybe = [r for r in judged if r["decision"] == "maybe"]
    rejected = [r for r in judged if r["decision"] == "reject"]
    judge_unreadable = [r for r in judged if r["decision"] == "unreadable"]

    lines = [f"Job digest — {datetime.now():%a %b %d, %Y}", ""]

    for icon, rows in (("✅", keep), ("⚠️", maybe)):
        for row in rows:
            result = json.loads(row["evidence"])
            lines.append(f"{icon} {headline(row)}    fit {row['score']}")
            lines.append(f"   {result.get('reason', '')}")
            if row["reason"]:
                lines.append(f"   Maybe because: {row['reason']}")
            lines.append(f"   {work_auth_line(result)}")
            lines.append(f"   {row['url']}")
            lines.append("")

    if unreadable or judge_unreadable:
        lines.append("Couldn't read the description, check by hand:")
        for row in unreadable:
            lines.append(f"   {row['company']} — {row['title']}  {row['url']}")
        for row in judge_unreadable:
            what_it_was = json.loads(row["evidence"]).get("reason", "")
            lines.append(f"   {row['company']} — {row['title']}  {row['url']}")
            lines.append(f"     (judge: {what_it_was})")
        lines.append("")

    # Rules reasons look like "term: Fall 2027" or "location: London, UK"
    hidden = Counter(r["reason"] for r in rejected)
    for row in rules_rejected:
        hidden[row["reason"].split(":")[0]] += 1
    total_hidden = sum(hidden.values())
    if total_hidden:
        breakdown = ", ".join(f"{n} {reason}" for reason, n in hidden.most_common())
        lines.append(f"{total_hidden} hidden today ({breakdown})")
        for row in rejected:
            result = json.loads(row["evidence"])
            if row["reason"] == "term":
                quote = result.get("term_quote", "")
            else:
                quote = result.get("work_auth_quote") or result.get("ml_depth_quote") or result.get("reason", "")
            lines.append(f"   ✖ {row['company']} — {row['title']} [{row['reason']}]: {quote}")
            lines.append(f"     {row['url']}")

    if len(lines) == 2:
        lines.append("Nothing new today.")

    DIGEST_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    text_path = DIGEST_DIR / f"{now:%Y-%m-%d}.txt"
    text_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    page = digest_html.render(f"{now:%a %b %d, %Y}", f"{now:%I:%M %p}".lstrip("0"), keep, maybe,
                              unreadable, judge_unreadable, rejected, hidden, DIGEST_DIR.as_uri())
    path = DIGEST_DIR / f"{now:%Y-%m-%d}.html"
    path.write_text(page, encoding="utf-8")

    to_check = len(unreadable) + len(judge_unreadable)
    log.info("Digest: %d to read, %d maybe, %d to check by hand, %d hidden -> %s",
             len(keep), len(maybe), to_check, total_hidden, path)
    return {"path": path, "keep": len(keep), "maybe": len(maybe), "check": to_check, "hidden": total_hidden}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    write_digest()
