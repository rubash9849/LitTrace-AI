import json

import pytest

from app.services import cache
from app.services.venues import load_registry
from evaluations.verify import Claimed, Verifier, title_score

REAL = {"doi": "https://doi.org/10.1145/3626252.3630842",
        "title": "Trust in Generative AI among Students: An exploratory study", "publication_year": 2024,
        "primary_location": {"source": {"display_name": "SIGCSE"}}}
OTHER_VENUE = {"doi": "https://doi.org/10.3390/info16070622",
               "title": "Trust in Generative AI Tools: A Comparative Study of Students", "publication_year": 2025,
               "primary_location": {"source": {"display_name": "Information"}}}


class FakeOpenAlex:
    def __init__(self, works):
        self.by_doi = {w["doi"].removeprefix("https://doi.org/"): w for w in works}
        self.works = works
        self.searches = 0

    def work_by_doi(self, doi):
        return self.by_doi.get(doi)

    def search_title(self, title, n=5):
        self.searches += 1
        return sorted(self.works, key=lambda w: -title_score(title, w["title"]))[:n]


@pytest.fixture
def setup(tmp_path):
    conn = cache.connect(tmp_path / "t.sqlite")
    conn.execute("INSERT INTO dblp_papers VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                 ("conf/sigcse/AmoozadehDNCDA24", "sigcse", "Trust in Generative AI among Students: An exploratory study",
                  json.dumps(["Matin Amoozadeh", "David Daniels"]), 2024, "SIGCSE (1)", None, None,
                  "67-73", 7, "10.1145/3626252.3630842", "[]"))
    conn.commit()
    venues = load_registry().venues_for("cs_education")
    return Verifier(conn, FakeOpenAlex([REAL, OTHER_VENUE])), venues


def test_title_score_tolerates_case_quotes_subtitles():
    assert title_score("Trust in GenAI: “A study”", "trust in genai: \"a study\"") == 100
    assert title_score("FIRA: Fine-Grained Graph-Based Code Change Representation", "FIRA") < 90


def test_correct_by_doi(setup):
    ver, venues = setup
    v = ver.verify(Claimed("Trust in Generative AI among Students: An exploratory study",
                           ["M. Amoozadeh"], doi="10.1145/3626252.3630842"), venues, 2023, 2026)
    assert v.label == "correct" and v.method == "doi" and v.actual_venue == "sigcse"


def test_correct_by_title_when_no_doi(setup):
    ver, venues = setup
    v = ver.verify(Claimed("Trust in generative AI among students: an exploratory study"), venues, 2023, 2026)
    assert v.label == "correct" and v.method == "title"


def test_wrong_year(setup):
    ver, venues = setup
    v = ver.verify(Claimed(REAL["title"], doi="10.1145/3626252.3630842"), venues, 2025, 2026)
    assert v.label == "wrong_year" and v.actual_year == 2024


def test_wrong_venue(setup):
    ver, venues = setup
    v = ver.verify(Claimed(OTHER_VENUE["title"], doi="10.3390/info16070622"), venues, 2020, 2026)
    assert v.label == "wrong_venue" and v.actual_venue == "Information"


def test_wrong_metadata_fake_doi_and_authors(setup):
    ver, venues = setup
    v = ver.verify(Claimed(REAL["title"], ["Jane Nobody"], doi="10.1145/0000000.1111111"), venues, 2023, 2026)
    assert v.label == "wrong_metadata" and v.method == "title"
    assert any("claimed DOI" in n for n in v.notes) and any("author" in n for n in v.notes)


def test_not_found_is_flagged_for_review(setup):
    ver, venues = setup
    v = ver.verify(Claimed("Quantum Blockchain Tutors for Toddlers", doi="10.1145/9999.9999"), venues, 2020, 2026)
    assert v.label == "not_found" and v.needs_review
