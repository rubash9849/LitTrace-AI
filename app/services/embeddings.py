"""Text embeddings via the Gemini API, cached in SQLite.

Facts checked live on Dec 4, 2026:
  * gemini-embedding-001 returns one vector per input text (gemini-embedding-2 merges a list into
    ONE vector, so it can't batch papers this way).
  * Free tier: 100 embed requests/minute per model, and each text counts as one request.
    On HTTP 429 the error carries a retryDelay; we wait and retry.
  * output_dimensionality can shrink 3072 -> 768. Truncated vectors are not unit length, so we
    normalise them ourselves.
"""

import array
import hashlib
import math
import re
import sqlite3
import time
from typing import Literal, Protocol

from app.config import settings

Task = Literal["RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"]
BATCH_SIZE = 20
MAX_RETRIES = 6
REQUEST_TIMEOUT_MS = 60_000
MAX_WAIT_S = 90  # longer suggested waits mean a daily quota is used up: give up instead of sleeping


class EmbeddingQuotaExceeded(RuntimeError):
    """The embedding quota is used up for a long time (e.g. free tier: 1,000 texts/day/model)."""


class Embedder(Protocol):
    model: str
    dim: int

    def embed(self, texts: list[str], task: Task) -> list[list[float]]: ...


def normalize(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v] if n else v


def cosine(a: list[float], b: list[float]) -> float:
    """Both vectors are unit length, so the dot product is the cosine similarity."""
    return sum(x * y for x, y in zip(a, b))


class GeminiEmbedder:
    def __init__(self, model: str | None = None, dim: int | None = None):
        from google import genai  # imported here so tests never need the SDK/network
        from google.genai import types

        if not settings.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY is not set (see .env.example)")
        self.model = model or settings.gemini_embed_model
        self.dim = dim or settings.gemini_embed_dim
        # Without a timeout a request that never gets an answer blocks forever (seen on Dec 4, 2026).
        self._client = genai.Client(api_key=settings.gemini_api_key.get_secret_value(),
                                    http_options=types.HttpOptions(timeout=REQUEST_TIMEOUT_MS))
        self.calls = 0  # texts sent (each counts against the free-tier quota)

    def embed(self, texts: list[str], task: Task) -> list[list[float]]:
        import httpx
        from google.genai import errors, types

        out: list[list[float]] = []
        for i in range(0, len(texts), BATCH_SIZE):
            batch = texts[i:i + BATCH_SIZE]
            for attempt in range(1, MAX_RETRIES + 1):
                try:
                    r = self._client.models.embed_content(
                        model=self.model, contents=batch,
                        config=types.EmbedContentConfig(task_type=task, output_dimensionality=self.dim))
                    break
                except httpx.TimeoutException:
                    if attempt == MAX_RETRIES:
                        raise RuntimeError("Gemini embedding failed: timed out") from None
                    time.sleep(5)
                except errors.APIError as e:
                    if e.code not in (429, 500, 503, 504) or attempt == MAX_RETRIES:
                        raise RuntimeError(f"Gemini embedding failed: HTTP {e.code}") from None
                    m = re.search(r"retryDelay'?:\s*'(\d+)", str(e.details))
                    wait = int(m.group(1)) + 1 if m else 15
                    if wait > MAX_WAIT_S:
                        raise EmbeddingQuotaExceeded(
                            f"Gemini embedding quota reached; it resets in about {wait / 3600:.1f} h") from None
                    time.sleep(wait)
            if len(r.embeddings) != len(batch):
                raise RuntimeError(f"expected {len(batch)} vectors, got {len(r.embeddings)}")
            self.calls += len(batch)
            out.extend(normalize(list(e.values)) for e in r.embeddings)
        return out


# ---------------------------------------------------------------- cache

def _pack(v: list[float]) -> bytes:
    return array.array("f", v).tobytes()


def _unpack(b: bytes) -> list[float]:
    a = array.array("f")
    a.frombytes(b)
    return a.tolist()


def query_id(text: str) -> str:
    return "q:" + hashlib.sha1(text.encode("utf-8")).hexdigest()


def embed_cached(conn: sqlite3.Connection, embedder: Embedder, items: dict[str, str], task: Task
                 ) -> tuple[dict[str, list[float]], int]:
    """Vectors for {item_id: text}; only uncached items go to the API. Returns (vectors, n_new)."""
    ids = list(items)
    vectors: dict[str, list[float]] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        q = (f"SELECT item_id, vector FROM embeddings WHERE model=? AND dim=? "
             f"AND item_id IN ({','.join('?' * len(chunk))})")
        for row in conn.execute(q, [embedder.model, embedder.dim, *chunk]):
            vectors[row[0]] = _unpack(row[1])
    missing = [i for i in ids if i not in vectors]
    if missing:
        new = embedder.embed([items[i] for i in missing], task)
        with conn:
            conn.executemany("INSERT OR REPLACE INTO embeddings VALUES (?,?,?,?)",
                             [(i, embedder.model, embedder.dim, _pack(v)) for i, v in zip(missing, new)])
        vectors.update(zip(missing, new))
    return vectors, len(missing)
