"""Search service: the single entry point that both the CLI and the REST API call.

Steps: candidates (DBLP venue membership + OpenAlex enrichment, from cache)
       -> ranking (BM25 -> embeddings -> RRF)  -> top-k Papers with BibTeX.
"""

import json
import sqlite3
import time
from dataclasses import dataclass, field

from app.config import settings
from app.models import Paper, SearchRequest
from app.services import cache, openalex
from app.services.access import access_status
from app.services.bibtex import to_bibtex
from app.services.embeddings import Embedder
from app.services.openalex import OpenAlexClient, OpenAlexWork
from app.services.ranking import rank_papers
from app.services.venues import Venue, get_registry


class TooManyUncachedError(RuntimeError):
    pass


@dataclass
class SearchResult:
    papers: list[Paper]
    stats: dict = field(default_factory=dict)


def search(req: SearchRequest, conn: sqlite3.Connection | None = None, embedder: Embedder | None = None,
           client: OpenAlexClient | None = None) -> SearchResult:
    t0 = time.perf_counter()
    conn = conn or cache.connect()
    if embedder is None:
        from app.services.embeddings import GeminiEmbedder
        embedder = GeminiEmbedder()
    venues = get_registry().venues_for(req.domain, req.venues)

    candidates = load_candidates(conn, venues, req.year_from, req.year_to, client)
    if req.open_access_only:
        candidates = [p for p in candidates if p.is_free_to_read]
    papers, rstats = rank_papers(conn, embedder, req.query_text, candidates,
                                 req.max_results, req.sort, settings.max_embedded)
    for p in papers:
        p.bibtex = to_bibtex(p)
    return SearchResult(papers, {
        "venues": [v.short_name for v in venues],
        "candidates": rstats.candidates,
        "bm25_hits": rstats.bm25_hits,
        "embedded_new_texts": rstats.embedded_new,
        "ranking": rstats.ranking,
        "warning": rstats.warning,
        "openalex_calls": client.calls if client else 0,
        "seconds": round(time.perf_counter() - t0, 2),
    })


def load_candidates(conn: sqlite3.Connection, venues: list[Venue], year_from: int, year_to: int,
                    client: OpenAlexClient | None = None) -> list[Paper]:
    """Every DBLP paper of `venues` in the year range, enriched from the OpenAlex cache.

    DOIs not yet cached are fetched first (at most settings.max_candidates per search; above that,
    warm the cache with `python -m app.services.openalex ...` so a single search never runs up costs).
    """
    by_key = {v.key: v for v in venues}
    keys = list(by_key)
    rows = conn.execute(
        f"SELECT * FROM dblp_papers WHERE year BETWEEN ? AND ? AND venue_key IN ({','.join('?' * len(keys))})",
        [year_from, year_to, *keys]).fetchall()

    dois = [r["doi"] for r in rows if r["doi"]]
    cached = openalex.get_cached(conn, dois)
    uncached = [d for d in dois if d not in cached]
    if len(uncached) > settings.max_candidates:
        raise TooManyUncachedError(
            f"{len(uncached)} papers are not in the OpenAlex cache yet (limit {settings.max_candidates} per search). "
            f"Warm the cache first: python -m app.services.openalex --venues {' '.join(keys)} "
            f"--years {year_from}-{year_to}")
    works = openalex.enrich(conn, dois, client) if uncached else cached
    return [row_to_paper(r, by_key[r["venue_key"]], works.get(r["doi"]) if r["doi"] else None) for r in rows]


def row_to_paper(row: sqlite3.Row, venue: Venue, work: OpenAlexWork | None) -> Paper:
    free, source, oa_url = access_status(row["doi"], work)
    return Paper(
        openalex_id=work.openalex_id if work else None,
        doi=row["doi"],
        dblp_key=row["dblp_key"],
        title=row["title"],
        authors=json.loads(row["authors"]),
        venue_key=venue.key,
        venue_name=venue.name,
        venue_short=venue.short_name,
        venue_type=venue.type,
        year=row["year"],
        volume=row["volume"],
        number=row["number"],
        pages=row["pages"],
        abstract=work.abstract if work else None,
        abstract_source="openalex" if work and work.abstract else None,
        is_free_to_read=free,
        access_source=source,
        oa_url=oa_url,
        landing_url=(work.landing_url if work and work.landing_url else
                     f"https://doi.org/{row['doi']}" if row["doi"] else None),
        dblp_url=f"https://dblp.org/rec/{row['dblp_key']}",
        match_type="doi" if work else "none",
    )
