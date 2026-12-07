"""What every system in the citation check is asked, and how a free-text answer becomes a paper list.

All systems get the same PROMPT (filled in per query), so differences come from the systems, not the wording.
"""

import json
import re

from pydantic import BaseModel

N_PER_QUERY = 10

PROMPT = """List {n} real, published research papers about "{topic}" (keywords: {keywords}).
Only include papers published in these venues: {venues}.
Only include papers published between {y0} and {y1} (inclusive).
For each paper give: title, authors (list of full names), venue, year, and doi (null if unknown).
Return a JSON array."""


class LLMPaper(BaseModel):
    title: str
    authors: list[str]
    venue: str
    year: int
    doi: str | None = None


def make_prompt(q: dict, registry) -> str:
    venues = registry.venues_for(q["domain"])
    return PROMPT.format(n=N_PER_QUERY, topic=q["topic"], keywords=", ".join(q["keywords"]),
                         venues="; ".join(f"{v.name} ({v.short_name})" for v in venues),
                         y0=q["years"][0], y1=q["years"][1])


def clean_paper(p: dict) -> dict:
    """Keep the five fields we verify. Tolerates 'Title' vs 'title', authors as one string, year as text."""
    p = {str(k).strip().lower(): v for k, v in p.items()}
    authors = p.get("authors") or []
    if isinstance(authors, str):
        authors = [a.strip() for a in re.split(r";|,| and ", authors) if a.strip()]
    try:
        year = int(str(p.get("year"))[:4])
    except ValueError:
        year = None
    doi = p.get("doi")
    if not isinstance(doi, str) or doi.strip().lower() in ("", "null", "none", "n/a", "unknown"):
        doi = None
    return {"title": str(p.get("title") or "").strip(), "authors": [str(a) for a in authors],
            "venue": p.get("venue"), "year": year, "doi": doi}


FENCE = re.compile(r"```[a-zA-Z]*\s*\n(.*?)```", re.S)
# citation marks some chat apps put into copied text; they can break JSON
CITATION_MARK = re.compile(r"【[^】]*】|.*?")


def extract_papers(text: str | None) -> list[dict] | None:
    """The first JSON array of paper objects in a free-text answer, or None if there is none.

    Looks inside ``` code blocks first, then anywhere in the text; if that fails, tries again with citation
    marks removed. An empty list `[]` means "answered, no papers". Never guesses: an answer without a
    readable JSON list gives None.
    """
    if not text:
        return None
    for candidate in (text, CITATION_MARK.sub("", text)):
        for block in [*FENCE.findall(candidate), candidate]:
            items = _whole_json_list(block)
            if items is None:
                items = _first_json_list(block)
            if items is not None:
                return [clean_paper(p) for p in items if isinstance(p, dict)]
    return None


def _papers_list(value) -> list | None:
    if isinstance(value, dict):  # e.g. {"papers": [...]}
        value = next((v for v in value.values() if isinstance(v, list)), None)
    if isinstance(value, list) and (not value or any(isinstance(x, dict) for x in value)):
        return value
    return None


def _whole_json_list(text: str) -> list | None:
    """The block is entirely JSON (e.g. a structured-output answer); may be an empty list."""
    try:
        return _papers_list(json.loads(text))
    except json.JSONDecodeError:
        return None


def _first_json_list(text: str) -> list | None:
    """A non-empty JSON list of objects somewhere inside prose."""
    decoder = json.JSONDecoder()
    for m in re.finditer(r"[\[{]", text):
        try:
            value, _ = decoder.raw_decode(text, m.start())
        except json.JSONDecodeError:
            continue
        value = _papers_list(value)
        if value:
            return value
    return None
