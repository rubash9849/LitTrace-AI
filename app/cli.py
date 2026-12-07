"""Command-line entry point.

Example:
  python -m app.cli search --domain cs_education --topic "students' trust in AI-generated code" \
      --years 2023-2026 --sort balanced
"""

import argparse
import json
import sys
import textwrap

from app.models import SearchRequest
from app.services.search import TooManyUncachedError, search


def _years(s: str) -> tuple[int, int]:
    a, _, b = s.partition("-")
    return int(a), int(b or a)


def _authors(names: list[str]) -> str:
    return ", ".join(names[:3]) + (" et al." if len(names) > 3 else "")


def print_results(result, show_bibtex: bool) -> None:
    if not result.papers:
        print("No matching papers. Try broader topic words, more venues or a wider year range.")
    for p in result.papers:
        print(f"\n{p.rank}. {p.title}")
        print(f"   {_authors(p.authors)} · {p.venue_short} {p.year}" + (f" · doi:{p.doi}" if p.doi else ""))
        if p.is_free_to_read:
            access = f"free to read ({p.access_source}) -> {p.oa_url}"
        elif p.is_free_to_read is False:
            access = f"not open access ({p.access_source}) -> {p.landing_url}"
        else:
            access = f"access unknown -> {p.landing_url or p.dblp_url}"
        print(f"   Access: {access}")
        print(textwrap.fill(f"Abstract: {p.abstract_display}", width=100, initial_indent="   ",
                            subsequent_indent="   ", max_lines=4, placeholder=" ..."))
        print(f"   scores: bm25={p.scores.bm25}  embedding={p.scores.embedding}  fused={p.scores.fused}")
        if show_bibtex:
            print(textwrap.indent(p.bibtex or "", "   "))
    s = result.stats
    if s.get("warning"):
        print(f"\nNote: {s['warning']}")
    print(f"\n[{len(result.papers)} results from {s['candidates']} candidates in {', '.join(s['venues'])}; "
          f"BM25 hits {s['bm25_hits']}; new texts embedded {s['embedded_new_texts']}; {s['seconds']}s]")


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles: author names with accents
    ap = argparse.ArgumentParser(prog="littrace")
    sub = ap.add_subparsers(dest="command", required=True)
    s = sub.add_parser("search", help="find papers")
    s.add_argument("--domain")
    s.add_argument("--venues", nargs="*", help="venue keys from configs/venues.yaml")
    s.add_argument("--topic", required=True)
    s.add_argument("--keywords", nargs="*", default=[])
    s.add_argument("--years", type=_years, default=(2020, 2026), help="e.g. 2023-2026")
    s.add_argument("--max-results", type=int, default=10)
    s.add_argument("--sort", choices=["relevant", "recent", "balanced"], default="balanced")
    s.add_argument("--open-access-only", action="store_true")
    s.add_argument("--bibtex", action="store_true", help="print BibTeX for each result")
    s.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args(argv)

    req = SearchRequest(domain=args.domain, venues=args.venues, topic=args.topic, keywords=args.keywords,
                        year_from=args.years[0], year_to=args.years[1], max_results=args.max_results,
                        sort=args.sort, open_access_only=args.open_access_only)
    try:
        result = search(req)
    except TooManyUncachedError as e:
        print(e, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"papers": [p.model_dump() for p in result.papers], "stats": result.stats},
                         indent=1, ensure_ascii=False))
    else:
        print_results(result, args.bibtex)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
