"""Load and validate configs/venues.yaml and configs/domains.yaml.

The YAML files are the only place venues and fields are defined. This module turns them into
typed objects and fails loudly on mistakes (unknown venue in a domain, bad year range, ...).
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, model_validator

from app.config import settings


class DblpSource(BaseModel):
    dblp_key: str  # e.g. "conf/icer"
    tracks: list[str] | None = None  # allowed booktitle/journal values; None = any
    number: str | None = None  # required <number> value (PACMSE: "FSE")
    year_from: int | None = None
    year_to: int | None = None

    def matches(self, key: str, track: str | None, number: str | None, year: int | None) -> bool:
        """Does a DBLP record with these fields belong to this source?"""
        if not key.startswith(self.dblp_key + "/"):
            return False
        if self.tracks is not None and track not in self.tracks:
            return False
        if self.number is not None and number != self.number:
            return False
        if self.year_from is not None and (year is None or year < self.year_from):
            return False
        if self.year_to is not None and (year is None or year > self.year_to):
            return False
        return True


class Venue(BaseModel):
    key: str  # our key, e.g. "icer" (filled from the YAML mapping key)
    name: str
    short_name: str
    publisher: str
    type: Literal["conference", "journal"]
    doi_availability: Literal["full", "partial", "none"]
    min_pages: int | None = None
    sources: list[DblpSource]
    notes: str | None = None

    @model_validator(mode="after")
    def _check(self):
        if not self.sources:
            raise ValueError(f"venue {self.key!r} has no DBLP sources")
        if self.type == "journal" and self.min_pages is not None:
            raise ValueError(f"venue {self.key!r}: min_pages is for conferences only (journals use article numbers)")
        return self


class Domain(BaseModel):
    key: str
    name: str
    venues: list[str]


class VenueRegistry(BaseModel):
    venues: dict[str, Venue]
    domains: dict[str, Domain]

    @model_validator(mode="after")
    def _domains_reference_real_venues(self):
        for d in self.domains.values():
            unknown = [v for v in d.venues if v not in self.venues]
            if unknown:
                raise ValueError(f"domain {d.key!r} lists unknown venues: {unknown}")
        return self

    def venues_for(self, domain: str | None = None, venue_keys: list[str] | None = None) -> list[Venue]:
        """Venues selected by explicit keys, else by domain preset."""
        if venue_keys:
            unknown = [v for v in venue_keys if v not in self.venues]
            if unknown:
                raise KeyError(f"unknown venues: {unknown}. Known: {sorted(self.venues)}")
            return [self.venues[v] for v in venue_keys]
        if domain is None:
            raise ValueError("give a domain or a list of venues")
        if domain not in self.domains:
            raise KeyError(f"unknown domain {domain!r}. Known: {sorted(self.domains)}")
        return [self.venues[v] for v in self.domains[domain].venues]


def load_registry(configs_dir: Path | None = None) -> VenueRegistry:
    configs_dir = configs_dir or settings.configs_dir
    venues_raw = yaml.safe_load((configs_dir / "venues.yaml").read_text(encoding="utf-8"))["venues"]
    domains_raw = yaml.safe_load((configs_dir / "domains.yaml").read_text(encoding="utf-8"))["domains"]
    return VenueRegistry(
        venues={k: Venue(key=k, **v) for k, v in venues_raw.items()},
        domains={k: Domain(key=k, **v) for k, v in domains_raw.items()},
    )


@lru_cache
def get_registry() -> VenueRegistry:
    return load_registry()
