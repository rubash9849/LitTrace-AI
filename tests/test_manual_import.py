import pytest

from app.services.venues import load_registry
from evaluations import manual
from evaluations.prompting import clean_paper, extract_papers

QUERIES = [
    {"id": "cse1", "domain": "cs_education", "topic": "trust in AI code", "keywords": ["trust"], "years": [2023, 2026]},
    {"id": "se1", "domain": "software_engineering", "topic": "flaky tests", "keywords": ["flaky"], "years": [2020, 2026]},
]
PAPER = '{"title": "A Study", "authors": ["Ana Lee"], "venue": "ICER", "year": 2024, "doi": null}'


def test_json_inside_code_fence_with_prose_around():
    text = f"Here are the papers I found:\n```json\n[{PAPER}]\n```\nSources: acm.org"
    assert extract_papers(text) == [{"title": "A Study", "authors": ["Ana Lee"], "venue": "ICER",
                                     "year": 2024, "doi": None}]


def test_bare_array_in_text_and_wrapped_object():
    assert extract_papers(f"Sure! [{PAPER}] Hope this helps.")[0]["title"] == "A Study"
    assert extract_papers(f'{{"papers": [{PAPER}]}}')[0]["venue"] == "ICER"


def test_citation_marks_that_break_json_are_removed():
    broken = '[{"title": "A Study"【3†acm.org】, "authors": ["Ana Lee"], "venue": "ICER", "year": 2024}]'
    assert extract_papers(broken)[0]["title"] == "A Study"


def test_empty_list_means_answered_with_no_papers():
    assert extract_papers("[]") == []
    assert extract_papers("```json\n[]\n```") == []


def test_no_json_list_gives_none_never_a_guess():
    assert extract_papers("1. A Study (Lee, ICER 2024)\n2. Another one") is None
    assert extract_papers('["just", "strings"]') is None
    assert extract_papers("") is None


def test_clean_paper_tolerates_common_variations():
    p = clean_paper({"Title": " A Study ", "Authors": "Ana Lee; Bo Chen", "Year": "2024", "DOI": "null"})
    assert p == {"title": "A Study", "authors": ["Ana Lee", "Bo Chen"], "venue": None, "year": 2024, "doi": None}
    assert clean_paper({"title": "X", "year": "in press"})["year"] is None


def fill(path, answers: dict[str, str], header: str = "model: GPT-test\ndate: 2026-12-05\nplan: free"):
    text = path.read_text(encoding="utf-8").replace("model: \ndate: \nplan: ", header)
    for qid, answer in answers.items():
        block = f"=== QUERY {qid} ==="
        head, rest = text.split(block, 1)
        rest = rest.replace(manual.ANSWER_LINE, manual.ANSWER_LINE + "\n" + answer, 1)
        text = head + block + rest
    path.write_text(text, encoding="utf-8")


def test_sheet_round_trip_skips_unanswered_queries(tmp_path):
    registry = load_registry()
    path = manual.write_sheet("r1", "chatgpt_web", QUERIES, registry, folder=tmp_path)
    assert "flaky tests" in path.read_text(encoding="utf-8")  # the exact prompt is in the sheet
    fill(path, {"cse1": f"```json\n[{PAPER}]\n```"})

    raw = manual.read_sheet(path, "chatgpt_web", QUERIES, registry)
    assert raw["model"] == "GPT-test" and raw["date"] == "2026-12-05" and raw["collection"] == "by hand"
    assert [qo["id"] for qo in raw["queries"]] == ["cse1"]  # se1 has no answer yet
    assert raw["queries"][0]["papers"][0]["title"] == "A Study"
    assert raw["queries"][0]["seconds"] is None


def test_no_tools_sheet_says_web_search_off_and_is_recorded_as_such(tmp_path):
    registry = load_registry()
    path = manual.write_sheet("r1", "claudeai_notools", QUERIES, registry, folder=tmp_path)
    assert "web search OFF" in path.read_text(encoding="utf-8")
    fill(path, {"se1": f"[{PAPER}]"})
    raw = manual.read_sheet(path, "claudeai_notools", QUERIES, registry)
    assert raw["web_search"] is False and raw["tools"] == "none (web search off)" and raw["app"] == "Claude.ai"


def test_unreadable_answer_is_an_error_naming_the_query(tmp_path):
    registry = load_registry()
    path = manual.write_sheet("r1", "claudeai_web", QUERIES, registry, folder=tmp_path)
    fill(path, {"se1": "1. Some paper, ICSE 2024"})
    with pytest.raises(manual.SheetError, match="se1"):
        manual.read_sheet(path, "claudeai_web", QUERIES, registry)


def test_existing_sheet_is_never_overwritten(tmp_path):
    registry = load_registry()
    path = manual.write_sheet("r1", "chatgpt_web", QUERIES, registry, folder=tmp_path)
    fill(path, {"cse1": f"[{PAPER}]"})
    before = path.read_text(encoding="utf-8")
    manual.write_sheet("r1", "chatgpt_web", QUERIES, registry, folder=tmp_path)
    assert path.read_text(encoding="utf-8") == before
