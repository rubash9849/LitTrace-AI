"""10-query citation check: LLMs with and without tools vs LitTrace, every paper verified the same way.

Systems (report column order):
  baseline          Gemini, no tools                  automated (Gemini free tier)
  claude            Claude, no tools (in-session)     answers saved from a Claude Code session; verify-only
  claudeai_notools  Claude.ai, no tools (by hand)     imported from evaluations/manual/<round>_claudeai_notools.txt
  gemini_openalex   Gemini + OpenAlex search tool     automated (Gemini free tier + $0.001 per OpenAlex search)
  chatgpt_web       ChatGPT + web search (by hand)    imported from evaluations/manual/<round>_chatgpt_web.txt
  claudeai_web      Claude.ai + web search (by hand)  imported from evaluations/manual/<round>_claudeai_web.txt
  littrace          LitTrace                          automated
Every system is free to run (the Claude API has no free tier, so Claude is collected through Claude.ai).

Run:
  python -m evaluations.citation_check                      today's round: runs the free automated systems that
                                                            have no saved output yet, then verifies everything
  python -m evaluations.citation_check --round 2026-12-04   re-verify a saved round without new LLM calls, e.g.
                                                            after filling in the review CSV or the manual sheets
  python -m evaluations.citation_check --round 2026-12-04 --run gemini_openalex
                                                            run the named systems and save them into the round.
                                                            A run stopped by a daily quota is saved after every
                                                            query; the same command later continues it. A complete
                                                            saved output is loaded, not re-run, unless --fresh.

Outputs (evaluations/results/):
  raw/citation_check_<round>_<system>.json  exactly what each system returned, with model ID, prompt, date
  citation_review_<round>.csv               not_found + borderline matches for HUMAN review.
                                            Fill `human_label` with: confirmed_fabricated | exists
                                            (blank = still unverified)
  citation_rows_<round>.json                one row per returned paper, with its label
  citation_check_<round>.md                 the report
"""

import argparse
import csv
import json
import re
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path

from app.config import settings
from app.models import SearchRequest
from app.services import cache
from app.services.openalex import OpenAlexClient
from app.services.search import search
from app.services.venues import get_registry
from evaluations import manual
from evaluations.prompting import N_PER_QUERY, PROMPT, LLMPaper, make_prompt
from evaluations.verify import Claimed, Verifier

HERE = Path(__file__).parent
RESULTS = HERE / "results"
SYSTEMS = {
    "baseline": "Gemini, no tools",
    "claude": "Claude, no tools (in-session)",
    "claudeai_notools": "Claude.ai, no tools (by hand)",
    "gemini_openalex": "Gemini + OpenAlex search tool",
    "chatgpt_web": "ChatGPT + web search (by hand)",
    "claudeai_web": "Claude.ai + web search (by hand)",
    "littrace": "LitTrace",
}
AUTOMATED = {"baseline", "gemini_openalex", "littrace"}
MANUAL = set(manual.APPS)  # pasted by hand into evaluations/manual/<round>_<system>.txt
LABELS = ["correct", "wrong_venue", "wrong_year", "wrong_metadata", "not_found"]


# ---------------------------------------------------------------- systems

def run_baseline(queries, registry) -> dict:
    from google import genai
    from google.genai import errors, types

    client = genai.Client(api_key=settings.gemini_api_key.get_secret_value(),
                          http_options=types.HttpOptions(timeout=120_000))  # ms; fail fast instead of hanging
    out = {"system": "baseline", "model": settings.gemini_llm_model, "date": date.today().isoformat(),
           "prompt_template": PROMPT, "tools": "none", "queries": []}
    for q in queries:
        prompt = make_prompt(q, registry)
        t0 = time.perf_counter()
        for attempt in range(1, 4):
            try:
                r = client.models.generate_content(
                    model=settings.gemini_llm_model, contents=prompt,
                    config=types.GenerateContentConfig(response_mime_type="application/json",
                                                       response_schema=list[LLMPaper]))
                break
            except errors.APIError as e:
                if e.code not in (429, 500, 503, 504) or attempt == 3:
                    raise RuntimeError(f"Gemini failed for {q['id']}: HTTP {e.code}") from None
                m = re.search(r"retryDelay'?:\s*'(\d+)", str(e.details))
                time.sleep(int(m.group(1)) + 1 if m else 20)
        seconds = time.perf_counter() - t0
        try:
            items = json.loads(r.text or "[]")
        except json.JSONDecodeError:
            items = []
        out["queries"].append({"id": q["id"], "prompt": prompt, "raw_text": r.text, "seconds": round(seconds, 2),
                               "papers": [{"title": p.get("title"), "authors": p.get("authors") or [],
                                           "venue": p.get("venue"), "year": p.get("year"), "doi": p.get("doi")}
                                          for p in items if isinstance(p, dict)]})
        print(f"  baseline {q['id']}: {len(out['queries'][-1]['papers'])} papers in {seconds:.1f}s", flush=True)
    return out


def run_littrace(queries) -> dict:
    out = {"system": "littrace", "embed_model": settings.gemini_embed_model, "date": date.today().isoformat(),
           "queries": []}
    for q in queries:
        req = SearchRequest(domain=q["domain"], topic=q["topic"], keywords=q["keywords"],
                            year_from=q["years"][0], year_to=q["years"][1], max_results=N_PER_QUERY)
        t0 = time.perf_counter()
        res = search(req)
        seconds = time.perf_counter() - t0
        out["queries"].append({"id": q["id"], "seconds": round(seconds, 2), "stats": res.stats,
                               "papers": [{"title": p.title, "authors": p.authors, "venue": p.venue_short,
                                           "year": p.year, "doi": p.doi} for p in res.papers]})
        print(f"  littrace {q['id']}: {len(res.papers)} papers in {seconds:.1f}s", flush=True)
    return out


def run_system(system: str, queries, registry, conn, previous: dict | None, save) -> dict:
    """Run one automated system. Resumable systems continue `previous` and call `save` after each query."""
    if system == "baseline":
        return run_baseline(queries, registry)
    if system == "littrace":
        return run_littrace(queries)
    if system == "gemini_openalex":
        from evaluations.gemini_tools import run_gemini_openalex
        return run_gemini_openalex(queries, registry, OpenAlexClient(conn=conn), previous, save)
    raise ValueError(f"{system} has no runner")


def import_sheet(system: str, queries, registry, day: str) -> dict | None:
    """Raw output from a hand-collection sheet, or None when it has no usable answers yet."""
    sheet = manual.sheet_path(day, system)
    try:
        raw = manual.read_sheet(sheet, system, queries, registry)
    except manual.SheetError as e:
        print(f"Skipping {SYSTEMS[system]}: {e}", flush=True)
        return None
    if not raw["queries"]:
        print(f"{SYSTEMS[system]}: no answers pasted yet in {sheet.name}", flush=True)
        return None
    print(f"Imported {SYSTEMS[system]}: {len(raw['queries'])} of {len(queries)} queries answered", flush=True)
    return raw


# ---------------------------------------------------------------- verification + report

def load_human_labels(path: Path) -> dict[tuple, str]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8", newline="") as f:
        return {(r["system"], r["query_id"], r["title"]): r["human_label"].strip()
                for r in csv.DictReader(f) if r.get("human_label", "").strip()}


def verify_all(raw: dict, queries, registry, verifier) -> list[dict]:
    qmap = {q["id"]: q for q in queries}
    rows = []
    for qo in raw["queries"]:
        q = qmap[qo["id"]]
        venues = registry.venues_for(q["domain"])
        for p in qo["papers"]:
            c = Claimed(p["title"] or "", p.get("authors") or [], p.get("venue"), p.get("year"), p.get("doi"))
            v = verifier.verify(c, venues, q["years"][0], q["years"][1])
            rows.append({"system": raw["system"], "query_id": qo["id"], "domain": q["domain"],
                         "title": c.title, "claimed_authors": "; ".join(c.authors), "claimed_venue": c.venue,
                         "claimed_year": c.year, "claimed_doi": c.doi, "label": v.label, "best_score": v.score,
                         "method": v.method, "matched_title": v.matched_title, "matched_doi": v.matched_doi,
                         "actual_venue": v.actual_venue, "actual_year": v.actual_year,
                         "notes": " | ".join(v.notes), "needs_review": v.needs_review,
                         "seen_in_session": bool(p.get("seen_in_session"))})
    return rows


def table(rows, raws, queries, domain: str | None) -> str:
    expected = sum(domain is None or q["domain"] == domain for q in queries)

    def header(system):
        have = sum(domain is None or qo["domain"] == domain for qo in raws[system]["queries"])
        return SYSTEMS[system] + (f" ({have}/{expected} queries so far)" if have < expected else "")

    def stats(system):
        rs = [r for r in rows if r["system"] == system and (domain is None or r["domain"] == domain)]
        qs = [qo for qo in raws[system]["queries"] if domain is None or qo["domain"] == domain]
        c = Counter(r["label"] for r in rs)
        fabricated = sum(r["label"] == "not_found" and r.get("human_label") == "confirmed_fabricated" for r in rs)
        found_by_hand = sum(r["label"] == "not_found" and r.get("human_label") == "exists" for r in rs)
        requested = N_PER_QUERY * len(qs)
        secs = [qo.get("seconds") for qo in qs]
        lat = "n/a" if any(s is None for s in secs) else f"{sum(secs) / max(len(qs), 1):.1f} s"
        return {"Papers requested": requested, "Papers returned": len(rs), "Correct": c["correct"],
                "Confirmed fabricated": fabricated,
                "Unverified (not found, not yet confirmed)": c["not_found"] - fabricated - found_by_hand,
                "Not found automatically, exists on manual check": found_by_hand,
                "Wrong venue": c["wrong_venue"], "Wrong year": c["wrong_year"],
                "Wrong metadata": c["wrong_metadata"],
                "Coverage (returned ÷ requested)": f"{len(rs)}/{requested} ({100 * len(rs) / max(requested, 1):.0f}%)",
                "Average latency per query": lat}

    cols = [s for s in SYSTEMS if s in raws]
    data = {s: stats(s) for s in cols}
    lines = ["| Metric | " + " | ".join(header(s) for s in cols) + " |", "|---|" + "---|" * len(cols)]
    for metric in data[cols[0]]:
        lines.append(f"| {metric} | " + " | ".join(str(data[s][metric]) for s in cols) + " |")
    return "\n".join(lines)


def describe(system: str, raw: dict, n_queries: int) -> str:
    """One line per system for the report: what it is, which model, which tools, when."""
    name, when, model = SYSTEMS[system], raw.get("date", "n/a"), raw.get("model")
    qs = raw.get("queries", [])
    searches = sum(len(qo.get("searches") or []) for qo in qs)
    if system == "baseline":
        return f"- **{name}**: `{model}` via the Gemini API, no tools, run on {when}."
    if system == "claude":
        return f"- **{name}**: `{model}`, answered inside a Claude Code session from memory, no tools, on {when}."
    if system == "gemini_openalex":
        return (f"- **{name}**: `{model}` via the Gemini API with one tool, `search_papers` (OpenAlex full-text "
                f"search, top {raw.get('results_per_search')} results with title, authors, venue, year, DOI), at "
                f"most {raw.get('max_searches')} searches per query; it made {searches} "
                f"({searches / max(len(qs), 1):.1f} per query). OpenAlex cost ${raw.get('openalex_cost_usd', 0):.3f}. "
                f"Run on {', '.join(raw.get('dates') or [when])} (Gemini free tier: 20 requests/day).")
    if system in MANUAL:
        search = "web search on" if raw.get("web_search", True) else "web search off, a new chat per query (blind)"
        line = (f"- **{name}**: {raw.get('app')} (model shown in the app: `{model}`, {raw.get('plan')} plan), "
                f"{search}, collected by hand on {when}; {len(qs)} of {n_queries} queries collected.")
        return line + (f" Notes: {raw['notes']}" if raw.get("notes") else "")
    if system == "littrace":
        return (f"- **{name}**: DBLP venue membership + OpenAlex metadata, ranking with `{raw.get('embed_model')}`, "
                f"run on {when}.")
    return f"- **{name}**"


def write_report(rows, raws, queries, day: str, client: OpenAlexClient) -> Path:
    dom = {q["id"]: q["domain"] for q in queries}
    for raw in raws.values():
        for qo in raw["queries"]:
            qo["domain"] = dom[qo["id"]]
    parts = [f"# Citation check — round {day}", "",
             f"**Early results on {len(queries)} queries** (5 computing education, 5 software engineering), "
             f"{N_PER_QUERY} papers requested per query. Every system got the same prompt (template in each raw "
             "output file).", "", "## Systems", ""]
    parts += [describe(s, raws[s], len(queries)) for s in SYSTEMS if s in raws]
    parts += ["", "## How papers were verified", "",
              "- Every returned paper of every system was verified the same way: DOI lookup in OpenAlex, else title "
              "search (title similarity ≥ 90), then venue membership checked against DBLP and the year range.",
              "- \"Not found\" is **not** proof of fabrication: those papers are listed for manual review, and only "
              "papers confirmed by hand count as fabricated.",
              f"- Verification cost: ${client.cost_usd:.4f} of OpenAlex usage "
              f"({client.cache_hits} title searches served from the local cache).", ""]
    notes = []
    if "claude" in raws:
        c_rows = [r for r in rows if r["system"] == "claude"]
        seen = [r for r in c_rows if r["seen_in_session"]]
        correct_unseen = sum(r["label"] == "correct" for r in c_rows if not r["seen_in_session"])
        notes.append(f"- **Claude (in-session) was not blind:** {len(seen)} of its {len(c_rows)} papers had appeared "
                     f"earlier in the session ({sum(r['label'] == 'correct' for r in seen)} of them labelled correct). "
                     f"Excluding them: {correct_unseen} correct of {len(c_rows) - len(seen)}. It gave DOIs as null "
                     "when unsure, so its papers were verified by title.")
    degraded = [qo["id"] for qo in raws.get("littrace", {}).get("queries", [])
                if (qo.get("stats") or {}).get("ranking") == "bm25_only"]
    if degraded:
        notes.append(f"- LitTrace ranked {', '.join(degraded)} by keywords only (BM25) because the Gemini free-tier "
                     "embedding quota (1,000 texts/day) was used up. This affects which papers were chosen, not "
                     "whether they are real: every LitTrace result comes from DBLP either way.")
    if notes:
        parts += ["## Notes", "", *notes, ""]
    parts += ["## All queries", "", table(rows, raws, queries, None), ""]
    for domain, name in (("cs_education", "Computing education"), ("software_engineering", "Software engineering")):
        parts += [f"## {name}", "", table(rows, raws, queries, domain), ""]
    path = RESULTS / f"citation_check_{day}.md"
    path.write_text("\n".join(parts), encoding="utf-8")
    return path


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--round", "--reuse", dest="round", metavar="DATE",
                    help="evaluation round to load and save (default: today). With --round, nothing runs "
                         "unless named in --run.")
    ap.add_argument("--run", nargs="+", default=[], choices=sorted(AUTOMATED), metavar="SYSTEM",
                    help="run (or continue) these systems now and save them into the round: "
                         f"{', '.join(sorted(AUTOMATED))}")
    ap.add_argument("--fresh", action="store_true",
                    help="start over even if a complete output is saved (otherwise it is loaded, not re-run)")
    args = ap.parse_args()

    queries = json.loads((HERE / "queries.json").read_text(encoding="utf-8"))
    registry = get_registry()
    day = args.round or date.today().isoformat()
    auto = args.round is None  # a new round: run the free automated systems that have no saved output
    conn = cache.connect()
    (RESULTS / "raw").mkdir(parents=True, exist_ok=True)

    raws = {}
    for system in SYSTEMS:
        path = RESULTS / "raw" / f"citation_check_{day}_{system}.json"

        def save(out, path=path):
            path.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")

        saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        unfinished = saved is not None and saved.get("complete") is False  # e.g. stopped by a daily quota
        wants_run = system in args.run or (auto and system in AUTOMATED)
        if system in MANUAL and manual.sheet_path(day, system).exists():
            raw = import_sheet(system, queries, registry, day)
            if raw is None:
                continue
            save(raw)
        elif wants_run and (saved is None or unfinished or args.fresh):
            resume = saved if unfinished and not args.fresh else None
            print(f"{'Resuming' if resume else 'Running'} {SYSTEMS[system]} ...", flush=True)
            raw = run_system(system, queries, registry, conn, resume, save)
            save(raw)
        elif saved is not None:
            note = " (complete; add --fresh to run it again)" if system in args.run else ""
            print(f"Loading saved {SYSTEMS[system]} output: {path.name}{note}", flush=True)
            raw = saved
        else:
            continue
        if raw["queries"]:
            raws[system] = raw

    print("Verifying ...", flush=True)
    client = OpenAlexClient(conn=conn)
    verifier = Verifier(conn, client)
    rows = [r for system in raws for r in verify_all(raws[system], queries, registry, verifier)]

    review_path = RESULTS / f"citation_review_{day}.csv"
    human = load_human_labels(review_path)
    for r in rows:
        r["human_label"] = human.get((r["system"], r["query_id"], r["title"]), "")
    review = [r for r in rows if r["needs_review"]]
    fields = ["system", "query_id", "title", "claimed_authors", "claimed_venue", "claimed_year", "claimed_doi",
              "label", "best_score", "matched_title", "matched_doi", "actual_venue", "actual_year", "notes",
              "human_label"]
    with review_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(review)
    (RESULTS / f"citation_rows_{day}.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False),
                                                       encoding="utf-8")
    report = write_report(rows, raws, queries, day, client)
    print(report.read_text(encoding="utf-8"))
    print(f"\nReview file ({len(review)} rows): {review_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
