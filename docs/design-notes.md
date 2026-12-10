# Job-posting watcher: design notes

First written Nov 30, 2026, before any code. Updated Dec 7, 2026 for v1. Sections that changed during the build say what was planned and what was built. [DECISIONS.md](../DECISIONS.md) has the reasoning behind each change.

## Problem and goal

The watcher's job is filtering, not collecting postings. Simplify, Jobright and HiringCafe already collect them, but none filters on what decides whether a posting is worth the candidate's time.

The candidate is a computer science student looking for a software engineering internship. As an international student, they would intern on CPT (Curricular Practical Training), which their school authorizes. A posting is worth reading only if it is:

- Summer 2027, in the US
- Open to students on CPT: no US-citizens-only rule, no clearance or export-control requirement, and no "without sponsorship now or in the future" clause
- A software role that fits a general software engineering skill set: no deep ML expertise (PhD-only, publications, specialized research) hidden in the description

Reading every description takes too long, and the existing tools' interfaces are noisy. The output is a short daily digest: one block per job, with a verdict and the quoted sentence it's based on.

Secondary goal: own the data (posting history and verdicts) for long-term analysis alongside job-search-keeper, a separate job tracker.

## Existing tools

The job-collection part already exists, and it's free. None of these tools filters on CPT or on hidden ML requirements.

| Tool | How it gets jobs | Cost | Gap |
|---|---|---|---|
| Simplify (Job Matches + Summer 2027 repo) | Checks 50,000+ company career pages hourly, plus community submissions | Matching, tracker and autofill free; Simplify+ about $40/mo (third-party reports) | No CPT or ML-depth filter; sponsorship flag almost never set |
| Jobright | Resume-based match scores | Free plan with limited daily credits; Turbo about $40/mo (third-party reports) | Score is a black box |
| HiringCafe | AI crawl of tens of thousands of career pages | 100% free for candidates | Keyword search is noisy (a "Structural engineering intern" showed up in a SWE search) |
| Apify ATS monitors | Greenhouse / Lever / Ashby feeds, new-postings mode | About $1–2 per 1,000 results | Pipeline only, no judgment |

Why build it anyway: a filter that can be inspected and measured, data you own, and integration with job-search-keeper. Fetching postings is a solved problem, so the project doesn't compete on coverage.

## Source: Simplify's listings.json

The only source is one daily download of Simplify's listings.json, about 13 MB with roughly 17,600 rows across all categories and terms. There's no API: filtering happens in this project's code.

How Simplify collects jobs:

- Its system checks 50,000+ company career pages every hour; its CEO has since cited 100,000+. Some employers also post exclusively on Simplify.
- Community members submit roles through GitHub issue forms, and maintainers approve them.
- A private script syncs Simplify's database into listings.json daily, and the README tables are generated from that file.
- That scale works because a few dozen ATS adapters cover most companies. What's hard to copy is the company list (which companies exist, which ATS each uses, its slug), not the fetching.

Request:

```
GET https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/.github/scripts/listings.json
If-None-Match: "<ETag from the last run>"
```

A 304 Not Modified means nothing changed, so the ingest step is skipped.

Row shape (every row has exactly these fields):

```jsonc
{
  "id": "f0c09f25-...",          // stable and unique: the posting key
  "company_name": "Sigma Computing",
  "title": "Software Engineer Intern",
  "category": "Software",        // also AI/ML/Data, Hardware, Product, Quant
  "terms": ["Summer 2027"],      // a list; often ["N/A"]
  "locations": ["SF", "NYC"],    // free text, not normalized
  "url": "https://job-boards.greenhouse.io/...",  // ATS link, where the description is fetched
  "active": true,
  "date_posted": 1775456189,     // Unix seconds, when Simplify added it
  "date_updated": 1775456936,    // cheap change signal
  "sponsorship": "Other",        // effectively always "Other"
  "degrees": ["Bachelor's", "Master's"],
  "source": "Simplify",          // or a contributor's GitHub username
  "company_url": "...",
  "is_visible": true
}
```

## Data findings

As of Nov 30, 2026, about 25–30 relevant new postings arrived a day: 25.5 a day on average over the previous six weeks, 31 on weekdays, with a peak day of 53. Including N/A-term postings, the judge would handle roughly 40 postings a day, and the whole season is about 3,800 postings.

![About 25 new postings a day now, vs about 60 at the September peak](images/new-postings-per-week.png)

*Simplify listings.json as of Nov 30, 2026 · date_posted = when Simplify added the role · US matching approximate*

![Workday hosts about half the links; Greenhouse, Lever and Ashby only 14%](images/apply-link-hosts.png)

*Simplify listings.json as of Nov 30, 2026 · apply-link host of 3,764 postings*

So the Workday fetcher came first, and a generic page-text fallback covers most of the custom-site quarter.

Where a strict rule would silently drop good postings:

| Field | What the data shows | Rule |
|---|---|---|
| sponsorship | "Other" on all 3,764 matching rows; only 44 of 17,626 rows flagged anywhere | Ignore it; read the description |
| terms | 2,665 rows since July are ["N/A"] (771 Software, 1,152 AI/ML/Data), including real summer roles | N/A = unknown; the judge extracts the term; reject only an explicit other term |
| category | 279 software-looking Summer 2027 roles filed under Hardware, Quant or Product; a leftover "Software Engineering" category | Never reject on category alone; combine it with the title (see Filter design) |
| active | 49 of 295 SWE/AI rows added in the two weeks before Nov 30 were already inactive, usually within a day | Don't filter; a live job page is the signal |
| locations | 772 distinct free-text strings ("NYC", "SF", bare state names, "Remote in USA"; "Georgia" and "Washington" are ambiguous) | Block known non-US places; keep unknowns; keep if any location could be in the US |

## Pipeline

```mermaid
flowchart LR
    A["1. Download<br/>listings.json<br/>skip if unchanged (304)"] --> B["2. Store + rules<br/>upsert all, mark closed<br/>drop definite misfits"]
    B --> C["3. Descriptions<br/>new postings only<br/>API per ATS, else page text"]
    C --> D["4. Judge<br/>sponsorship text rule,<br/>then LLM with quoted evidence"]
    D --> E["5. Digest<br/>HTML page + notification"]
    B --> S[("SQLite store<br/>never delete")]
    C --> S
    D --> S
    S --> E
```

Each step writes to the store before the next one reads from it, so a failed run picks up where it stopped on the next run.

- **When it runs.** Planned: a cron job at 8:30 am Pacific. Built: a Windows scheduled task that runs at 8:30 am, or at the first sign-in or unlock after 8:30 if the laptop was asleep then (a laptop waking from sleep counts as an unlock). Nothing runs before 8:30. A date file stops later unlocks from running it again, and a run that ends with errors is retried at the next unlock.
- **Separate programs.** Each step is its own script, and `orchestrator.py` runs them in order. The judge can be re-run with a new prompt without downloading or fetching anything again.
- **Caps.** Up to 100 description fetches and 50 judged postings per run, newest first. Leftovers wait for the next run.
- **No backlog.** The 17,756 postings stored by the first ingest keep only their rules verdict; only postings first seen after it are fetched and judged.
- **The digest.** A dated HTML page (plus the same as text) with postings to read, maybes grouped by why, pages to check by hand, and a collapsed list of what was hidden and why. A Windows notification at the end of each run gives the counts and opens the page.
- **job-search-keeper.** Planned: the keeper pulls new verdicts with a cursor, so days without opening it lose nothing and show nothing twice. Not built in v1; the digest stands in for it.
- **No separate analysis step.** Analysis queries the same store; `stats.py` reports daily numbers from the database and the log.

## Filter design

The filter has two stages. Simple rules remove only definite mismatches; an LLM judge decides everything else and must quote the sentence it relied on.

### Stage 1: rules (free, deterministic)

Run on every listing during ingest ([rules.py](../rules.py)):

- **Term.** Reject an explicit non-Summer-2027 term. ["N/A"] counts as unknown and passes through.
- **Location.** Reject only when every location is clearly outside the US (ends in "Canada", "UK", or a known country). Unknown or ambiguous values pass; a posting stays if any one of its locations could be in the US.
- **Non-software title.** Planned: no category rule. Built: reject a Hardware, Product or Quant posting only when its title also has no software word (software, developer, data, ML, AI, platform, systems, ...), so software roles filed under those categories still pass.
- **Data science and analyst roles.** Added in v1: in the AI/ML/Data category, reject titles that name a data science or analyst role (Data Science Intern, Data Analyst Intern, Business Intelligence, Analytics) unless the title also names engineering or ML work (Analytics Engineer, Data Science / Software Engineering). Other categories are left alone, because banks call software interns "Summer Analyst".
- No rules on `active` or `sponsorship`: the data shows both are unreliable.

### Stage 2: judge (candidate profile + the full description)

**Sponsorship text rule.** Before any LLM call, a text rule rejects a posting whose description has a sentence with both "sponsor" and "future", such as "must be authorized to work in the US without the need for sponsorship, now or at any time in the future". The candidate will need sponsorship after graduating, so these postings exclude them. Planned: a warning. Built: a deterministic reject, with the sentence stored as evidence.

**LLM judge.** The rest go to the model in batches of 5, with the candidate profile in [prompts/judge.md](../prompts/judge.md). The model reports facts as JSON; code turns them into a verdict, so thresholds can change without new LLM calls.

```jsonc
{
  "posting": 1,
  "readable": true,              // false for login pages, menus, empty templates
  "term": "Summer 2027 | other | unclear",
  "term_quote": "<exact sentence naming the other term>",
  "us_location": true,
  "work_auth": "blocked | warning | no_restriction_found",
  "work_auth_quote": "<exact sentence from the posting>",
  "ml_depth_required": false,
  "ml_depth_quote": "<exact sentence, if any>",
  "fit_score": 0,
  "role_type": "backend | full-stack | ML platform | ...",
  "reason": "<one line>"
}
```

The verdict is one of:

- **reject:** another term (only with a quote naming it), no US location, a work-authorization block, or required ML depth
- **maybe:** a work-authorization warning, an unclear term, a fit score below 50, or a quote that can't be found in the posting's own text
- **unreadable:** the stored text isn't a job description; listed in the digest to check by hand
- **keep:** everything else

Every quote is checked against its own posting's text before the code rejects on it, which guards against the model mixing up postings in a batch.

**Work authorization.** CPT is authorized by the school, not the employer, so very few postings mention it. The judge looks for exclusion language instead: US citizens only, security clearance, export control / ITAR. Later addition, not built: a company's H-1B filing history from public USCIS data as a supporting signal. The school's international student office has the final word on CPT; the tool only sorts postings.

**Hidden ML depth.** The judge separates required from preferred qualifications and flags PhD-only roles, expected publications, required ML research experience, and deep CV/RL work.

**Lean toward showing too much.** Missing a good job costs more than skimming a bad one, so low-confidence cases go in the "maybe" section instead of being dropped.

**Evaluation.** Planned: hand-label 40–50 postings before writing the judge, and turn "wrong call" corrections into labels. Built instead: `py judge.py --try <posting_id> ...` runs the current prompt on chosen postings without saving, for quick before/after comparisons. Every verdict is stored with a `filter_version`, so a new prompt or rule re-judges postings and can be compared with the old verdicts. The number to watch is still good jobs wrongly dropped, especially on work authorization.

## Storage

One SQLite file. Every listing is stored before any filtering, and each filter decision is a separate verdict row pointing to the posting.

Why SQLite: a single file, built into Python's standard library, with transactional upserts (`INSERT ... ON CONFLICT DO UPDATE`) for the daily diff and real SQL for analysis. Postgres only becomes worth it with several processes writing at once or with remote access.

Why store before filtering:

- **The diff:** otherwise a rejected posting looks new every morning and gets fetched and judged again, every day.
- **Re-scoring:** a new prompt can be run against old postings, including the rejected ones, which are where good jobs get wrongly dropped.
- **Recovery:** a posting with no verdict for the current `filter_version` is unfinished work, so a rate-limited run finishes the next day with no queue needed.
- **Analysis** needs every posting as the denominator, not just the ones that passed.

Schema as built ([db.py](../db.py)):

```
postings     (id, company, title, url, locations, terms, active, date_posted, first_seen, last_seen, closed_at)
descriptions (posting_id, status, content_hash, text_compressed, fetched_at)   -- status: ok, unreadable or gone
verdicts     (posting_id, stage, filter_version, decision, reason, score, evidence, created_at)   -- stage: rules or judge
```

The planned `labels` table wasn't built, since labeling was skipped.

**Descriptions** are kept as plain text, zlib-compressed, keyed by posting with a content hash, and only for postings that pass the rules stage. At roughly 4,000 postings a season, even an uncompressed worst case is well under 100 MB. Keeping them allows re-scoring and auditing verdicts.

**Never delete:** closed postings get a `closed_at` date. A posting is closed when it drops out of listings.json, Simplify marks it inactive (`active` false; most closed postings stay in the file this way), or its job page is gone. Closed postings are not fetched, judged or shown in the digest.

## Description fetchers

Workday, Greenhouse, Lever, Ashby and Oracle Cloud use their public JSON endpoints; every other site falls back to the page's visible text. Under 500 characters of text counts as unreadable. Fetches run on 6 worker threads, each pausing 1 second after a request.

Sites the fallback can't read yet: JavaScript-only career sites and some company-hosted Jibe, iCIMS, Taleo and Microsoft pages. These appear in the digest to check by hand, and `stats.py` counts them per site to show which readers are worth adding.

## LLM provider

Planned: Gemini Flash on the free tier first, Groq as backup, through an OpenAI-compatible client so switching providers is a change of base URL and model name.

| Option | Free limit | Catch |
|---|---|---|
| Gemini API (Flash) | Standing free tier, doesn't expire; limits shown per project in AI Studio | Free-tier prompts are used to improve Google's products; free limits have been cut before |
| Groq | Free tier, no card; over the limit returns a 429, not a charge | Open-weight models only |
| OpenRouter :free | 20 requests/min; 50/day, or 1,000/day after a one-time $10 top-up | 50/day is too tight once tests get re-run |
| GitHub Models | Free, rate-limited with any GitHub account | Tight per-request token caps |
| Local (Ollama) | Unlimited and private | Small models are weaker at catching subtle exclusion wording |

Built: Claude Haiku through the Claude Code command line (`claude -p` with a JSON schema for the reply), using a Claude subscription's allowance with no API key. On Dec 7, 2026, Gemini's free tier failed 8 of 10 calls with 503 errors and took about 190 seconds per call. The OpenAI-compatible path is still there: `LLM_PROVIDER=openai-compatible` with `LLM_BASE_URL`, `LLM_MODEL` and `LLM_API_KEY`.

## What changed from the first sketch

The hand-drawn sketch (Source → scraper → database → job-search-keeper) shrank to its core:

| Original sketch | Now | Why |
|---|---|---|
| Poll Greenhouse / Ashby boards directly | Simplify's listings.json | Coverage is solved; the hard part is the company list, which Simplify already has |
| Scraper | Description fetcher only | Simplify handles discovery; descriptions are still needed for the judge |
| Database "can be a simple file" | SQLite | Upserts for the daily diff, safe writes, SQL for analysis |
| Poll every few minutes; Postgres job queue; scheduler | One run a day, at 8:30 or the first unlock after | A daily digest is enough; the load is trivial |
| Alerts within minutes | Daily digest page and a notification | Daily batch; nothing to push |
| Filtering implicit | Two-stage filter | Filtering is the actual problem |
| Watcher pushes to job-search-keeper | Keeper pulls new verdicts with a cursor (not built yet) | Nothing missed or duplicated when the keeper isn't opened for days |
| Separate step to update analysis data | Query the same database | A second copy would drift |
| Trust Simplify's category / active / sponsorship fields | Ignore active and sponsorship; use category only together with the title | The data shows all three are unreliable on their own |
| "Easy" ATS APIs first | Workday adapter first | Workday is about half the links |

## Status at v1 and open items

- [ ] Hand-label 40–50 postings (skipped; prompt iteration uses `judge.py --try`)
- [x] Judge prompt and JSON output
- [x] Ingest: download with ETag, upsert into SQLite, rules-stage verdicts, closed detection
- [x] Description fetchers: Workday, Greenhouse, Lever, Ashby, Oracle Cloud, then a page-text fallback
- [x] Digest page and notification
- [ ] job-search-keeper integration (cursor; corrections become labels)
- [x] Daily stats (`stats.py`)
- [ ] Analysis queries (time open, exclusion rates, which sources post first)

Open questions:

- Coverage: what share of the companies applied to this cycle appear in listings.json? Note LinkedIn-only roles from real employers, and add direct feeds only for those companies.
- Which unreadable sites are worth a dedicated reader, judging by the per-site counts in `stats.py`.
- Whether 50 judged postings a run is enough on busy days, or the oldest leftovers go unjudged.
