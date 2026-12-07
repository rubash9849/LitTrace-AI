import pytest
from fastapi.testclient import TestClient

from app import api
from app.models import Paper
from app.services.search import SearchResult, TooManyUncachedError


@pytest.fixture
def client():
    return TestClient(api.app)


def fake_paper() -> Paper:
    return Paper(dblp_key="conf/icer/X24", title="<script>alert(1)</script> A Title", authors=["A B"],
                 venue_key="icer", venue_name="ICER", venue_short="ICER", venue_type="conference",
                 year=2024, dblp_url="https://dblp.org/rec/conf/icer/X24", rank=1, bibtex="@inproceedings{x}")


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


def test_index_page_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "<title>LitTrace</title>" in r.text


def test_venues_lists_presets(client):
    data = client.get("/venues").json()
    assert {"cs_education", "software_engineering"} <= {d["key"] for d in data["domains"]}
    assert any(v["key"] == "icer" for v in data["venues"])


def test_search_passes_request_to_service(client, monkeypatch):
    seen = {}

    def fake_search(req):
        seen["req"] = req
        return SearchResult([fake_paper()], {"candidates": 1, "venues": ["ICER"], "seconds": 0.1})

    monkeypatch.setattr(api.search_service, "search", fake_search)
    r = client.get("/search", params=[("topic", "trust"), ("domain", "cs_education"), ("venues", "icer"),
                                      ("keywords", "llm"), ("keywords", "cs1"), ("year_from", 2023)])
    assert r.status_code == 200
    assert r.json()["papers"][0]["title"].startswith("<script>")  # returned as data; the page renders it as text
    req = seen["req"]
    assert req.venues == ["icer"] and req.keywords == ["llm", "cs1"] and req.year_from == 2023


def test_search_errors_map_to_http_codes(client, monkeypatch):
    def unknown(req):
        raise KeyError("unknown venues: ['nope']")

    monkeypatch.setattr(api.search_service, "search", unknown)
    assert client.get("/search", params={"topic": "x y", "venues": "nope"}).status_code == 400

    def too_many(req):
        raise TooManyUncachedError("warm the cache")

    monkeypatch.setattr(api.search_service, "search", too_many)
    assert client.get("/search", params={"topic": "x y", "domain": "nlp"}).status_code == 409


def test_input_validation(client):
    assert client.get("/search", params={"topic": "x y"}).status_code == 422  # no domain or venues
    assert client.get("/search", params={"topic": "x y", "domain": "hci", "max_results": 500}).status_code == 422
    assert client.get("/search", params={"topic": "x y", "domain": "hci",
                                         "year_from": 2026, "year_to": 2020}).status_code == 422
