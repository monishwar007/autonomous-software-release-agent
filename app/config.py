import os
from dataclasses import dataclass, field
from typing import List
from dotenv import load_dotenv

load_dotenv()


def _parse_bool(val: str) -> bool:
    return (val or "").strip().lower() in ("1", "true", "yes", "on")


def _parse_csv(val: str, default: str) -> List[str]:
    raw = val if val else default
    return [item.strip() for item in raw.split(",") if item.strip()]


@dataclass
class Settings:
    groq_api_key: str = field(default_factory=lambda: os.getenv("GROQ_API_KEY") or os.getenv("OPENAI_API_KEY", ""))
    groq_model: str = field(default_factory=lambda: os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"))
    github_token: str = field(default_factory=lambda: os.getenv("GITHUB_TOKEN", ""))
    github_repo: str = field(default_factory=lambda: os.getenv("GITHUB_REPO", ""))
    webhook_secret: str = field(default_factory=lambda: os.getenv("WEBHOOK_SECRET", ""))
    allow_unsigned_webhooks: bool = field(default_factory=lambda: _parse_bool(os.getenv("ALLOW_UNSIGNED_WEBHOOKS", "")))
    cors_origins: List[str] = field(
        default_factory=lambda: _parse_csv(os.getenv("CORS_ORIGINS", ""), "http://localhost:3000,http://127.0.0.1:3000")
    )
    database_path: str = field(default_factory=lambda: os.getenv("DATABASE_PATH", "release_agent.db"))
    test_timeout_seconds: int = field(default_factory=lambda: int(os.getenv("TEST_TIMEOUT_SECONDS", "120")))
    scan_timeout_seconds: int = field(default_factory=lambda: int(os.getenv("SCAN_TIMEOUT_SECONDS", "60")))
    max_diff_chars: int = field(default_factory=lambda: int(os.getenv("MAX_DIFF_CHARS", "12000")))
    secret_key: str = field(default_factory=lambda: os.getenv("SECRET_KEY", "change-me-in-production"))


settings = Settings()
