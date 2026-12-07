"""Read venue membership from the DBLP XML release (data/dblp/dblp.xml.gz).

Why the file and not the API: since Dec 2026 the DBLP website/API sits behind a bot check that
blocks scripts. DBLP publishes the full data as one XML file for exactly this kind of use.

How it works:
  * The file is ~1.1 GB gzipped (~5 GB of XML), so we stream it in chunks through Python's
    built-in XML parser and never hold the whole tree in memory.
  * DBLP writes special characters as named entities (&uuml;). Their definitions are in dblp.dtd
    plus the standard HTML Latin-1 set; we give the parser that table.
  * Only records whose key prefix belongs to a configured venue are built; everything else is skipped.

Run:  python -m app.services.dblp      (imports all venues in configs/venues.yaml, ~1-2 min)
"""

import gzip
import hashlib
import html.entities
import json
import re
import sqlite3
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from app.config import settings
from app.services import cache
from app.services.venues import Venue, get_registry

RECORD_TAGS = {"article", "inproceedings"}
TEXT_FIELDS = {"title", "year", "booktitle", "journal", "number", "volume", "pages"}
LIST_FIELDS = {"author", "ee"}
CHUNK_SIZE = 1 << 20  # 1 MB


def default_dump_path() -> Path:
    return settings.data_dir / "dblp" / "dblp.xml.gz"


# ---------------------------------------------------------------- helpers

def load_entities(dtd_path: Path) -> dict[str, str]:
    """Named character entities: HTML 4 set + anything defined in dblp.dtd as "&#NNN;"."""
    table = {name: chr(cp) for name, cp in html.entities.name2codepoint.items()}
    for name, code in re.findall(r'<!ENTITY\s+(\w+)\s+"&#(\d+);"\s*>', dtd_path.read_text(encoding="latin-1")):
        table[name] = chr(int(code))
    return table


def count_pages(pages: str | None) -> int | None:
    """'546' -> 1, '2332-2354' -> 23, '52:1-52:24' -> 24. None if unknown or unparseable."""
    if not pages:
        return None
    p = pages.split(",")[-1].strip()
    m = re.fullmatch(r"(?:\d+:)?(\d+)\s*-\s*(?:\d+:)?(\d+)", p)
    if m:
        first, last = int(m.group(1)), int(m.group(2))
        return last - first + 1 if last >= first else None
    return 1 if re.fullmatch(r"\d+", p) else None


def clean_title(title: str) -> str:
    """DBLP ends every title with a period; drop it (but keep '...' and '?' / '!')."""
    t = " ".join(title.split())
    if t.endswith(".") and not t.endswith(".."):
        t = t[:-1]
    return t


def clean_author(name: str) -> str:
    """DBLP disambiguates homonyms with a 4-digit suffix: 'Lin Shi 0006' -> 'Lin Shi'."""
    return re.sub(r"\s+\d{4}$", "", " ".join(name.split()))


def doi_from_ee(ee: list[str]) -> str | None:
    for url in ee:
        m = re.match(r"https?://(?:dx\.)?doi\.org/(10\..+)$", url.strip(), re.IGNORECASE)
        if m:
            return m.group(1).lower()
    return None


# ---------------------------------------------------------------- record + parser

@dataclass
class DblpRecord:
    dblp_key: str
    venue_key: str
    title: str
    authors: list[str]
    year: int | None
    track: str | None
    number: str | None
    volume: str | None
    pages: str | None
    n_pages: int | None
    doi: str | None
    ee: list[str] = field(default_factory=list)

    @property
    def dblp_url(self) -> str:
        return f"https://dblp.org/rec/{self.dblp_key}"


def match_venue(raw: dict, venues: list[Venue]) -> str | None:
    """Our venue key for a raw DBLP record, or None if it belongs to no configured venue."""
    year = int(raw["year"]) if raw.get("year", "").isdigit() else None
    track = raw.get("booktitle") or raw.get("journal")
    for v in venues:
        if any(s.matches(raw["key"], track, raw.get("number"), year) for s in v.sources):
            return v.key
    return None


class _Collector:
    """Parser target: builds raw dicts for records whose key prefix we care about."""

    def __init__(self, prefixes: set[str], on_record: Callable[[dict], None]):
        self.prefixes = prefixes
        self.on_record = on_record
        self.rec: dict | None = None
        self.field: str | None = None  # field currently being read (title, author, ...)
        self.buf: list[str] = []

    def start(self, tag, attrs):
        if tag in RECORD_TAGS:
            key = attrs.get("key", "")
            wanted = "/".join(key.split("/")[:2]) in self.prefixes
            self.rec = {"key": key, "author": [], "ee": []} if wanted else None
        elif self.rec is not None and self.field is None and (tag in TEXT_FIELDS or tag in LIST_FIELDS):
            self.field, self.buf = tag, []
        # inline tags inside a title (<i>, <sub>, ...) just contribute their text

    def data(self, text):
        if self.field is not None:
            self.buf.append(text)

    def end(self, tag):
        if self.rec is None:
            return
        if tag == self.field:
            value = "".join(self.buf).strip()
            if tag in LIST_FIELDS:
                self.rec[tag].append(value)
            else:
                self.rec[tag] = value
            self.field = None
        elif tag in RECORD_TAGS:
            self.on_record(self.rec)
            self.rec = None

    def close(self):
        return None


class _HashingReader:
    """Wraps a binary file; every byte read also goes into a SHA-256 hash (release fingerprint)."""

    def __init__(self, f, hasher):
        self.f, self.hasher = f, hasher

    def read(self, n=-1):
        b = self.f.read(n)
        self.hasher.update(b)
        return b


def iter_records(dump_path: Path, dtd_path: Path, venues: list[Venue], hasher=None) -> Iterable[DblpRecord]:
    """Stream the dump and yield records that belong to `venues` and pass their page minimum.

    `hasher` (optional, e.g. hashlib.sha256()) receives the raw file bytes as they are read.
    """
    by_key = {v.key: v for v in venues}
    prefixes = {s.dblp_key for v in venues for s in v.sources}
    pending: list[dict] = []
    parser = ET.XMLParser(target=_Collector(prefixes, pending.append))
    parser.entity.update(load_entities(dtd_path))

    with open(dump_path, "rb") as raw_file:
        source = _HashingReader(raw_file, hasher) if hasher is not None else raw_file
        f = gzip.GzipFile(fileobj=source) if dump_path.suffix == ".gz" else source
        while chunk := f.read(CHUNK_SIZE):
            parser.feed(chunk)
            yield from _finish(pending, venues, by_key)
        parser.close()
        yield from _finish(pending, venues, by_key)


def _finish(pending: list[dict], venues: list[Venue], by_key: dict[str, Venue]) -> Iterable[DblpRecord]:
    for raw in pending:
        venue_key = match_venue(raw, venues)
        if venue_key is None or not raw.get("title"):
            continue
        n_pages = count_pages(raw.get("pages"))
        min_pages = by_key[venue_key].min_pages
        if min_pages is not None and n_pages is not None and n_pages < min_pages:
            continue  # poster / abstract
        yield DblpRecord(
            dblp_key=raw["key"],
            venue_key=venue_key,
            title=clean_title(raw["title"]),
            authors=[clean_author(a) for a in raw["author"]],
            year=int(raw["year"]) if raw.get("year", "").isdigit() else None,
            track=raw.get("booktitle") or raw.get("journal"),
            number=raw.get("number"),
            volume=raw.get("volume"),
            pages=raw.get("pages"),
            n_pages=n_pages,
            doi=doi_from_ee(raw["ee"]),
            ee=raw["ee"],
        )
    pending.clear()


# ---------------------------------------------------------------- import into SQLite

def import_dump(conn: sqlite3.Connection, dump_path: Path, dtd_path: Path, venues: list[Venue]) -> Counter:
    """Replace the cached DBLP records for `venues` with those in the dump. Returns counts per venue."""
    hasher = hashlib.sha256()
    counts: Counter = Counter()
    with conn:
        conn.executemany("DELETE FROM dblp_papers WHERE venue_key = ?", [(v.key,) for v in venues])
        for r in iter_records(dump_path, dtd_path, venues, hasher):
            conn.execute(
                "INSERT OR REPLACE INTO dblp_papers VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (r.dblp_key, r.venue_key, r.title, json.dumps(r.authors, ensure_ascii=False), r.year,
                 r.track, r.number, r.volume, r.pages, r.n_pages, r.doi, json.dumps(r.ee)),
            )
            counts[r.venue_key] += 1
        cache.set_meta(conn, "dblp_release_sha256", hasher.hexdigest())
        cache.set_meta(conn, "dblp_release_size", str(dump_path.stat().st_size))
        cache.set_meta(conn, "dblp_imported_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    return counts


def main() -> None:
    import time

    dump, dtd = default_dump_path(), default_dump_path().with_name("dblp.dtd")
    for p in (dump, dtd):
        if not p.exists():
            raise SystemExit(f"Missing {p}. Download it from https://dblp.org/xml/{p.name}")
    venues = list(get_registry().venues.values())
    conn = cache.connect()
    t0 = time.perf_counter()
    counts = import_dump(conn, dump, dtd, venues)
    print(f"Imported {sum(counts.values())} papers in {time.perf_counter() - t0:.0f}s "
          f"(DBLP release sha256 {cache.get_meta(conn, 'dblp_release_sha256')[:12]}...)")
    for v in venues:
        print(f"  {v.short_name:12s} {counts[v.key]:6d}")


if __name__ == "__main__":
    main()
