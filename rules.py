"""Basic rules filter: reject only postings that are definitely not a fit.

Anything uncertain passes through to the LLM judge.
"""

import re

RULES_VERSION = 3

TARGET_TERM = "summer 2027"
UNKNOWN_TERMS = {"", "n/a"}

NON_US = {
    "canada", "can", "uk", "united kingdom", "germany", "france", "switzerland",
    "spain", "india", "singapore", "belgium", "netherlands", "denmark",
    "ireland", "hungary", "poland", "australia", "china", "hong kong",
    "south america", "united arab emirates",
}

NON_SOFTWARE_CATEGORIES = {"Hardware", "Product", "Quant"}

SOFTWARE_WORDS = re.compile(
    r"\b(software|swe|sde|developer|develop|programmer|programming|coding|computer science|"
    r"data|machine learning|ml|ai|platform|backend|back-end|back end|frontend|front-end|"
    r"full[- ]?stack|cloud|devops|infrastructure|systems|web|mobile|app|api|tools|automation)\b",
    re.IGNORECASE,
)

# Simplify's data category: the old name is still on a few listings
DATA_CATEGORIES = {"AI/ML/Data", "Data Science, AI & Machine Learning"}

DATA_ROLE_WORDS = re.compile(
    r"\b(data scien\w*|analysts?|analytics|business intelligence|decision science|statistics|insights)\b",
    re.IGNORECASE,
)

ENGINEERING_WORDS = re.compile(
    r"\b(engineer\w*|software|swe|sde|developer|programmer|programming|platform|infrastructure|"
    r"backend|back-end|full[- ]?stack|devops|cloud|machine learning|ml)\b",
    re.IGNORECASE,
)


def term_check(terms):
    """Return a reject reason, or None if the term is Summer 2027 or unknown."""
    known = [t for t in terms if t.strip().lower() not in UNKNOWN_TERMS]
    if not known:
        return None
    if any(TARGET_TERM in t.lower() for t in known):
        return None
    return "term: " + ", ".join(known)


def country_of(location):
    """'Toronto, ON, Canada' -> 'canada', 'Remote in UK' -> 'uk'."""
    last = location.split(",")[-1].strip().lower()
    last = last.removeprefix("remote in ").strip()
    if "united arab emirates" in last:
        return "united arab emirates"
    return last


def location_check(locations):
    """Return a reject reason only if every location is clearly outside the US."""
    if not locations:
        return None
    if all(country_of(loc) in NON_US for loc in locations):
        return "location: " + "; ".join(locations)
    return None


def title_check(category, title):
    """Return a reject reason for a non-software category with a non-software title.

    Simplify files some software roles under Hardware, Product or Quant, so the
    category alone isn't enough: the title must also have no software word.
    """
    if category not in NON_SOFTWARE_CATEGORIES:
        return None
    if SOFTWARE_WORDS.search(title or ""):
        return None
    return f"title: {category}, {title}"


def data_role_check(category, title):
    """Return a reject reason for a data science or analyst role, such as "Data Analyst Intern".

    Only the data category is checked: in Software, "Summer Analyst" is often a
    bank's name for a software intern. A title that also names engineering or ML
    work ("Analytics Engineer", "Data Science / Software Engineering") passes.
    """
    if category not in DATA_CATEGORIES:
        return None
    title = title or ""
    if not DATA_ROLE_WORDS.search(title):
        return None
    if ENGINEERING_WORDS.search(title):
        return None
    return f"data role: {title}"


def rules_verdict(row):
    """Return (decision, reason) for one listing from listings.json."""
    reason = (
        term_check(row.get("terms") or [])
        or location_check(row.get("locations") or [])
        or title_check(row.get("category"), row.get("title"))
        or data_role_check(row.get("category"), row.get("title"))
    )
    if reason:
        return "reject", reason
    return "pending_judge", None


# Sentences end at a line break, or at . ! ? followed by a capital letter, so "U.S. now" stays
# in one sentence. A plain split keeps this linear: some pages are 500,000 characters on one line.
SENTENCE_BREAK = re.compile(r"\n|(?<=[.!?])\s+(?=[A-Z])")
FUTURE = re.compile(r"\bfuture\b")


def sponsorship_check(text):
    """Return the description's sentence that rules out sponsorship now or in the future, or None.

    Matches "sponsor" and "future" in one sentence, in either order: "without the need for employment
    sponsorship, now or at any time in the future", "without future visa sponsorship requirements".
    The candidate is on F-1 and will need sponsorship after graduation, so these postings exclude them.
    """
    for sentence in SENTENCE_BREAK.split(text):
        lowered = sentence.lower()
        if "sponsor" not in lowered or not FUTURE.search(lowered):
            continue
        # Pages that are really site code (Microsoft's) carry the application form's
        # sponsorship question; a question isn't a requirement
        if "{" in sentence or "}" in sentence:
            continue
        return " ".join(sentence.split())
    return None
