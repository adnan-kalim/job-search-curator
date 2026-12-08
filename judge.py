"""LLM judge: read each new description and decide keep / maybe / reject,
or unreadable when the stored text isn't a job description at all.

The model reports facts (term, location, work authorization, ML depth, fit)
with exact quotes; decide() turns those facts into a verdict.

Settings come from environment variables or the .env file next to this one:
    LLM_PROVIDER  "claude-cli" (default): the Claude Code CLI, signed in with
                  the user's Claude subscription, so no API key and no API bill.
                  "openai-compatible": any OpenAI-compatible endpoint, set by:
    LLM_BASE_URL  (default: Gemini)
    LLM_API_KEY   required, except with Gemini, which can use
                  JOB_SEARCH_CURATOR_GEMINI_API_KEY instead
    LLM_MODEL     default: claude-haiku-5-5 for claude-cli, gemini-3-flash-preview otherwise
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

import logging
log = logging.getLogger(__name__)

import db
import descriptions
import rules

# Bump when prompts/judge.md or decide() changes: postings judged under an
# older version count as unjudged again (still within MAX_PER_RUN)
JUDGE_VERSION = 5

PROMPT_FILE = Path(__file__).parent / "prompts" / "judge.md"
ENV_FILE = Path(__file__).parent / ".env"
GEMINI_KEY = "JOB_SEARCH_CURATOR_GEMINI_API_KEY"
DEFAULT_PROVIDER = "claude-cli"
DEFAULT_CLAUDE_MODEL = "claude-haiku-5-5"
DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_MODEL = "gemini-3-flash-preview"
LLM_TIMEOUT = 300        # seconds per call

# The reply shape from prompts/judge.md, for the CLI's --json-schema check: keep the two in step
RESULT_FIELDS = {
    "posting": {"type": "integer"},
    "readable": {"type": "boolean"},
    "term": {"type": "string", "enum": ["Summer 2027", "other", "unclear"]},
    "term_quote": {"type": "string"},
    "us_location": {"type": "boolean"},
    "work_auth": {"type": "string", "enum": ["blocked", "warning", "no_restriction_found"]},
    "work_auth_quote": {"type": "string"},
    "ml_depth_required": {"type": "boolean"},
    "ml_depth_quote": {"type": "string"},
    "fit_score": {"type": "integer"},
    "role_type": {"type": "string"},
    "reason": {"type": "string"},
}
REPLY_SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {"type": "object", "properties": RESULT_FIELDS, "required": list(RESULT_FIELDS)},
        },
    },
    "required": ["results"],
}

MAX_PER_RUN = 50         # hard cap on postings judged per run
BATCH_SIZE = 5           # postings per LLM call: free tiers limit requests, not tokens
MAX_CHARS = 15000        # long descriptions are mostly benefits and boilerplate
PAUSE = 5                # seconds between calls, to stay under free-tier per-minute limits
LOW_FIT = 50

TO_JUDGE = """
SELECT p.id, p.company, p.title, p.locations, p.terms, d.text_compressed
FROM postings p
JOIN descriptions d ON d.posting_id = p.id AND d.status = 'ok'
JOIN verdicts r ON r.posting_id = p.id AND r.stage = 'rules' AND r.decision = 'pending_judge'
LEFT JOIN verdicts v ON v.posting_id = p.id AND v.stage = 'judge'
WHERE p.closed_at IS NULL
  AND (v.posting_id IS NULL OR v.filter_version != :version)
ORDER BY p.date_posted DESC
LIMIT :limit
"""

SAVE_VERDICT = """
INSERT INTO verdicts (posting_id, stage, filter_version, decision, reason, score, evidence, created_at)
VALUES (:posting_id, 'judge', :version, :decision, :reason, :score, :evidence, :now)
ON CONFLICT(posting_id, stage) DO UPDATE SET
    filter_version = excluded.filter_version,
    decision       = excluded.decision,
    reason         = excluded.reason,
    score          = excluded.score,
    evidence       = excluded.evidence,
    created_at     = excluded.created_at
"""


class RateLimited(Exception):
    pass


class LLMError(Exception):
    """The model couldn't be reached or gave no usable answer; worth trying again next run."""


def read_env_file():
    """Read NAME=value lines from .env. Names are upper-cased, as Windows does for environment names."""
    values = {}
    if not ENV_FILE.exists():
        return values
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        values[name.strip().upper()] = value.strip().strip("\"'")
    return values


def setting(name, default=None):
    """An environment variable, else the same name in .env, else the default."""
    value = os.environ.get(name) or read_env_file().get(name)
    return value or default


def ask_llm(system_prompt, user_message):
    """Send one prompt to the configured model; return the parsed JSON reply."""
    provider = setting("LLM_PROVIDER", DEFAULT_PROVIDER)
    if provider == "claude-cli":
        return ask_claude_cli(system_prompt, user_message)
    if provider == "openai-compatible":
        return ask_openai_compatible(system_prompt, user_message)
    raise RuntimeError(f"Unknown LLM_PROVIDER {provider!r}: use claude-cli or openai-compatible")


def log_call(elapsed, input_tokens, output_tokens, thinking_tokens, model):
    # stats.py reads this line: keep its format
    log.info("LLM call: %.1fs, %s input tokens, %s output tokens, %s thinking tokens (%s)",
             elapsed, input_tokens, output_tokens, thinking_tokens, model)


def ask_claude_cli(system_prompt, user_message):
    """Run one prompt through the Claude Code CLI in headless mode.

    No --bare: it only accepts an API key, and the point is to use the
    subscription sign-in. --tools "" leaves Claude nothing to do but answer.
    """
    claude = shutil.which("claude")
    if not claude:
        raise RuntimeError("The claude command isn't on PATH: install Claude Code or set LLM_PROVIDER")
    model = setting("LLM_MODEL", DEFAULT_CLAUDE_MODEL)
    command = [
        claude, "-p",
        "--output-format", "json",
        "--model", model,
        "--tools", "",
        "--no-session-persistence",
        "--system-prompt", system_prompt,
        "--json-schema", json.dumps(REPLY_SCHEMA),
    ]

    started = time.monotonic()
    try:
        # A neutral folder, so no project's CLAUDE.md or memory is read into the prompt.
        # CREATE_NO_WINDOW: the scheduled task runs windowless pyw, so without it Windows
        # opens a console window for every call.
        finished = subprocess.run(command, input=user_message, capture_output=True, text=True,
                                  encoding="utf-8", timeout=LLM_TIMEOUT, cwd=tempfile.gettempdir(),
                                  creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise LLMError(f"no answer within {LLM_TIMEOUT}s")
    elapsed = time.monotonic() - started

    try:
        body = json.loads(finished.stdout)
    except ValueError:
        raise LLMError(f"exit code {finished.returncode}: {(finished.stderr or finished.stdout)[:300]}")

    if body.get("is_error"):
        message = str(body.get("result") or body.get("subtype") or "")
        # The plan's usage limit is this route's 429
        if "limit" in message.lower():
            log.warning("LLM call: rate limited after %.1fs", elapsed)
            raise RateLimited(message[:300])
        raise LLMError(message[:300])

    usage = body.get("usage") or {}
    input_tokens = ((usage.get("input_tokens") or 0) + (usage.get("cache_read_input_tokens") or 0)
                    + (usage.get("cache_creation_input_tokens") or 0))
    thinking_tokens = (usage.get("output_tokens_details") or {}).get("thinking_tokens")
    log_call(elapsed, input_tokens, usage.get("output_tokens"), thinking_tokens, model)

    if body.get("structured_output"):
        return body["structured_output"]
    # Fall back to the text answer, which may come wrapped in a ```json fence
    text = (body.get("result") or "").strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    return json.loads(text)


def ask_openai_compatible(system_prompt, user_message):
    """Send one chat request to an OpenAI-compatible endpoint; return the parsed JSON."""
    base_url = setting("LLM_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
    model = setting("LLM_MODEL", DEFAULT_MODEL)
    api_key = setting("LLM_API_KEY")
    # The Gemini key is only ever sent to Gemini, never to another provider
    if not api_key and base_url == DEFAULT_BASE_URL:
        api_key = setting(GEMINI_KEY)
    if not api_key:
        raise RuntimeError(f"No API key: set LLM_API_KEY, or {GEMINI_KEY} in .env for Gemini")

    started = time.monotonic()
    response = requests.post(
        f"{base_url}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0,
        },
        timeout=(10, LLM_TIMEOUT),
    )
    elapsed = time.monotonic() - started
    if response.status_code == 429:
        log.warning("LLM call: rate limited after %.1fs", elapsed)
        raise RateLimited(response.text[:300])
    response.raise_for_status()
    body = response.json()
    usage = body.get("usage") or {}
    input_tokens = usage.get("prompt_tokens")
    output_tokens = usage.get("completion_tokens")
    total_tokens = usage.get("total_tokens")
    # Gemini leaves the model's thinking out of completion_tokens but counts it in total_tokens
    thinking_tokens = None
    if input_tokens is not None and output_tokens is not None and total_tokens is not None:
        thinking_tokens = total_tokens - input_tokens - output_tokens
    log_call(elapsed, input_tokens, output_tokens, thinking_tokens, model)
    content = body["choices"][0]["message"]["content"]
    return json.loads(content)


def build_message(number, posting, text):
    return (
        f"=== Posting {number} ===\n"
        f"Company: {posting['company']}\n"
        f"Title: {posting['title']}\n"
        f"Listed locations: {', '.join(json.loads(posting['locations']))}\n"
        f"Listed terms: {', '.join(json.loads(posting['terms']))}\n"
        f"\nPosting:\n{text[:MAX_CHARS]}"
    )


def squash(text):
    return " ".join(text.split()).casefold().strip(" .\"'")


def quotes_found(result, text):
    """True if every quote in the result appears in this posting's own text.

    In a batch the model could quote a neighbouring posting by mistake.
    """
    posting_text = squash(text[:MAX_CHARS])
    for field in ("term_quote", "work_auth_quote", "ml_depth_quote"):
        quote = squash(result.get(field) or "")
        if quote and quote not in posting_text:
            return False
    return True


def judge_batch(system_prompt, postings, texts):
    """Judge several postings in one LLM call.

    Returns one result per posting, in order, with None for any posting the
    model left out.
    """
    parts = []
    for number, (posting, text) in enumerate(zip(postings, texts), start=1):
        parts.append(build_message(number, posting, text))
    reply = ask_llm(system_prompt, "\n\n".join(parts))

    # The model may write the number as 3 or "3"
    by_number = {}
    for result in reply["results"]:
        by_number[str(result.get("posting"))] = result

    results = []
    for number, text in enumerate(texts, start=1):
        result = by_number.get(str(number))
        if result is not None:
            result["quotes_found"] = quotes_found(result, text)
        results.append(result)
    return results


def decide(result):
    """Turn the model's facts into (decision, reason). Lean toward showing."""
    # The other fields are placeholders when the text isn't a job description
    if result.get("readable") is False:
        return "unreadable", "description unreadable"
    # Reject on term only when the posting names another term, quoted from its own text
    term = result.get("term")
    if term == "other" and result.get("term_quote") and result.get("quotes_found") is not False:
        return "reject", "term"
    if result.get("us_location") is False:
        return "reject", "non-US"
    # Don't reject on a quote that may belong to another posting in the batch
    if result.get("quotes_found") is False:
        return "maybe", "quote not in posting"
    if result.get("work_auth") == "blocked":
        return "reject", "work auth"
    if result.get("ml_depth_required") is True:
        return "reject", "ML-heavy"
    if result.get("work_auth") == "warning":
        return "maybe", "work auth warning"
    # "other" without a usable quote isn't explicit enough to reject on
    if term in ("unclear", "other"):
        return "maybe", "term unclear"
    if (result.get("fit_score") or 0) < LOW_FIT:
        return "maybe", "low fit"
    return "keep", None


def save_verdict(conn, posting, decision, reason, score, evidence):
    conn.execute(SAVE_VERDICT, {
        "posting_id": posting["id"],
        "version": JUDGE_VERSION,
        "decision": decision,
        "reason": reason,
        "score": score,
        "evidence": json.dumps(evidence),
        "now": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    })


def judge(limit=MAX_PER_RUN):
    system_prompt = PROMPT_FILE.read_text(encoding="utf-8")
    conn = db.connect()
    postings = conn.execute(TO_JUDGE, {"version": JUDGE_VERSION, "limit": limit}).fetchall()
    log.info("Judging %d postings (judge v%d)", len(postings), JUDGE_VERSION)

    counts = {"keep": 0, "maybe": 0, "reject": 0, "unreadable": 0, "failed": 0}

    # The sponsorship rule needs no LLM: reject those postings first, send the rest to the model
    to_send = []
    texts = []
    with conn:
        for posting in postings:
            text = descriptions.load_text(posting)
            sentence = rules.sponsorship_check(text)
            if sentence is None:
                to_send.append(posting)
                texts.append(text)
                continue
            evidence = {"checked_by": "sponsorship rule", "work_auth": "blocked", "work_auth_quote": sentence,
                        "reason": "Rules out sponsorship now or in the future; not sent to the LLM."}
            save_verdict(conn, posting, "reject", "future sponsorship", None, evidence)
            counts["reject"] += 1
    if len(to_send) < len(postings):
        log.info("Sponsorship rule rejected %d postings before the LLM", len(postings) - len(to_send))

    for start in range(0, len(to_send), BATCH_SIZE):
        batch = to_send[start:start + BATCH_SIZE]
        batch_texts = texts[start:start + BATCH_SIZE]
        try:
            results = judge_batch(system_prompt, batch, batch_texts)
        except RateLimited as e:
            # The rest stay unjudged and are picked up next run
            log.warning("Rate limited, stopping for today: %s", e)
            break
        except (LLMError, requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as e:
            log.warning("Judge failed for a batch of %d postings: %s", len(batch), e)
            counts["failed"] += len(batch)
            continue

        with conn:
            for posting, result in zip(batch, results):
                if result is None:
                    # Left unjudged, so the next run tries it again
                    log.warning("No answer for %s, %s", posting["company"], posting["title"])
                    counts["failed"] += 1
                    continue
                decision, reason = decide(result)
                save_verdict(conn, posting, decision, reason, result.get("fit_score"), result)
                counts[decision] += 1
        time.sleep(PAUSE)

    conn.close()
    log.info("Judge: %s", counts)
    return counts


def try_prompt(posting_ids):
    """Run the current prompt on chosen postings and print the results. Saves nothing.

    Works on any posting in the database, including the skipped backlog, so the
    same postings can be re-run after each prompt change.
    """
    system_prompt = PROMPT_FILE.read_text(encoding="utf-8")
    conn = db.connect()
    postings = []
    texts = []
    for posting_id in posting_ids:
        posting = conn.execute("SELECT * FROM postings WHERE id = ?", (posting_id,)).fetchone()
        if posting is None:
            print(f"{posting_id}: not in the database")
            continue
        try:
            text = descriptions.fetch_text(posting["url"])
        except Exception as e:
            print(f"{posting_id}: couldn't fetch the description: {type(e).__name__} {e}")
            continue
        postings.append(posting)
        texts.append(text)
    conn.close()

    # Same batch size as a real run, so the output matches what judge() would save
    for start in range(0, len(postings), BATCH_SIZE):
        batch = postings[start:start + BATCH_SIZE]
        results = judge_batch(system_prompt, batch, texts[start:start + BATCH_SIZE])
        for posting, result in zip(batch, results):
            print(f"\n=== {posting['company']}: {posting['title']}\n{posting['url']}")
            if result is None:
                print("The model gave no answer for this posting")
                continue
            print(json.dumps(result, indent=2, ensure_ascii=False))
            print("->", decide(result))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="LLM judge")
    parser.add_argument("--try", dest="try_ids", nargs="+", metavar="POSTING_ID",
                        help="run the prompt on these postings and print, without saving")
    args = parser.parse_args()
    if args.try_ids:
        try_prompt(args.try_ids)

    else:
        judge()
