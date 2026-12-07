import pytest
from pydantic import ValidationError

from app.services.venues import DblpSource, Domain, VenueRegistry, load_registry


@pytest.fixture(scope="module")
def reg():
    return load_registry()


def test_real_config_loads(reg):
    assert {"cs_education", "software_engineering", "ai_ml", "nlp", "hci"} <= set(reg.domains)
    assert [v.key for v in reg.venues_for("cs_education")] == ["icer", "sigcse", "iticse", "ace", "toce", "csedu"]


def test_explicit_venues_override_domain(reg):
    assert [v.key for v in reg.venues_for("cs_education", ["icse"])] == ["icse"]


def test_unknown_venue_or_domain_is_an_error(reg):
    with pytest.raises(KeyError):
        reg.venues_for(venue_keys=["nope"])
    with pytest.raises(KeyError):
        reg.venues_for("biology")


def test_domain_with_unknown_venue_fails_validation(reg):
    with pytest.raises(ValidationError):
        VenueRegistry(venues=reg.venues, domains={"x": Domain(key="x", name="X", venues=["icer", "typo"])})


def test_fse_split_between_conf_and_pacmse(reg):
    fse = reg.venues["fse"]
    match = lambda key, track, number, year: any(s.matches(key, track, number, year) for s in fse.sources)
    assert match("conf/sigsoft/X23", "ESEC/SIGSOFT FSE", None, 2023)
    assert not match("conf/sigsoft/X24", "SIGSOFT FSE Companion", None, 2024)  # companion
    assert match("journals/pacmse/Y24", "Proc. ACM Softw. Eng.", "FSE", 2024)
    assert not match("journals/pacmse/Z25", "Proc. ACM Softw. Eng.", "ISSTA", 2025)  # ISSTA, not FSE


def test_icer_volume_2_is_excluded(reg):
    icer = reg.venues["icer"]
    assert icer.sources[0].matches("conf/icer/A24", "ICER (1)", None, 2024)
    assert not icer.sources[0].matches("conf/icer/B24", "ICER (2)", None, 2024)


def test_key_prefix_must_match_whole_segment():
    s = DblpSource(dblp_key="conf/ace")
    assert s.matches("conf/ace/Smith24", "ACE", None, 2024)
    assert not s.matches("conf/acec/Smith24", "ACE", None, 2024)
