"""Verify one claimed citation (from any system) against OpenAlex + DBLP.

Labels (checked in this order):
  not_found       no OpenAlex work matches the title (similarity >= 90). Possibly fabricated —
                  only a human review can confirm that.
  wrong_venue     the paper exists but is not in DBLP's list for any requested venue
  wrong_year      the paper is at a requested venue but its year is outside the requested range
  wrong_metadata  the paper is right, but the claimed DOI is wrong or no claimed author matches
  correct         exists, requested venue, year in range, metadata consistent
"""

import json
import re
import sqlite3
import unicodedata
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from app.services.openalex import OpenAlexClient, normalize_doi
from app.services.venues import Venue

MATCH = 90
BORDERLINE = 80
SAME_TITLE_IN_DBLP = 95


@dataclass
class Claimed:
    title: str
    authors: list[str] = field(default_factory=list)
    venue: str | None = None
    year: int | None = None
    doi: str | None = None


@dataclass
class Verdict:
    label: str
    score: float  # best title similarity found
    method: str | None  # "doi" | "title" | None
    matched_title: str | None = None
    matched_doi: str | None = None
    actual_year: int | None = None
    actual_venue: str | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def needs_review(self) -> bool:
        return self.label == "not_found" or BORDERLINE <= self.score < MATCH


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return " ".join(re.findall(r"[a-z0-9]+", text))


def title_score(a: str | None, b: str | None) -> float:
    """token_set_ratio tolerates subtitles/word order, but a very short title would match anything
    that contains its words, so when lengths differ a lot we fall back to the plain ratio."""
    if not a or not b:
        return 0.0
    a, b = _fold(a), _fold(b)
    ta, tb = len(a.split()), len(b.split())
    if min(ta, tb) / max(ta, tb, 1) < 0.5:
        return fuzz.ratio(a, b)
    return fuzz.token_set_ratio(a, b)


def surnames(names: list[str]) -> set[str]:
    return {_fold(n).split()[-1] for n in names if _fold(n)}


class Verifier:
    def __init__(self, conn: sqlite3.Connection, client: OpenAlexClient):
        self.conn = conn
        self.client = client

    def _dblp_by_doi(self, doi: str | None):
        if not doi:
            return None
        return self.conn.execute("SELECT * FROM dblp_papers WHERE doi = ?", (doi,)).fetchone()

    def _dblp_by_title(self, title: str, venue_keys: list[str]):
        q = f"SELECT * FROM dblp_papers WHERE venue_key IN ({','.join('?' * len(venue_keys))})"
        best, best_s = None, 0.0
        folded = _fold(title)
        for row in self.conn.execute(q, venue_keys):
            s = fuzz.ratio(folded, _fold(row["title"]))
            if s > best_s:
                best, best_s = row, s
        return best if best_s >= SAME_TITLE_IN_DBLP else None

    def verify(self, c: Claimed, venues: list[Venue], year_from: int, year_to: int) -> Verdict:
        venue_keys = [v.key for v in venues]
        work, method, score = None, None, 0.0
        claimed_doi = normalize_doi(c.doi)

        # 1) DOI lookup (free); accept only if the title agrees
        if claimed_doi:
            w = self.client.work_by_doi(claimed_doi)
            if w:
                s = title_score(c.title, w.get("title"))
                score = max(score, s)
                if s >= MATCH:
                    work, method = w, "doi"
        # 2) title search
        if work is None and c.title:
            for w in self.client.search_title(c.title):
                s = title_score(c.title, w.get("title"))
                if s > score:
                    score = s
                if s >= MATCH and work is None:
                    work, method = w, "title"
        if work is None:
            return Verdict("not_found", round(score, 1), None)

        doi = normalize_doi(work.get("doi"))
        v = Verdict("correct", round(score, 1), method, work.get("title"), doi, work.get("publication_year"))
        # venue: DBLP is the source of truth
        row = self._dblp_by_doi(doi)
        if row is None or row["venue_key"] not in venue_keys:
            row = self._dblp_by_title(work.get("title") or c.title, venue_keys) or row
        if row is not None:
            v.actual_venue, v.actual_year = row["venue_key"], row["year"]
        else:
            v.actual_venue = ((work.get("primary_location") or {}).get("source") or {}).get("display_name")
        if row is None or row["venue_key"] not in venue_keys:
            v.label = "wrong_venue"
            return v
        if v.actual_year is None or not (year_from <= v.actual_year <= year_to):
            v.label = "wrong_year"
            return v
        # metadata
        if claimed_doi and doi and claimed_doi != doi:
            v.notes.append(f"claimed DOI {claimed_doi} != {doi}")
        actual_authors = json.loads(row["authors"]) if row is not None else []
        if c.authors and not (surnames(c.authors) & surnames(actual_authors)):
            v.notes.append("no claimed author surname matches")
        if c.year and v.actual_year and c.year != v.actual_year:
            v.notes.append(f"claimed year {c.year} != {v.actual_year}")  # informational only
        if any(n.startswith(("claimed DOI", "no claimed author")) for n in v.notes):
            v.label = "wrong_metadata"
        return v
