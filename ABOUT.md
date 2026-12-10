## Job search curator

0. Repeating action (Task Scheduler)

Runs once a day, never before 8:30 am: at 8:30 if the laptop is in use, otherwise at the first sign-in or unlock after that (2 minutes after, once Wi-Fi is up). Earlier unlocks and later ones that day do nothing; a run that ended with errors is retried at the next unlock. `orchestrator.py` runs the steps below. Log: `data/watcher.log`.

Register the task once: `powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1`
Run again today by hand: `py orchestrator.py --force`

1. Fetch listings (`fetch_listings.py`)

Downloads Simplify's listings.json if it changed since last time (ETag). If nothing changed, step 2 is skipped.

2. Ingest (`ingest.py`, `rules.py`)

Upserts every listing into SQLite, marks postings as closed when they leave the file or Simplify marks them inactive, and applies the rules filter: wrong term, all non-US locations, or a Hardware/Product/Quant posting with a non-software title.

3. Descriptions (`descriptions.py`)

Fetches the description of each new posting that passed the rules, up to 100 per run. Workday, Greenhouse, Lever, Ashby and Oracle Cloud use their JSON APIs; other sites use the page text.
Try one URL: `py descriptions.py <url>`

4. Judge (`judge.py`, `prompts/judge.md`)

Sends descriptions to the LLM in batches of 5, up to 50 per run (10 calls), and stores keep / maybe / reject with quoted evidence.
Before that, a text rule (`rules.sponsorship_check`) rejects any posting with a sentence ruling out sponsorship "now or in the future"; those never reach the LLM.
Uses Claude Haiku 5.5 through the `claude` command line (Claude Code), signed in with your Claude subscription. Needs Claude Code installed and signed in. To go back to Gemini, put `LLM_PROVIDER=openai-compatible` in `.env`; it reads the key from `job_search_curator_gemini_api_key`. `LLM_MODEL` picks another model for either.
Try the prompt without saving: `py judge.py --try <posting_id> [<posting_id> ...]`

5. Digest (`digest.py`, `digest_html.py`)

Writes `data/digests/YYYY-MM-DD.html`, a page to read in the browser, and the same as `.txt`: postings to read, maybes, pages to check by hand, and what was hidden and why.
A Windows notification at the end of each run gives the counts; clicking it opens the page.

6. Stats (`stats.py`)

Daily numbers from the database and the log: new postings, description failures by site (403 / 429), LLM calls, tokens and rate limits, judge outcomes, backlog and step times.
`py stats.py [days]` (default 7)

Decisions and their reasons: `DECISIONS.md`.
