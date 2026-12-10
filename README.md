# Job search curator

A small tool that reads new internship postings every day and keeps only the ones worth reading.

It is built for one candidate: a computer science student who wants a **Summer 2027 software engineering internship in the US** and will work on CPT as an international student. Sites like Simplify already collect the postings. What they don't do is check the parts that matter here, such as "US citizens only" rules or hidden requirements for deep ML research. This tool reads each job description and does that check.

Each day you get a short page in your browser: the jobs to read, the ones it isn't sure about, and what it hid and why. Every verdict comes with the sentence from the posting that it was based on, so you can check it yourself.

## How it works

Once a day, never before 8:30 am, it runs these steps: at 8:30 if you're using the laptop, otherwise when you first sign in or unlock it after that.

1. **Download** the latest list of postings from Simplify (skipped if nothing changed).
2. **Store and filter** every posting in a local database, and drop the clear misfits: wrong term, outside the US, or not a software role.
3. **Fetch descriptions** for the new postings that are left.
4. **Judge** each description with an LLM (Claude Haiku). It looks for the term, the location, work authorization limits and ML depth, and quotes the sentence it relied on.
5. **Write the digest**, a web page plus a text copy, and show a Windows notification. Clicking the notification opens the page.

Nothing is ever deleted. Old postings and verdicts stay in the database, so a better prompt can be tried on them later.

## Getting started

You need:

- Windows (the daily task and the notification use Windows features)
- Python 3, with `requests` and `beautifulsoup4` installed
- [Claude Code](https://claude.com/claude-code) installed and signed in (the judge step calls it)

Set up the daily run once:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1
```

Useful commands:

| What | Command |
|---|---|
| Run now, even if it already ran today | `py orchestrator.py --force` |
| Test the judge on some postings without saving | `py judge.py --try <posting_id> ...` |
| Test reading one job page | `py descriptions.py <url>` |
| See numbers for the last few days | `py stats.py [days]` |

The digests are saved in `data/digests/`, and the log is `data/watcher.log`.

## Documents

- **[ABOUT.md](ABOUT.md)**: a short guide to each step, which file does it and how to run it.
- **[Design notes](docs/design-notes.md)**: the full picture: the problem, the data, how the filter works, storage, and what is still open.
- **[DECISIONS.md](DECISIONS.md)**: a dated log of the main choices made while building it, and why.
- **[The judge prompt](prompts/judge.md)**: the instructions the LLM gets, including the candidate profile.

## Files

| File | What it does |
|---|---|
| [orchestrator.py](orchestrator.py) | Runs all the steps in order, once a day |
| [fetch_listings.py](fetch_listings.py) | Downloads Simplify's list of postings |
| [ingest.py](ingest.py) | Saves postings to the database and marks closed ones |
| [rules.py](rules.py) | Simple filters that drop clear misfits |
| [descriptions.py](descriptions.py) | Gets the text of each job page |
| [judge.py](judge.py) | Asks the LLM about each posting and decides keep / maybe / reject |
| [digest.py](digest.py), [digest_html.py](digest_html.py) | Write the daily digest |
| [stats.py](stats.py) | Daily numbers: new postings, failures, LLM calls |
| [db.py](db.py) | The SQLite database setup |
| [scripts/](scripts/) | The Windows task setup and the notification |
