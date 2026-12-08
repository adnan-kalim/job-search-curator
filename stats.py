"""Daily numbers from the database and data/watcher.log, to see how the runs behave.

    py stats.py [days]     default: the last 7 days

Questions it answers: do sites start refusing us (403 / 429), does the LLM
quota run out, does the judge keep up with new postings, and does batching
lose postings or mix up quotes.
"""

import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

import db

LOG_FILE = Path(__file__).parent / "data" / "watcher.log"

# The log's own time is local; the database stores UTC
LOG_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}),\d+ \w+ [\w.]+: (.*)$")
RATE_LIMITED_CALL = re.compile(r"^LLM call: rate limited after ([\d.]+)s")
UNREADABLE = re.compile(r"^Unreadable: (\S+) \(HTTP (\d+)\)")
RETRY = re.compile(r"^Will retry (\S+): (.*)")
# Older lines have no thinking count
LLM_CALL = re.compile(r"^LLM call: ([\d.]+)s, (\w+) input tokens, (\w+) output tokens(?:, (\w+) thinking tokens)?")
STEP_TIME = re.compile(r"^Step (\w+) took (\d+)s")
BACKLOG = re.compile(r"^Backlog: (\d+) waiting for a description, (\d+) waiting for the judge")


def local_date(utc_text):
    return datetime.fromisoformat(utc_text).astimezone().date()


def new_day():
    return {
        "new": 0, "passed": 0,
        "descriptions": Counter(), "http_403": 0, "retries": 0, "http_429": 0,
        "llm_calls": 0, "llm_seconds": 0.0, "llm_slowest": 0.0, "call_lines": [],
        "tokens_in": 0, "tokens_out": 0, "tokens_thinking": 0,
        "llm_rate_limited": 0, "judge_failed": 0, "no_answer": 0,
        "decisions": Counter(), "quote_mismatch": 0,
        "backlog": None, "step_times": {},
    }


def read_database(days, since):
    conn = db.connect()
    for row in conn.execute("""
        SELECT p.first_seen, v.decision FROM postings p
        JOIN verdicts v ON v.posting_id = p.id AND v.stage = 'rules'
        WHERE p.first_seen >= ?""", (since.isoformat(),)):
        day = days[local_date(row["first_seen"])]
        day["new"] += 1
        if row["decision"] == "pending_judge":
            day["passed"] += 1

    for row in conn.execute("SELECT status, fetched_at FROM descriptions WHERE fetched_at >= ?",
                            (since.isoformat(),)):
        days[local_date(row["fetched_at"])]["descriptions"][row["status"]] += 1

    for row in conn.execute("""
        SELECT decision, reason, created_at FROM verdicts
        WHERE stage = 'judge' AND created_at >= ?""", (since.isoformat(),)):
        day = days[local_date(row["created_at"])]
        day["decisions"][row["decision"]] += 1
        if row["reason"] == "quote not in posting":
            day["quote_mismatch"] += 1
    conn.close()


def read_log(days, since, refusals_by_site):
    if not LOG_FILE.exists():
        return
    for line in LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
        match = LOG_LINE.match(line)
        if not match:
            continue
        line_date = date.fromisoformat(match.group(1))
        if line_date < since:
            continue
        day = days[line_date]
        clock = match.group(2)
        message = match.group(3)

        if m := UNREADABLE.match(message):
            if m.group(2) == "403":
                day["http_403"] += 1
                refusals_by_site[urlparse(m.group(1)).netloc]["403"] += 1
        elif m := RETRY.match(message):
            day["retries"] += 1
            if "429" in m.group(2):
                day["http_429"] += 1
                refusals_by_site[urlparse(m.group(1)).netloc]["429"] += 1
        elif m := LLM_CALL.match(message):
            day["llm_calls"] += 1
            seconds = float(m.group(1))
            day["llm_seconds"] += seconds
            day["llm_slowest"] = max(day["llm_slowest"], seconds)
            if m.group(2).isdigit():
                day["tokens_in"] += int(m.group(2))
            if m.group(3).isdigit():
                day["tokens_out"] += int(m.group(3))
            if m.group(4) and m.group(4).isdigit():
                day["tokens_thinking"] += int(m.group(4))
            thinking = f", {m.group(4)} thinking" if m.group(4) else ""
            day["call_lines"].append(
                f"{clock}  {seconds:5.1f}s  ({m.group(2)} input, {m.group(3)} output{thinking} tokens)")
        elif m := RATE_LIMITED_CALL.match(message):
            day["llm_rate_limited"] += 1
            day["call_lines"].append(f"{clock}  {float(m.group(1)):5.1f}s  rate limited")
        elif message.startswith("Judge failed"):
            day["judge_failed"] += 1
        elif message.startswith("No answer for"):
            day["no_answer"] += 1
        elif m := STEP_TIME.match(message):
            day["step_times"][m.group(1)] = int(m.group(2))
        elif m := BACKLOG.match(message):
            day["backlog"] = (int(m.group(1)), int(m.group(2)))


def sites_from_database(since):
    """Description outcomes per site over the whole window.

    "junk" counts texts we stored as readable that the judge found weren't job descriptions.
    """
    by_site = defaultdict(Counter)
    conn = db.connect()
    for row in conn.execute("""
        SELECT p.url, d.status FROM descriptions d JOIN postings p ON p.id = d.posting_id
        WHERE d.fetched_at >= ?""", (since.isoformat(),)):
        by_site[urlparse(row["url"]).netloc][row["status"]] += 1
    for row in conn.execute("""
        SELECT p.url FROM verdicts v JOIN postings p ON p.id = v.posting_id
        WHERE v.stage = 'judge' AND v.decision = 'unreadable' AND v.created_at >= ?""", (since.isoformat(),)):
        by_site[urlparse(row["url"]).netloc]["junk"] += 1
    conn.close()
    return by_site


def print_day(day_date, day):
    print(f"\n{day_date}")
    print(f"  Listings      {day['new']} new, {day['passed']} passed the rules")

    d = day["descriptions"]
    print(f"  Descriptions  {d['ok']} ok, {d['unreadable']} unreadable ({day['http_403']} were HTTP 403), "
          f"{d['gone']} gone, {day['retries']} to retry ({day['http_429']} were HTTP 429)")

    if day["llm_calls"]:
        average = day["llm_seconds"] / day["llm_calls"]
        print(f"  LLM           {day['llm_calls']} calls, {average:.0f}s average, {day['llm_slowest']:.0f}s slowest, "
              f"{day['tokens_in']} input / {day['tokens_out']} output / {day['tokens_thinking']} thinking tokens, "
              f"{day['llm_rate_limited']} rate limited")
    else:
        print(f"  LLM           no calls, {day['llm_rate_limited']} rate limited")
    for call_line in day["call_lines"]:
        print(f"                {call_line}")

    decisions = day["decisions"]
    print(f"  Judge         {sum(decisions.values())} judged: {decisions['keep']} keep, "
          f"{decisions['maybe']} maybe, {decisions['reject']} reject, "
          f"{decisions['unreadable']} not a job description; "
          f"{day['no_answer']} left out by the model, {day['judge_failed']} failed batches, "
          f"{day['quote_mismatch']} quotes not in their posting")

    if day["backlog"]:
        waiting_description, waiting_judge = day["backlog"]
        print(f"  Backlog       {waiting_description} waiting for a description, "
              f"{waiting_judge} for the judge (after the last run)")
    if day["step_times"]:
        times = ", ".join(f"{name} {seconds}s" for name, seconds in day["step_times"].items())
        print(f"  Step times    {times} (last run)")


def print_sites(by_site, refusals_by_site, top=15):
    print(f"\nSites with the most postings (descriptions fetched in this window)")
    print(f"  {'site':45} {'ok':>4} {'junk':>4} {'unread':>6} {'gone':>4} {'403':>4} {'429':>4}")
    # junk is a subset of ok, so it isn't added to the total
    totals = {site: counts["ok"] + counts["unreadable"] + counts["gone"] for site, counts in by_site.items()}
    busiest = sorted(totals, key=totals.get, reverse=True)[:top]
    for site in busiest:
        counts = by_site[site]
        refusals = refusals_by_site[site]
        print(f"  {site[:45]:45} {counts['ok']:>4} {counts['junk']:>4} {counts['unreadable']:>6} {counts['gone']:>4} "
              f"{refusals['403']:>4} {refusals['429']:>4}")

    # Sites that answered 429 at all deserve a look even if they're not among the busiest
    throttled = [site for site in refusals_by_site if refusals_by_site[site]["429"] and site not in busiest]
    for site in throttled:
        print(f"  {site[:45]:45} {'':>4} {'':>4} {'':>6} {'':>4} {refusals_by_site[site]['403']:>4} "
              f"{refusals_by_site[site]['429']:>4}")


def main():
    window = int(sys.argv[1]) if len(sys.argv) > 1 else 7
    since = date.today() - timedelta(days=window - 1)
    days = defaultdict(new_day)
    refusals_by_site = defaultdict(Counter)

    read_database(days, since)
    read_log(days, since, refusals_by_site)

    for day_date in sorted(days):
        if day_date >= since:
            print_day(day_date, days[day_date])
    print_sites(sites_from_database(since), refusals_by_site)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
