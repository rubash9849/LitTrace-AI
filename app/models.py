"""Pydantic models shared by the CLI and the REST API."""

from typing import Literal

from pydantic import BaseModel, Field, model_validator

SortMode = Literal["relevant", "recent", "balanced"]


class SearchRequest(BaseModel):
    domain: str | None = None
    topic: str
    keywords: list[str] = []
    venues: list[str] | None = None  # keys from venues.yaml; default = all venues in the domain
    year_from: int = 2020
    year_to: int = 2026
    max_results: int = Field(10, ge=1, le=50)
    sort: SortMode = "balanced"
    open_access_only: bool = False

    @model_validator(mode="after")
    def _check(self):
        if not self.domain and not self.venues:
            raise ValueError("give a domain or a list of venues")
        if self.year_from > self.year_to:
            raise ValueError("year_from must be <= year_to")
        if not self.topic.strip():
            raise ValueError("topic must not be empty")
        return self

    @property
    def query_text(self) -> str:
        return " ".join([self.topic, *self.keywords]).strip()


class Scores(BaseModel):
    bm25: float | None = None
    embedding: float | None = None  # cosine similarity
    fused: float | None = None  # Reciprocal Rank Fusion score


class Paper(BaseModel):
    # identifiers
    openalex_id: str | None = None
    doi: str | None = None
    dblp_key: str
    # bibliographic (title, authors, venue, year come from DBLP — the venue source of truth)
    title: str
    authors: list[str]
    venue_key: str
    venue_name: str
    venue_short: str
    venue_type: Literal["conference", "journal"]
    year: int | None
    volume: str | None = None
    number: str | None = None
    pages: str | None = None
    # abstract: only ever copied from a source, never generated
    abstract: str | None = None
    abstract_source: Literal["openalex"] | None = None
    # access
    is_free_to_read: bool | None = None  # None = unknown
    access_source: str | None = None  # "OpenAlex OA flag" | "ACM open access (publisher policy)"
    oa_url: str | None = None
    landing_url: str | None = None
    dblp_url: str
    # how the OpenAlex record was matched to the DBLP record
    match_type: Literal["doi", "none"] = "none"
    # ranking
    scores: Scores = Scores()
    rank: int | None = None
    bibtex: str | None = None

    @property
    def abstract_display(self) -> str:
        return self.abstract or "Abstract unavailable"
