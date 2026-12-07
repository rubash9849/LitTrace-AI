"""Ranking: BM25 (keywords) -> embeddings (meaning) on the BM25 top-N -> Reciprocal Rank Fusion.

Sort modes
  relevant  fused score (BM25 rank + embedding rank)
  recent    the 3*k most relevant papers, newest first
  balanced  RRF of BM25 rank, embedding rank and recency rank (recency at half weight)
"""

import re
import sqlite3
from dataclasses import dataclass

from rank_bm25 import BM25Okapi

from app.models import Paper, SortMode
from app.services.embeddings import Embedder, EmbeddingQuotaExceeded, cosine, embed_cached, query_id

RRF_K = 60
RECENCY_WEIGHT = 0.5
STOPWORDS = set("""a an and are as at be by for from has have how in into is it its of on or that the
their this to was were what when which who why with within using use used via vs versus study
studies paper approach based towards toward""".split())


def tokenize(text: str) -> list[str]:
    tokens = []
    for t in re.findall(r"[a-z0-9]+", text.lower()):
        if t in STOPWORDS or len(t) < 2:
            continue
        if len(t) > 3 and t.endswith("s") and not t.endswith("ss"):
            t = t[:-1]  # crude plural folding: students -> student
        tokens.append(t)
    return tokens


def paper_text(p: Paper) -> str:
    return f"{p.title}. {p.abstract or ''}".strip()


def bm25_top(query: str, papers: list[Paper], n: int) -> list[tuple[int, float]]:
    """(index, score) of the n best BM25 matches with score > 0."""
    if not papers:
        return []
    bm25 = BM25Okapi([tokenize(paper_text(p)) or ["_"] for p in papers])
    scores = bm25.get_scores(tokenize(query))
    order = sorted(range(len(papers)), key=lambda i: scores[i], reverse=True)
    return [(i, float(scores[i])) for i in order[:n] if scores[i] > 0]


def rrf(rankings: list[list[int]], weights: list[float] | None = None, k: int = RRF_K) -> dict[int, float]:
    """Reciprocal Rank Fusion: score(d) = sum_i w_i / (k + rank_i(d)), ranks starting at 1."""
    weights = weights or [1.0] * len(rankings)
    fused: dict[int, float] = {}
    for ranking, w in zip(rankings, weights):
        for rank, item in enumerate(ranking, start=1):
            fused[item] = fused.get(item, 0.0) + w / (k + rank)
    return fused


@dataclass
class RankStats:
    candidates: int = 0
    bm25_hits: int = 0
    embedded_new: int = 0
    ranking: str = "bm25+embeddings"  # or "bm25_only" when embeddings were unavailable
    warning: str | None = None


def rank_papers(conn: sqlite3.Connection, embedder: Embedder, query: str, papers: list[Paper],
                k: int, mode: SortMode, top_n: int) -> tuple[list[Paper], RankStats]:
    stats = RankStats(candidates=len(papers))
    top = bm25_top(query, papers, top_n)
    stats.bm25_hits = len(top)
    if not top:
        return [], stats
    pool = [papers[i] for i, _ in top]
    for p, (_, s) in zip(pool, top):
        p.scores.bm25 = round(s, 3)

    bm25_order = list(range(len(pool)))  # pool is already in BM25 order
    try:
        doc_vecs, n_new = embed_cached(conn, embedder, {p.dblp_key: paper_text(p)[:4000] for p in pool},
                                       "RETRIEVAL_DOCUMENT")
        q_vecs, q_new = embed_cached(conn, embedder, {query_id(query): query}, "RETRIEVAL_QUERY")
    except EmbeddingQuotaExceeded as e:
        # Degrade gracefully: keyword ranking only, and say so.
        stats.ranking = "bm25_only"
        stats.warning = f"Ranked by keywords only (BM25): {e}."
        rankings = [bm25_order]
    else:
        stats.embedded_new = n_new + q_new
        qv = q_vecs[query_id(query)]
        for p in pool:
            p.scores.embedding = round(cosine(qv, doc_vecs[p.dblp_key]), 4)
        emb_order = sorted(bm25_order, key=lambda i: pool[i].scores.embedding, reverse=True)
        rankings = [bm25_order, emb_order]

    fused = rrf(rankings)
    for i, p in enumerate(pool):
        p.scores.fused = round(fused[i], 5)
    by_relevance = sorted(bm25_order, key=lambda i: fused[i], reverse=True)

    if mode == "relevant":
        order = by_relevance
    elif mode == "recent":
        head = by_relevance[: 3 * k]
        order = sorted(head, key=lambda i: (pool[i].year or 0, fused[i]), reverse=True)
    else:  # balanced
        recency = sorted(bm25_order, key=lambda i: (pool[i].year or 0, fused[i]), reverse=True)
        balanced = rrf([*rankings, recency], weights=[1.0] * len(rankings) + [RECENCY_WEIGHT])
        order = sorted(bm25_order, key=lambda i: balanced[i], reverse=True)

    results = [pool[i] for i in order[:k]]
    for r, p in enumerate(results, start=1):
        p.rank = r
    return results, stats
