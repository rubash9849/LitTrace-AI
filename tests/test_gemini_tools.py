import json
from pathlib import Path

from google.genai import types

from app.services.venues import load_registry
from evaluations.gemini_tools import (RESULTS_PER_SEARCH, SEARCH_TOOL, GeminiQuotaError, ask_with_tool, compact,
                                      run_gemini_openalex, search_papers)

FIXTURES = Path(__file__).parent / "fixtures"
QUERIES = [
    {"id": "cse1", "domain": "cs_education", "topic": "trust in AI code", "keywords": ["trust"], "years": [2023, 2026]},
    {"id": "se1", "domain": "software_engineering", "topic": "flaky tests", "keywords": ["flaky"], "years": [2020, 2026]},
]


def call(args, call_id="c1"):
    """A model turn asking for one tool call (shaped like the live responses: call + thought signature)."""
    part = types.Part(function_call=types.FunctionCall(name="search_papers", args=args, id=call_id),
                      thought_signature=b"sig")
    return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model",
                                                                                           parts=[part]))])


def answer(text):
    return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(
        role="model", parts=[types.Part(text=text)]))])


class FakeGemini:
    """Plays back scripted responses (or raises scripted errors) and records each request."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.models = self

    def generate_content(self, model, contents, config):
        self.requests.append({"contents": list(contents),  # copied: the loop appends to it later
                              "mode": config.tool_config.function_calling_config.mode})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FakeOpenAlex:
    cost_usd = 0.0

    def __init__(self):
        self.calls = []

    def search_works(self, query, year_from, year_to, n, select):
        self.calls.append((query, year_from, year_to, n))
        return []


def test_compact_shows_title_authors_venue_year_doi():
    work = json.loads((FIXTURES / "openalex_batch_icer2024.json").read_text(encoding="utf-8"))["results"][0]
    c = compact(work)
    assert set(c) == {"title", "authors", "venue", "year", "doi"}
    assert c["year"] == 2024 and c["doi"].startswith("10.1145/") and c["authors"]
    assert c["venue"] == "ACM Conference on International Computing Education Research (ICER)"


def test_compact_shortens_long_author_lists():
    work = {"authorships": [{"author": {"display_name": f"A{i}"}} for i in range(12)]}
    assert compact(work)["authors"] == [f"A{i}" for i in range(8)] + ["et al."]


def test_search_papers_cleans_arguments():
    oa = FakeOpenAlex()
    assert search_papers(oa, {"query": "  "}) == [] and oa.calls == []  # empty query: no paid search
    search_papers(oa, {"query": "flaky tests", "year_from": "2020", "year_to": None})
    assert oa.calls == [("flaky tests", 2020, None, RESULTS_PER_SEARCH)]


def test_loop_runs_the_tool_then_returns_the_answer():
    gemini = FakeGemini([call({"query": "trust"}), answer('[{"title": "T"}]')])
    ran = []
    text, calls = ask_with_tool(gemini, "m", "prompt", SEARCH_TOOL, lambda a: ran.append(a) or [{"title": "T"}])
    assert text == '[{"title": "T"}]'
    assert ran == [{"query": "trust"}] and calls == [{"query": "trust", "n_results": 1}]
    second = gemini.requests[1]["contents"]
    assert second[1].parts[0].thought_signature == b"sig"  # the model's turn went back unchanged
    reply = second[2].parts[0].function_response
    assert reply.id == "c1" and reply.response == {"result": [{"title": "T"}]}


def test_quota_stop_saves_progress_and_the_next_run_resumes():
    registry, saved = load_registry(), []
    first_day = FakeGemini([answer('[{"title": "A"}]'), GeminiQuotaError("Gemini daily quota reached")])
    out = run_gemini_openalex(QUERIES, registry, FakeOpenAlex(), save=lambda o: saved.append(json.dumps(o)),
                              gemini=first_day)
    assert [qo["id"] for qo in out["queries"]] == ["cse1"] and out["complete"] is False
    assert len(saved) == 1 and json.loads(saved[0])["queries"][0]["papers"][0]["title"] == "A"

    next_day = FakeGemini([answer("[]")])
    out = run_gemini_openalex(QUERIES, registry, FakeOpenAlex(), previous=json.loads(saved[0]), gemini=next_day)
    assert [qo["id"] for qo in out["queries"]] == ["cse1", "se1"] and out["complete"] is True
    assert len(next_day.requests) == 1  # cse1 was not asked again
    assert out["queries"][1]["papers"] == [] and out["queries"][1]["parse_error"] is False


def test_search_limit_then_tool_use_is_switched_off():
    gemini = FakeGemini([call({"query": f"q{i}"}, f"c{i}") for i in range(3)] + [answer("[]")])
    text, calls = ask_with_tool(gemini, "m", "prompt", SEARCH_TOOL, lambda a: [], max_calls=3)
    assert len(calls) == 3 and text == "[]"
    assert [r["mode"] for r in gemini.requests] == ["AUTO", "AUTO", "AUTO", "NONE"]
