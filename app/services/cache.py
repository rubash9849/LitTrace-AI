"""SQLite cache: one local database file holding everything fetched from DBLP / OpenAlex.

Fetch once, then serve from here. The file lives in data/ (git-ignored).
"""

import sqlite3
from pathlib import Path

from app.config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- One row per DBLP record that belongs to a configured venue.
CREATE TABLE IF NOT EXISTS dblp_papers (
    dblp_key   TEXT PRIMARY KEY,   -- e.g. conf/icer/ReevesCM24
    venue_key  TEXT NOT NULL,      -- our key from venues.yaml, e.g. icer
    title      TEXT NOT NULL,
    authors    TEXT NOT NULL,      -- JSON list of names
    year       INTEGER,
    track      TEXT,               -- DBLP booktitle / journal value
    number     TEXT,
    volume     TEXT,
    pages      TEXT,
    n_pages    INTEGER,            -- NULL when unknown or article-numbered
    doi        TEXT,               -- lower-case, no https://doi.org/ prefix; NULL if DBLP has none
    ee         TEXT NOT NULL       -- JSON list of electronic-edition links
);
CREATE INDEX IF NOT EXISTS idx_dblp_venue_year ON dblp_papers (venue_key, year);
CREATE INDEX IF NOT EXISTS idx_dblp_doi ON dblp_papers (doi);

-- OpenAlex lookups by DOI. found = 0 remembers "OpenAlex has no record" so we never re-ask.
CREATE TABLE IF NOT EXISTS openalex_works (
    doi        TEXT PRIMARY KEY,   -- lower-case, no prefix
    found      INTEGER NOT NULL,
    data       TEXT,               -- JSON of OpenAlexWork (compact, not the raw response)
    fetched_at TEXT NOT NULL
);

-- OpenAlex search responses ($0.001 per search), so repeating the same search is free.
-- request = JSON of the query parameters (never the API key); data = JSON list of results.
CREATE TABLE IF NOT EXISTS openalex_searches (
    request    TEXT PRIMARY KEY,
    data       TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);

-- Embedding vectors (float32 bytes). item_id = dblp_key for papers, "q:<sha1>" for queries.
CREATE TABLE IF NOT EXISTS embeddings (
    item_id TEXT NOT NULL,
    model   TEXT NOT NULL,
    dim     INTEGER NOT NULL,
    vector  BLOB NOT NULL,
    PRIMARY KEY (item_id, model, dim)
);
"""


def default_db_path() -> Path:
    return settings.data_dir / "littrace.sqlite"


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = path or default_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None
