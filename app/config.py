"""Application settings, loaded from environment variables / the .env file.

Every other module imports `settings` from here instead of reading os.environ,
so there is exactly one place that knows where configuration comes from.
"""

from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # API keys. SecretStr hides the value when printed or logged
    # (shows '**********'); call .get_secret_value() only where the key is sent.
    openalex_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None

    # Paths
    configs_dir: Path = PROJECT_ROOT / "configs"
    data_dir: Path = PROJECT_ROOT / "data"  # SQLite cache, PDFs (git-ignored)

    # Gemini model IDs (checked with models.list on Dec 4, 2026 — re-check in Google AI Studio)
    gemini_embed_model: str = "gemini-embedding-001"
    gemini_embed_dim: int = 768  # truncated from 3072 (supported by the model); smaller cache
    # Plain-LLM baseline in the citation check. On Dec 4, 2026 gemini-3.7/3.8-flash timed out (HTTP 504)
    # and gemini-2.5-flash was "no longer available to new users"; gemini-3.6-flash answered in ~18 s.
    gemini_llm_model: str = "gemini-3.6-flash"

    # Usage caps (affect recall — documented in the README)
    max_candidates: int = 2000  # max papers per search that may need a fresh OpenAlex lookup
    max_embedded: int = 100  # BM25 top-N sent for embedding per search


settings = Settings()
