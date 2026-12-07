import gzip
import hashlib
import json
from pathlib import Path

import pytest

from app.services import cache
from app.services.dblp import clean_author, clean_title, count_pages, doi_from_ee, import_dump, iter_records
from app.services.venues import load_registry

FIXTURES = Path(__file__).parent / "fixtures"
DTD = Path(__file__).parent.parent / "data" / "dblp" / "dblp.dtd"


@pytest.fixture(scope="module")
def venues():
    return list(load_registry().venues.values())


@pytest.fixture
def mini_dump(tmp_path):
    """The hand-made fixture, gzipped like the real release, plus a DTD next to it."""
    gz = tmp_path / "dblp.xml.gz"
    gz.write_bytes(gzip.compress((FIXTURES / "dblp_mini.xml").read_bytes()))
    dtd = tmp_path / "dblp.dtd"
    dtd.write_text('<!ENTITY reg "&#174;">\n', encoding="latin-1")  # uuml comes from the HTML set
    return gz, dtd


def test_helpers():
    assert count_pages("546") == 1
    assert count_pages("2332-2354") == 23
    assert count_pages("52:1-52:24") == 24
    assert count_pages(None) is None
    assert count_pages("xii") is None
    assert clean_title("Why Do They Drop?") == "Why Do They Drop?"
    assert clean_title("Some  Title.") == "Some Title"
    assert clean_title("And so on...") == "And so on..."
    assert clean_author("Lin Shi 0006") == "Lin Shi"
    assert doi_from_ee(["https://www.wikidata.org/x", "https://doi.org/10.1145/ABC"]) == "10.1145/abc"
    assert doi_from_ee(["https://openreview.net/forum?id=1"]) is None


def test_iter_records_filters_correctly(mini_dump, venues):
    gz, dtd = mini_dump
    recs = {r.dblp_key: r for r in iter_records(gz, dtd, venues)}

    # kept: ICER main track, FSE in PACMSE, article-numbered journal, ICLR without DOI
    assert set(recs) == {"conf/icer/FullPaper24", "journals/pacmse/Fse24",
                         "journals/tosem/Journal24", "conf/iclr/NoDoi24"}
    # dropped: ICER (2) poster, 2-page SIGCSE 2021 abstract, ISSTA in PACMSE, untracked venue

    icer = recs["conf/icer/FullPaper24"]
    assert icer.venue_key == "icer"
    assert icer.title == "Novices and LLM Code: A Study of H2 Trust"  # inline tags flattened, period dropped
    assert icer.authors == ["Jürgen Müller", "Ana Silva"]  # entity decoded, homonym suffix dropped
    assert icer.year == 2024 and icer.n_pages == 16
    assert icer.doi == "10.1145/3632620.0000001"
    assert icer.dblp_url == "https://dblp.org/rec/conf/icer/FullPaper24"

    assert recs["journals/pacmse/Fse24"].venue_key == "fse"
    assert recs["journals/tosem/Journal24"].n_pages == 1  # kept: journals have no page minimum
    assert recs["conf/iclr/NoDoi24"].doi is None


def test_import_into_sqlite(mini_dump, venues, tmp_path):
    gz, dtd = mini_dump
    conn = cache.connect(tmp_path / "test.sqlite")
    counts = import_dump(conn, gz, dtd, venues)
    assert counts == {"icer": 1, "fse": 1, "tosem": 1, "iclr": 1}

    row = conn.execute("SELECT * FROM dblp_papers WHERE dblp_key = 'conf/icer/FullPaper24'").fetchone()
    assert json.loads(row["authors"]) == ["Jürgen Müller", "Ana Silva"]
    assert cache.get_meta(conn, "dblp_release_sha256") == hashlib.sha256(gz.read_bytes()).hexdigest()

    # re-import replaces rather than duplicates
    import_dump(conn, gz, dtd, venues)
    assert conn.execute("SELECT COUNT(*) FROM dblp_papers").fetchone()[0] == 4


@pytest.mark.skipif(not DTD.exists(), reason="real dblp.dtd not downloaded")
def test_real_dtd_defines_entities():
    from app.services.dblp import load_entities
    table = load_entities(DTD)
    assert table["uuml"] == "ü" and table["reg"] == "®"
