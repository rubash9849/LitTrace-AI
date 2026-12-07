import json
from pathlib import Path

import httpx
import pytest

from app.services import cache
from app.services.openalex import (BASE_URL, OpenAlexClient, OpenAlexError, enrich, normalize_doi,
                                   parse_work)

FIXTURES = Path(__file__).parent / "fixtures"
FAKE_KEY = "test-key-should-never-leak"


def batch_fixture():
    return json.loads((FIXTURES / "openalex_batch_icer2024.json").read_text(encoding="utf-8"))


def fake_client(handler) -> OpenAlexClient:
    """Client whose HTTP calls go to `handler` instead of the network."""
    http = httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(handler))
    return OpenAlexClient(api_key=FAKE_KEY, http=http)


def test_normalize_doi():
    assert normalize_doi("https://doi.org/10.1145/ABC.1") == "10.1145/abc.1"
    assert normalize_doi("doi:10.1145/x") == "10.1145/x"
    assert normalize_doi("") is None and normalize_doi(None) is None


def test_parse_real_work():
    w = parse_work(batch_fixture()["results"][0])
    assert w.doi.startswith("10.1145/3632620.")
    assert w.openalex_id.startswith("W")
    assert w.title and w.year == 2024 and w.authors
    assert w.abstract and len(w.abstract.split()) > 30
    assert w.source_name == "ACM Conference on International Computing Education Research (ICER)"


def test_parse_closed_work_keeps_flag_false():
    closed = [r for r in batch_fixture()["results"] if not r["open_access"]["is_oa"]][0]
    w = parse_work(closed)
    assert w.is_oa is False and w.oa_url is None


def test_parse_work_without_abstract():
    raw = dict(batch_fixture()["results"][0], abstract_inverted_index=None)
    assert parse_work(raw).abstract is None  # never generated


def test_batches_of_100_and_cost_counting():
    seen_batches = []

    def handler(request):
        dois = request.url.params["filter"].removeprefix("doi:").split("|")
        seen_batches.append(len(dois))
        results = [{"doi": f"https://doi.org/{d}", "id": "https://openalex.org/W1"} for d in dois]
        return httpx.Response(200, json={"results": results}, headers={"x-ratelimit-cost-usd": "0.0001"})

    client = fake_client(handler)
    found = client.works_by_dois([f"10.1/{i}" for i in range(250)])
    assert seen_batches == [100, 100, 50]
    assert len(found) == 250
    assert client.calls == 3 and client.cost_usd == pytest.approx(0.0003)


def test_errors_never_contain_the_key():
    client = fake_client(lambda request: httpx.Response(403, json={"error": "nope"}))
    with pytest.raises(OpenAlexError) as exc:
        client.works_by_dois(["10.1/x"])
    assert FAKE_KEY not in str(exc.value)
    assert "403" in str(exc.value)


def test_searches_are_cached_and_the_key_is_never_stored(tmp_path):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"results": [{"title": "Flaky Tests"}]},
                              headers={"x-ratelimit-cost-usd": "0.001"})

    conn = cache.connect(tmp_path / "t.sqlite")
    http = httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(handler))
    client = OpenAlexClient(api_key=FAKE_KEY, http=http, conn=conn)

    first = client.search_title("flaky tests")
    second = client.search_title("flaky tests")  # same search: served from the cache, not paid again
    assert first == second == [{"title": "Flaky Tests"}]
    assert len(requests) == 1 and client.cache_hits == 1
    assert client.cost_usd == pytest.approx(0.001)
    client.search_title("flaky tests", n=10)  # a different request is a new search
    assert len(requests) == 2

    stored = " ".join(r["request"] + r["data"] for r in conn.execute("SELECT * FROM openalex_searches"))
    assert FAKE_KEY not in stored


def test_search_works_sends_year_range_filter():
    seen = []

    def handler(request):
        seen.append(dict(request.url.params))
        return httpx.Response(200, json={"results": []})

    client = fake_client(handler)  # no cache connection: always asks the API
    client.search_works("flaky tests", 2020, 2026)
    client.search_works("flaky tests")
    assert seen[0]["filter"] == "publication_year:2020-2026" and seen[0]["per_page"] == "10"
    assert "filter" not in seen[1]


def test_enrich_uses_cache_and_remembers_not_found(tmp_path):
    fixture = batch_fixture()
    known = {normalize_doi(w["doi"]): w for w in fixture["results"]}
    requests = []

    def handler(request):
        requests.append(request)
        asked = request.url.params["filter"].removeprefix("doi:").split("|")
        return httpx.Response(200, json={"results": [known[d] for d in asked if d in known]})

    conn = cache.connect(tmp_path / "t.sqlite")
    client = fake_client(handler)
    dois = list(known) + ["10.9999/does-not-exist"]

    first = enrich(conn, dois, client)
    assert len(requests) == 1
    assert first["10.9999/does-not-exist"] is None
    assert all(first[d] is not None for d in known)

    second = enrich(conn, dois, client)  # everything served from cache, incl. the miss
    assert len(requests) == 1
    assert second.keys() == first.keys()
    assert second[next(iter(known))].abstract == first[next(iter(known))].abstract
