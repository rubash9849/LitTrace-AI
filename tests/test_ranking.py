import pytest

from app.models import Paper
from app.services import cache
from app.services.embeddings import embed_cached, normalize
from app.services.ranking import bm25_top, rank_papers, rrf, tokenize


class FakeEmbedder:
    """Deterministic 'embedding': a bag of a few topic words. Counts how many texts it was sent."""
    model, dim = "fake", 4
    VOCAB = ["trust", "llm", "test", "feedback"]

    def __init__(self):
        self.sent = 0

    def embed(self, texts, task):
        self.sent += len(texts)
        return [normalize([t.lower().count(w) + 0.01 for w in self.VOCAB]) for t in texts]


def paper(key, title, year, abstract=None) -> Paper:
    return Paper(dblp_key=key, title=title, authors=["A B"], venue_key="icer", venue_name="ICER",
                 venue_short="ICER", venue_type="conference", year=year, abstract=abstract,
                 dblp_url=f"https://dblp.org/rec/{key}")


@pytest.fixture
def papers():
    return [
        paper("p1", "Students' trust in LLM generated code", 2023, "We study trust and LLM code in CS1."),
        paper("p2", "Automated feedback on programming assignments", 2025, "Feedback tools at scale."),
        paper("p3", "Flaky test detection", 2021, "Tests that fail randomly."),
        paper("p4", "Trust calibration for novice programmers using LLM assistants", 2025, "Trust and llm."),
        paper("p5", "Keystroke data in CS1", 2020, None),
    ]


def test_tokenize():
    assert tokenize("Students' trust in the LLMs") == ["student", "trust", "llm"]


def test_bm25_finds_keyword_matches(papers):
    top = bm25_top("trust LLM code", papers, 10)
    assert {papers[i].dblp_key for i, _ in top} == {"p1", "p4"}  # only papers containing the words


def test_rrf_rewards_agreement():
    fused = rrf([[1, 2, 3], [2, 1, 3]])
    assert fused[1] == fused[2] > fused[3]


def test_rank_modes_and_embedding_cache(papers, tmp_path):
    conn = cache.connect(tmp_path / "t.sqlite")
    emb = FakeEmbedder()

    res, stats = rank_papers(conn, emb, "trust in LLM code", papers, k=2, mode="relevant", top_n=100)
    assert [p.dblp_key for p in res][0] in {"p1", "p4"}
    assert [p.rank for p in res] == [1, 2]
    assert all(p.scores.bm25 and p.scores.embedding is not None and p.scores.fused for p in res)
    assert stats.bm25_hits == 2 and stats.embedded_new == 3  # 2 papers + 1 query

    res, _ = rank_papers(conn, emb, "trust in LLM code", papers, k=2, mode="recent", top_n=100)
    assert res[0].dblp_key == "p4"  # 2025 beats 2023
    assert emb.sent == 3  # second run: everything came from the embedding cache


def test_no_keyword_match_returns_nothing(papers, tmp_path):
    res, stats = rank_papers(cache.connect(tmp_path / "t.sqlite"), FakeEmbedder(),
                             "quantum chromodynamics", papers, k=5, mode="balanced", top_n=100)
    assert res == [] and stats.bm25_hits == 0


def test_quota_exhausted_falls_back_to_bm25(papers, tmp_path):
    from app.services.embeddings import EmbeddingQuotaExceeded

    class NoQuota(FakeEmbedder):
        def embed(self, texts, task):
            raise EmbeddingQuotaExceeded("quota reached; resets in about 7.4 h")

    for mode in ("relevant", "recent", "balanced"):
        res, stats = rank_papers(cache.connect(tmp_path / "t.sqlite"), NoQuota(), "trust in LLM code",
                                 papers, k=2, mode=mode, top_n=100)
        assert len(res) == 2 and stats.ranking == "bm25_only" and "keywords only" in stats.warning
        assert all(p.scores.embedding is None and p.scores.fused for p in res)


def test_embed_cached_roundtrip(tmp_path):
    conn = cache.connect(tmp_path / "t.sqlite")
    emb = FakeEmbedder()
    v1, n1 = embed_cached(conn, emb, {"a": "trust llm"}, "RETRIEVAL_DOCUMENT")
    v2, n2 = embed_cached(conn, emb, {"a": "trust llm"}, "RETRIEVAL_DOCUMENT")
    assert n1 == 1 and n2 == 0
    assert v1["a"] == pytest.approx(v2["a"], abs=1e-6)
