"""Runtime settings, read from environment variables on every call so tests can override them."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


@dataclass(frozen=True)
class Settings:
    database_url: str
    llm_provider: str
    anthropic_api_key: str | None
    anthropic_model: str
    openai_api_key: str | None
    openai_model: str
    gemini_api_key: str | None
    gemini_model: str
    safe_browsing_key: str | None
    serpapi_key: str | None
    reporter_hash_salt: str
    cors_origins: list[str]
    storage_dir: Path
    policies_dir: Path
    data_dir: Path


def get_settings() -> Settings:
    return Settings(
        database_url=os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'rakshak.db'}"),
        llm_provider=os.getenv("LLM_PROVIDER", "auto").strip().lower(),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY") or None,
        anthropic_model=os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5"),
        openai_api_key=os.getenv("OPENAI_API_KEY") or None,
        openai_model=os.getenv("OPENAI_MODEL", "gpt-5"),
        gemini_api_key=os.getenv("GEMINI_API_KEY") or None,
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
        safe_browsing_key=os.getenv("GOOGLE_SAFE_BROWSING_KEY") or None,
        serpapi_key=os.getenv("SERPAPI_KEY") or None,
        reporter_hash_salt=os.getenv("REPORTER_HASH_SALT", "dev-only-salt"),
        cors_origins=[o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if o.strip()],
        storage_dir=Path(os.getenv("STORAGE_DIR", str(BASE_DIR / "storage"))),
        policies_dir=BASE_DIR / "policies",
        data_dir=BASE_DIR / "data",
    )
