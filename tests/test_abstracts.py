import json
from pathlib import Path

from app.services.abstracts import rebuild_abstract

FIXTURES = Path(__file__).parent / "fixtures"


def test_rebuild_simple():
    inv = {"Hello": [0], "world": [1, 3], "again": [2]}
    assert rebuild_abstract(inv) == "Hello world again world"


def test_missing_abstract_returns_none():
    assert rebuild_abstract(None) is None
    assert rebuild_abstract({}) is None


def test_rebuild_from_real_openalex_record():
    work = json.loads((FIXTURES / "openalex_work_nllp2024.json").read_text(encoding="utf-8"))
    text = rebuild_abstract(work["abstract_inverted_index"])
    assert text.startswith("Legal documents are often long")
    # every position in the index is used exactly once
    n_positions = sum(len(p) for p in work["abstract_inverted_index"].values())
    assert len(text.split(" ")) == n_positions
