import sqlite3
from pathlib import Path

DB_FILE = Path(__file__).parent / "data" / "watcher.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS postings (
    id          TEXT PRIMARY KEY,
    company     TEXT,
    title       TEXT,
    url         TEXT,
    locations   TEXT,
    terms       TEXT,
    active      INTEGER,
    date_posted INTEGER,
    first_seen  TEXT,
    last_seen   TEXT,
    closed_at   TEXT
);

CREATE TABLE IF NOT EXISTS verdicts (
    posting_id     TEXT,
    stage          TEXT,
    filter_version INTEGER,
    decision       TEXT,
    reason         TEXT,
    score          REAL,
    evidence       TEXT,
    created_at     TEXT,
    PRIMARY KEY (posting_id, stage)
);

CREATE TABLE IF NOT EXISTS descriptions (
    posting_id      TEXT PRIMARY KEY,
    status          TEXT,     -- ok, unreadable or gone
    content_hash    TEXT,
    text_compressed BLOB,     -- zlib-compressed UTF-8 text
    fetched_at      TEXT
);
"""


def connect():
    DB_FILE.parent.mkdir(exist_ok=True)
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn