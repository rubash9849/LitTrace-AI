from app.config import Settings


def test_keys_are_hidden_when_printed(monkeypatch):
    monkeypatch.setenv("OPENALEX_API_KEY", "secret-value-123")
    s = Settings(_env_file=None)
    assert "secret-value-123" not in repr(s)
    assert s.openalex_api_key.get_secret_value() == "secret-value-123"


def test_default_caps():
    s = Settings(_env_file=None)
    assert s.max_candidates == 2000
    assert s.max_embedded == 100
