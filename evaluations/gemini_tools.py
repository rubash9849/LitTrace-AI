"""Gemini with a scholarly search tool (OpenAlex): an "LLM with tools" system for the citation check.

Gemini gets the same prompt as every other system plus one tool, `search_papers` (OpenAlex full-text search;
up to 20 results with title, authors, venue, year and DOI). It may search up to MAX_SEARCHES times; then tool
use is switched off and it must answer with the same JSON list. Cost: Gemini free tier + $0.001 per new OpenAlex
search (searches are cached, so a re-run is free). The loop takes the tool as a parameter, so it can later be
given LitTrace as its tool instead: same LLM, different tool.

Function-calling pattern copied from the SDK's own loop (google-genai 3.7.0, models.py): send the model's turn
back unchanged (it carries Gemini 3 "thought signatures"), then the results as Part.from_function_response.
Checked live on Dec 4, 2026: gemini-3.6-flash calls the tool and accepts response_schema together with tools;
without a limit it kept searching (8 searches and counting).

Free-tier limit (from the 429 error, Dec 4, 2026): 20 requests per day for gemini-3.6-flash, reset at midnight
Pacific. A query takes up to MAX_SEARCHES + 1 requests, so the run is resumable: progress is saved after every
query, and running the same command after the reset continues where it stopped.
"""

import re
import time
from collections.abc import Callable
from datetime import date

from app.config import settings
from app.services.openalex import OpenAlexClient, normalize_doi
from evaluations.prompting import PROMPT, LLMPaper, extract_papers, make_prompt

MAX_SEARCHES = 3  # with the 20 requests/day free tier: at most 4 requests per query, ~5 queries per day
RESULTS_PER_SEARCH = 20  # OpenAlex bills per search, not per result
MAX_WAIT_S = 120  # a longer suggested wait means a daily quota is used up: stop instead of sleeping
TOOL_SELECT = "id,doi,title,publication_year,authorships,primary_location"
SYSTEM_INSTRUCTION = (f"You can search a scholarly database with the search_papers tool, at most {MAX_SEARCHES} "
                      "times. Use it to find and check papers before answering.")
SEARCH_TOOL = {
    "name": "search_papers",
    "description": ("Search OpenAlex, an open index of scholarly works (titles, abstracts, full text). Returns up "
                    f"to {RESULTS_PER_SEARCH} works with title, authors, venue, year and DOI, best matches first."),
    "parameters": {"type": "object",
                   "properties": {"query": {"type": "string", "description": "search words"},
                                  "year_from": {"type": "integer"}, "year_to": {"type": "integer"}},
                   "required": ["query"]},
}


# ---------------------------------------------------------------- the tool

def compact(work: dict) -> dict:
    """What the tool shows the model for one OpenAlex work."""
    authors = [a["author"]["display_name"] for a in work.get("authorships") or []
               if (a.get("author") or {}).get("display_name")]
    return {"title": work.get("title"),
            "authors": authors[:8] + (["et al."] if len(authors) > 8 else []),
            "venue": ((work.get("primary_location") or {}).get("source") or {}).get("display_name"),
            "year": work.get("publication_year"),
            "doi": normalize_doi(work.get("doi"))}


def _year(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def search_papers(client: OpenAlexClient, args: dict) -> list[dict]:
    """One tool call. Missing or odd arguments give an empty or unfiltered search, never a crash."""
    query = str(args.get("query") or "").strip()
    if not query:
        return []
    works = client.search_works(query, _year(args.get("year_from")), _year(args.get("year_to")),
                                n=RESULTS_PER_SEARCH, select=TOOL_SELECT)
    return [compact(w) for w in works]


# ---------------------------------------------------------------- the loop

class GeminiQuotaError(RuntimeError):
    """The daily free-tier quota is used up; waiting would take hours."""


def generate(gemini, model: str, contents, config):
    """One Gemini call, retrying rate limits and server errors (like the plain baseline)."""
    from google.genai import errors

    for attempt in range(1, 4):
        try:
            return gemini.models.generate_content(model=model, contents=contents, config=config)
        except errors.APIError as e:
            if e.code not in (429, 500, 503, 504) or attempt == 3:
                raise RuntimeError(f"Gemini failed: HTTP {e.code}") from None
            m = re.search(r"retryDelay'?:\s*'(\d+)", str(e.details))
            wait = int(m.group(1)) + 1 if m else 20
            if wait > MAX_WAIT_S:
                raise GeminiQuotaError(f"Gemini daily quota reached; it resets in about {wait / 3600:.1f} h") from None
            time.sleep(wait)


def ask_with_tool(gemini, model: str, prompt: str, tool: dict, run_tool: Callable[[dict], list[dict]],
                  max_calls: int = MAX_SEARCHES) -> tuple[str, list[dict]]:
    """Let the model call `tool` up to max_calls times, then make it answer. Returns (answer text, calls made)."""
    from google.genai import types

    declared = types.Tool(function_declarations=[types.FunctionDeclaration(
        name=tool["name"], description=tool["description"], parameters_json_schema=tool["parameters"])])

    def config(mode: str):
        return types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION, tools=[declared],
            tool_config=types.ToolConfig(function_calling_config=types.FunctionCallingConfig(mode=mode)),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            response_mime_type="application/json", response_schema=list[LLMPaper])

    contents = [types.Content(role="user", parts=[types.Part.from_text(text=prompt)])]
    calls_made: list[dict] = []
    while True:
        mode = "AUTO" if len(calls_made) < max_calls else "NONE"  # NONE: no more tool calls, answer now
        r = generate(gemini, model, contents, config(mode))
        content = r.candidates[0].content if r.candidates else None
        calls = r.function_calls or []
        if not calls or mode == "NONE" or content is None:
            parts = (content.parts or []) if content else []
            return "".join(p.text or "" for p in parts if not p.thought), calls_made
        contents.append(content)  # unchanged: keeps the thought signatures
        replies = []
        for fc in calls:
            args = dict(fc.args or {})
            if len(calls_made) < max_calls:
                results = run_tool(args)
                calls_made.append({**args, "n_results": len(results)})
                response = {"result": results}
            else:
                response = {"error": "Search limit reached. Answer now."}
            replies.append(types.Part.from_function_response(name=fc.name, response=response, id=fc.id))
        contents.append(types.Content(role="user", parts=replies))


def run_gemini_openalex(queries, registry, openalex: OpenAlexClient, previous: dict | None = None,
                        save: Callable[[dict], None] = lambda out: None, gemini=None) -> dict:
    """Run every query not yet in `previous` (an unfinished earlier run), calling `save` after each one."""
    if gemini is None:
        from google import genai
        from google.genai import types

        gemini = genai.Client(api_key=settings.gemini_api_key.get_secret_value(),
                              http_options=types.HttpOptions(timeout=120_000))
    model = settings.gemini_llm_model
    today = date.today().isoformat()
    out = previous or {"system": "gemini_openalex", "model": model, "date": today, "dates": [],
                       "prompt_template": PROMPT, "system_instruction": SYSTEM_INSTRUCTION,
                       "tools": "search_papers (OpenAlex full-text search)", "tool_declaration": SEARCH_TOOL,
                       "max_searches": MAX_SEARCHES, "results_per_search": RESULTS_PER_SEARCH,
                       "openalex_cost_usd": 0.0, "complete": False, "queries": []}
    out["dates"] = sorted(set(out.get("dates", [])) | {today})
    done = {qo["id"] for qo in out["queries"]}
    for q in queries:
        if q["id"] in done:
            continue
        prompt = make_prompt(q, registry)
        cost_before = openalex.cost_usd
        t0 = time.perf_counter()
        try:
            text, searches = ask_with_tool(gemini, model, prompt, SEARCH_TOOL,
                                           lambda a: search_papers(openalex, a))
        except GeminiQuotaError as e:
            print(f"  {e}. Stopped after {len(out['queries'])} of {len(queries)} queries; run the same command "
                  "again after the reset to continue.", flush=True)
            break
        seconds = time.perf_counter() - t0
        papers = extract_papers(text)
        out["queries"].append({"id": q["id"], "prompt": prompt, "raw_text": text, "seconds": round(seconds, 2),
                               "searches": searches, "papers": papers or [], "parse_error": papers is None})
        out["openalex_cost_usd"] = round(out["openalex_cost_usd"] + openalex.cost_usd - cost_before, 4)
        out["complete"] = len(out["queries"]) == len(queries)
        save(out)
        print(f"  gemini_openalex {q['id']}: {len(papers or [])} papers after {len(searches)} searches "
              f"in {seconds:.1f}s", flush=True)
    return out
