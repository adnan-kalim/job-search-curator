"""Render the daily digest as one self-contained HTML page, to read in a browser.

Everything shown comes from job postings and model output, so every piece of
text is HTML-escaped and only http(s) links become clickable.
"""

import json
from html import escape

# Readable names for decide()'s maybe reasons, in the order the groups appear
MAYBE_GROUPS = {
    "work auth warning": "Work authorization warning",
    "term unclear": "Term not stated in the posting",
    "quote not in posting": "Evidence didn't match the posting",
    "low fit": "Low fit",
}

STYLE = """
:root {
  --bg: #f6f6f4; --card: #ffffff; --text: #1d1d1b; --muted: #6b6b66; --line: #e2e1dc;
  --accent: #2f6fdb; --accent-soft: #e8f0fd; --warn: #9a6a00; --warn-soft: #fbf3df;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #161615; --card: #20201e; --text: #ecebe6; --muted: #a09f98; --line: #34332f;
    --accent: #7eaaf5; --accent-soft: #1f2a3d; --warn: #e3b75a; --warn-soft: #33291a;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text);
       font: 15px/1.5 "Segoe UI", system-ui, sans-serif; }
main { max-width: 860px; margin: 0 auto; padding: 32px 20px 64px; }
h1 { font-size: 24px; margin: 0 0 4px; }
h2 { font-size: 17px; margin: 36px 0 12px; }
h3 { font-size: 14px; margin: 20px 0 8px; color: var(--muted); font-weight: 600; }
.sub { color: var(--muted); margin: 0 0 16px; }
.sub a { color: var(--muted); }
.counts { display: flex; flex-wrap: wrap; gap: 8px; margin: 0; padding: 0; list-style: none; }
.counts li { background: var(--card); border: 1px solid var(--line); border-radius: 999px; padding: 4px 12px; }
.counts b { font-weight: 600; }
.card { background: var(--card); border: 1px solid var(--line); border-radius: 10px;
        padding: 16px 18px; margin: 0 0 12px; }
.card.keep { border-left: 4px solid var(--accent); }
.card.maybe { border-left: 4px solid var(--warn); }
.top { display: flex; justify-content: space-between; gap: 12px; align-items: baseline; }
.company { color: var(--muted); font-size: 13px; }
.role { font-size: 16px; font-weight: 600; margin: 2px 0; }
.meta { color: var(--muted); font-size: 13px; }
.fit { font-size: 13px; white-space: nowrap; padding: 2px 10px; border-radius: 999px;
       background: var(--accent-soft); color: var(--accent); font-weight: 600; }
.maybe .fit { background: var(--warn-soft); color: var(--warn); }
.why { margin: 10px 0 0; }
.quote { margin: 10px 0 0; padding: 8px 12px; border-left: 3px solid var(--warn);
         background: var(--warn-soft); border-radius: 4px; font-size: 14px; }
.quote span { display: block; font-size: 12px; color: var(--muted); }
.clear { margin: 10px 0 0; color: var(--muted); font-size: 13px; }
.open { display: inline-block; margin-top: 12px; padding: 6px 14px; border-radius: 6px;
        background: var(--accent); color: var(--card); text-decoration: none; font-weight: 600; font-size: 14px; }
.list { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 4px 18px; margin: 0; list-style: none; }
.list li { padding: 10px 0; border-bottom: 1px solid var(--line); }
.list li:last-child { border-bottom: none; }
.list a { color: var(--accent); }
.note { display: block; color: var(--muted); font-size: 13px; }
.tag { font-size: 12px; color: var(--muted); border: 1px solid var(--line); border-radius: 4px; padding: 0 6px; margin-left: 6px; }
details summary { cursor: pointer; font-size: 17px; font-weight: 600; margin: 36px 0 12px; }
.empty { color: var(--muted); }
"""


def link_to(url, label, css_class=""):
    """An <a> for http(s) addresses only; anything else is shown as plain text."""
    if not url or not url.startswith(("http://", "https://")):
        return escape(label)
    class_attr = f' class="{css_class}"' if css_class else ""
    return f'<a{class_attr} href="{escape(url)}" target="_blank" rel="noopener noreferrer">{escape(label)}</a>'


def posting_card(row, kind):
    result = json.loads(row["evidence"])
    locations = ", ".join(json.loads(row["locations"]))
    meta = locations
    if result.get("role_type"):
        meta += f" · {result['role_type']}"
    fit = int(row["score"]) if row["score"] is not None else "?"

    parts = [
        f'<article class="card {kind}">',
        '<div class="top"><div>',
        f'<div class="company">{escape(row["company"])}</div>',
        f'<div class="role">{escape(row["title"])}</div>',
        f'<div class="meta">{escape(meta)}</div>',
        f'</div><span class="fit">fit {fit}</span></div>',
        f'<p class="why">{escape(result.get("reason", ""))}</p>',
    ]
    if result.get("work_auth_quote"):
        parts.append(f'<p class="quote"><span>Work authorization</span>"{escape(result["work_auth_quote"])}"</p>')
    else:
        parts.append('<p class="clear">No work-authorization restriction found.</p>')
    parts.append(link_to(row["url"], "Open posting ↗", "open"))
    parts.append("</article>")
    return "\n".join(parts)


def maybe_section(maybe):
    """Maybes grouped by why they are maybes, in MAYBE_GROUPS order, unknown reasons last."""
    groups = {}
    for row in maybe:
        groups.setdefault(row["reason"], []).append(row)
    ordered = [reason for reason in MAYBE_GROUPS if reason in groups]
    ordered += [reason for reason in groups if reason not in MAYBE_GROUPS]

    parts = []
    for reason in ordered:
        rows = groups[reason]
        title = MAYBE_GROUPS.get(reason, reason or "Other")
        parts.append(f"<h3>{escape(title)} ({len(rows)})</h3>")
        for row in rows:
            parts.append(posting_card(row, "maybe"))
    return "\n".join(parts)


def check_by_hand_section(unreadable, judge_unreadable):
    items = []
    for row in unreadable:
        items.append(f'<li>{escape(row["company"])} — {link_to(row["url"], row["title"])}'
                     '<span class="note">The page couldn\'t be read.</span></li>')
    for row in judge_unreadable:
        what_it_was = json.loads(row["evidence"]).get("reason", "")
        items.append(f'<li>{escape(row["company"])} — {link_to(row["url"], row["title"])}'
                     f'<span class="note">Judge: {escape(what_it_was)}</span></li>')
    return '<ul class="list">' + "\n".join(items) + "</ul>"


def hidden_section(rejected, hidden):
    """Collapsed: the breakdown of everything hidden, and each judge rejection with its evidence."""
    breakdown = ", ".join(f"{n} {reason}" for reason, n in hidden.most_common())
    total = sum(hidden.values())
    items = []
    for row in rejected:
        result = json.loads(row["evidence"])
        if row["reason"] == "term":
            quote = result.get("term_quote", "")
        else:
            quote = result.get("work_auth_quote") or result.get("ml_depth_quote") or result.get("reason", "")
        items.append(f'<li>{escape(row["company"])} — {link_to(row["url"], row["title"])}'
                     f'<span class="tag">{escape(row["reason"] or "")}</span>'
                     f'<span class="note">"{escape(quote)}"</span></li>')
    parts = [f"<details><summary>{total} hidden today</summary>",
             f'<p class="sub">{escape(breakdown)}. Postings hidden by the rules (title, term, location) '
             "are counted only; the ones the judge rejected are listed with their evidence.</p>"]
    if items:
        parts.append('<ul class="list">' + "\n".join(items) + "</ul>")
    parts.append("</details>")
    return "\n".join(parts)


def render(day_label, generated_at, keep, maybe, unreadable, judge_unreadable, rejected, hidden, digest_dir_url):
    to_check = len(unreadable) + len(judge_unreadable)
    counts = [
        f"<li><b>{len(keep)}</b> to read</li>",
        f"<li><b>{len(maybe)}</b> maybe</li>",
        f"<li><b>{to_check}</b> to check by hand</li>",
        f"<li><b>{sum(hidden.values())}</b> hidden</li>",
    ]
    body = [
        f"<h1>Job digest — {escape(day_label)}</h1>",
        f'<p class="sub">Made at {escape(generated_at)} · <a href="{escape(digest_dir_url)}">All digests</a></p>',
        '<ul class="counts">' + "".join(counts) + "</ul>",
    ]

    if keep:
        body.append(f"<h2>To read ({len(keep)})</h2>")
        body.extend(posting_card(row, "keep") for row in keep)
    if maybe:
        body.append(f"<h2>Maybe ({len(maybe)})</h2>")
        body.append(maybe_section(maybe))
    if to_check:
        body.append(f"<h2>Check by hand ({to_check})</h2>")
        body.append(check_by_hand_section(unreadable, judge_unreadable))
    if sum(hidden.values()):
        body.append(hidden_section(rejected, hidden))
    if not (keep or maybe or to_check or sum(hidden.values())):
        body.append('<p class="empty">Nothing new today.</p>')

    return ("<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            f"<title>Job digest — {escape(day_label)}</title><style>{STYLE}</style></head>"
            "<body><main>\n" + "\n".join(body) + "\n</main></body></html>\n")
