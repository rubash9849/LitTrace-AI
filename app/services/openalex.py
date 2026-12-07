"""OpenAlex enrichment: abstract, open-access status, authors and links for DBLP papers, by DOI.

Facts checked against the live API on Dec 4, 2026:
  * Batch lookup: GET /works?filter=doi:A|B|...  (up to 100 DOIs, per_page=100) costs 1 "list" credit
    ($0.0001). Free key budget: $1/day = 10,000 credits; 30 requests/second.
  * `select=` limits the returned fields.
  * Abstracts come as `abstract_inverted_index` (rebuilt in abstracts.py).
  * Full-text search (`search=`) costs $0.001 per call; with a cache connection each distinct
    search is paid for once (table openalex_searches).

The API key travels in the URL (?api_key=...), so we never let a URL reach logs or error messages.

Run:  python -m app.services.openalex --domain cs_education --years 2020-2026
"""

import json
import logging
import sqlite3
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

import httpx

from app.config import settings
from app.services import cache
from app.services.abstracts import rebuild_abstract
from app.services.venues import Venue

BASE_URL = "https://api.openalex.org"
SELECT = ("id,doi,title,publication_year,type,authorships,abstract_inverted_index,"
          "open_access,primary_location,best_oa_location")
BATCH_SIZE = 100
MAX_RETRIES = 3

log = logging.getLogger(__name__)
# httpx logs every request URL at INFO level — that URL contains the API key. Keep it quiet.
logging.getLogger("httpx").setLevel(logging.WARNING)


def normalize_doi(doi: str | None) -> str | None:
    """'https://doi.org/10.1145/ABC' / 'doi:10.1145/abc' -> '10.1145/abc'."""
    if not doi:
        return None
    d = doi.strip().lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "doi:"):
        if d.startswith(prefix):
            d = d[len(prefix):]
    return d or None


@dataclass
class OpenAlexWork:
    doi: str
    openalex_id: str
    title: str | None
    year: int | None
    authors: list[str]
    abstract: str | None  # None = OpenAlex has no abstract ("Abstract unavailable")
    is_oa: bool
    oa_status: str | None
    oa_url: str | None
    landing_url: str | None
    pdf_url: str | None
    source_name: str | None
    work_type: str | None
    raw_extra: dict = field(default_factory=dict)  # room for later fields without a schema change


def parse_work(w: dict) -> OpenAlexWork:
    oa = w.get("open_access") or {}
    primary = w.get("primary_location") or {}
    best = w.get("best_oa_location") or {}
    return OpenAlexWork(
        doi=normalize_doi(w.get("doi")) or "",
        openalex_id=(w.get("id") or "").removeprefix("https://openalex.org/"),
        title=w.get("title"),
        year=w.get("publication_year"),
        authors=[a["author"]["display_name"] for a in w.get("authorships") or []
                 if (a.get("author") or {}).get("display_name")],
        abstract=rebuild_abstract(w.get("abstract_inverted_index")),
        is_oa=bool(oa.get("is_oa")),
        oa_status=oa.get("oa_status"),
        oa_url=oa.get("oa_url"),
        landing_url=primary.get("landing_page_url"),
        pdf_url=best.get("pdf_url") or primary.get("pdf_url"),
        source_name=(primary.get("source") or {}).get("display_name"),
        work_type=w.get("type"),
    )


class OpenAlexError(RuntimeError):
    """Raised on API failure. Its message never contains the request URL (which holds the key)."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class OpenAlexClient:
    def __init__(self, api_key: str | None = None, http: httpx.Client | None = None,
                 conn: sqlite3.Connection | None = None):
        key = api_key or (settings.openalex_api_key.get_secret_value() if settings.openalex_api_key else None)
        if not key:
            raise OpenAlexError("OPENALEX_API_KEY is not set (see .env.example)")
        self._key = key
        self._http = http or httpx.Client(base_url=BASE_URL, timeout=60)
        self._conn = conn  # optional: cache searches in SQLite
        self.calls = 0
        self.cost_usd = 0.0
        self.cache_hits = 0

    def _get(self, path: str, params: dict, allow_404: bool = False) -> dict | None:
        params = {**params, "api_key": self._key}
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                r = self._http.get(path, params=params)
            except httpx.HTTPError as e:  # network error: message may include the URL -> don't pass it on
                err = f"network error ({type(e).__name__})"
            else:
                self.calls += 1
                self.cost_usd += float(r.headers.get("x-ratelimit-cost-usd", 0) or 0)
                if r.status_code == 200:
                    return r.json()
                if r.status_code == 404 and allow_404:
                    return None
                err = f"HTTP {r.status_code}"
                if r.status_code not in (429, 500, 502, 503, 504):
                    break  # not worth retrying
            if attempt < MAX_RETRIES:
                time.sleep(2 ** attempt)
        raise OpenAlexError(f"OpenAlex {path} failed: {err}")

    def works_by_dois(self, dois: list[str]) -> dict[str, dict]:
        """Raw work JSON keyed by normalized DOI. DOIs OpenAlex doesn't know are simply absent."""
        wanted = sorted({d for d in (normalize_doi(x) for x in dois) if d})
        found: dict[str, dict] = {}
        # '|' and ',' are filter syntax; such DOIs (very rare) are looked up one by one (free).
        simple = [d for d in wanted if "|" not in d and "," not in d]
        odd = [d for d in wanted if d not in simple]
        for i in range(0, len(simple), BATCH_SIZE):
            batch = simple[i:i + BATCH_SIZE]
            data = self._get("/works", {"filter": "doi:" + "|".join(batch),
                                        "per_page": BATCH_SIZE, "select": SELECT})
            for w in data.get("results", []):
                d = normalize_doi(w.get("doi"))
                if d:
                    found[d] = w
        for d in odd:
            w = self.work_by_doi(d)
            if w:
                found[d] = w
        return found

    def work_by_doi(self, doi: str) -> dict | None:
        """Single-record lookup (free). None if OpenAlex has no work with this DOI."""
        d = normalize_doi(doi)
        return self._get(f"/works/doi:{d}", {"select": SELECT}, allow_404=True) if d else None

    def _search(self, params: dict) -> list[dict]:
        """GET /works with `search=` ($0.001). Served from the cache when the exact same search was made before."""
        request = json.dumps(params, sort_keys=True, ensure_ascii=False)  # the key is added later, in _get
        if self._conn is not None:
            row = self._conn.execute("SELECT data FROM openalex_searches WHERE request = ?", (request,)).fetchone()
            if row:
                self.cache_hits += 1
                return json.loads(row["data"])
        results = (self._get("/works", params) or {}).get("results", [])
        if self._conn is not None:
            with self._conn:
                self._conn.execute("INSERT OR REPLACE INTO openalex_searches VALUES (?,?,?)",
                                   (request, json.dumps(results, ensure_ascii=False), _now()))
        return results

    def search_title(self, title: str, n: int = 5) -> list[dict]:
        """Full-text search on a title. Best matches first, as ranked by OpenAlex."""
        return self._search({"search": title, "per_page": n, "select": SELECT})

    def search_works(self, query: str, year_from: int | None = None, year_to: int | None = None,
                     n: int = 10, select: str = SELECT) -> list[dict]:
        """Full-text search with an optional publication-year range (used as an LLM's search tool)."""
        params = {"search": query, "per_page": n, "select": select}
        if year_from or year_to:
            params["filter"] = f"publication_year:{year_from or ''}-{year_to or ''}"
        return self._search(params)


# ---------------------------------------------------------------- cache-backed enrichment

def get_cached(conn: sqlite3.Connection, dois: list[str]) -> dict[str, OpenAlexWork | None]:
    """Cached lookups. Value None = we asked before and OpenAlex had no record."""
    out: dict[str, OpenAlexWork | None] = {}
    for i in range(0, len(dois), 500):
        chunk = dois[i:i + 500]
        q = f"SELECT doi, found, data FROM openalex_works WHERE doi IN ({','.join('?' * len(chunk))})"
        for row in conn.execute(q, chunk):
            out[row["doi"]] = OpenAlexWork(**json.loads(row["data"])) if row["found"] else None
    return out


def enrich(conn: sqlite3.Connection, dois: list[str], client: OpenAlexClient | None = None
           ) -> dict[str, OpenAlexWork | None]:
    """OpenAlex record for every DOI: from cache, fetching (and caching) only the missing ones."""
    dois = sorted({d for d in (normalize_doi(x) for x in dois) if d})
    result = get_cached(conn, dois)
    missing = [d for d in dois if d not in result]
    if missing:
        client = client or OpenAlexClient()
        raw = client.works_by_dois(missing)
        now = _now()
        with conn:
            for d in missing:
                work = parse_work(raw[d]) if d in raw else None
                conn.execute("INSERT OR REPLACE INTO openalex_works VALUES (?,?,?,?)",
                             (d, work is not None, json.dumps(asdict(work), ensure_ascii=False) if work else None, now))
                result[d] = work
        log.info("OpenAlex: fetched %d DOIs (%d found)", len(missing), len(raw))
    return result


def dois_for_venues(conn: sqlite3.Connection, venues: list[Venue], year_from: int, year_to: int) -> list[str]:
    keys = [v.key for v in venues]
    q = (f"SELECT doi FROM dblp_papers WHERE doi IS NOT NULL AND year BETWEEN ? AND ? "
         f"AND venue_key IN ({','.join('?' * len(keys))})")
    return [r["doi"] for r in conn.execute(q, [year_from, year_to, *keys])]


def main() -> None:
    import argparse

    from app.services.venues import get_registry

    ap = argparse.ArgumentParser(description="Fill the OpenAlex cache for venues and years.")
    ap.add_argument("--domain")
    ap.add_argument("--venues", nargs="*")
    ap.add_argument("--years", default="2020-2026", help="e.g. 2022-2026")
    args = ap.parse_args()
    y0, y1 = (int(y) for y in args.years.split("-"))

    venues = get_registry().venues_for(args.domain, args.venues)
    conn = cache.connect()
    dois = dois_for_venues(conn, venues, y0, y1)
    client = OpenAlexClient()
    t0 = time.perf_counter()
    works = enrich(conn, dois, client)
    found = [w for w in works.values() if w]
    print(f"{len(dois)} DOIs from DBLP ({', '.join(v.short_name for v in venues)}, {y0}-{y1})")
    print(f"  found in OpenAlex: {len(found)}   not found: {len(works) - len(found)}")
    print(f"  with abstract:     {sum(w.abstract is not None for w in found)}")
    print(f"  OpenAlex OA flag:  {sum(w.is_oa for w in found)}")
    print(f"  API calls: {client.calls}   cost: ${client.cost_usd:.4f}   time: {time.perf_counter() - t0:.1f}s")


if __name__ == "__main__":
    main()
