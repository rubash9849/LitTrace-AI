import json
from pathlib import Path

from app.models import Paper
from app.services.access import SOURCE_ACM, SOURCE_OPENALEX, access_status
from app.services.bibtex import citation_key, to_bibtex
from app.services.openalex import parse_work

FIXTURES = Path(__file__).parent / "fixtures"


def works():
    return [parse_work(w) for w in json.loads(
        (FIXTURES / "openalex_batch_icer2024.json").read_text(encoding="utf-8"))["results"]]


def make_paper(**kw) -> Paper:
    base = dict(dblp_key="conf/icer/ReevesCM24", title="Why Do They Drop? Withdrawal & Personas in CS1",
                authors=["Shalaunda M. Reeves", "Pratap Roy Choudhury", "Jürgen Müller"],
                venue_key="icer", venue_name="ACM Conference on International Computing Education Research",
                venue_short="ICER", venue_type="conference", year=2024, pages="546-560",
                doi="10.1145/3632621.3671431", landing_url="https://doi.org/10.1145/3632621.3671431",
                dblp_url="https://dblp.org/rec/conf/icer/ReevesCM24")
    return Paper(**{**base, **kw})


# ---------------- access status

def test_openalex_oa_flag_wins():
    oa = next(w for w in works() if w.is_oa)
    assert access_status(oa.doi, oa) == (True, SOURCE_OPENALEX, oa.oa_url)


def test_acm_paper_flagged_closed_is_free_by_publisher_policy():
    closed = next(w for w in works() if not w.is_oa)
    assert closed.doi.startswith("10.1145/")
    free, source, url = access_status(closed.doi, closed)
    assert free is True and source == SOURCE_ACM and url == f"https://doi.org/{closed.doi}"


def test_non_acm_closed_and_unknown():
    closed = next(w for w in works() if not w.is_oa)
    closed.doi = "10.1007/s10664-1"
    assert access_status(closed.doi, closed) == (False, SOURCE_OPENALEX, None)
    assert access_status("10.1007/x", None) == (None, None, None)


# ---------------- BibTeX

def test_citation_key():
    assert citation_key(make_paper()) == "reeves2024why"
    assert citation_key(make_paper(title="The Effect of X", authors=["Jürgen Müller"])) == "muller2024effect"


def test_bibtex_conference_entry():
    bib = to_bibtex(make_paper())
    assert bib.startswith("@inproceedings{reeves2024why,")
    assert "title = {{Why Do They Drop? Withdrawal \\& Personas in CS1}}" in bib  # & escaped
    assert "author = {Shalaunda M. Reeves and Pratap Roy Choudhury and Jürgen Müller}" in bib
    assert "booktitle = {ACM Conference on International Computing Education Research}" in bib
    assert "pages = {546--560}" in bib
    assert "doi = {10.1145/3632621.3671431}" in bib


def test_bibtex_journal_entry():
    bib = to_bibtex(make_paper(venue_type="journal", venue_name="ACM Transactions on Computing Education",
                               volume="24", number="3", pages=None))
    assert bib.startswith("@article{")
    assert "journal = {ACM Transactions on Computing Education}" in bib
    assert "volume = {24}" in bib and "number = {3}" in bib
    assert "pages" not in bib


def test_abstract_display():
    assert make_paper().abstract_display == "Abstract unavailable"
    assert make_paper(abstract="Real text.").abstract_display == "Real text."
