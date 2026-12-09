"""Immutable configuration loader reading environment variables and local .env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path) -> dict[str, str]:
    """Parse a .env file into a new dictionary without mutating os.environ."""
    parsed: dict[str, str] = {}
    if not path.exists():
        return parsed
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            parsed[key] = value
    return parsed


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    db_path: Path
    downloads_dir: Path
    api_key: str
    gemini_api_key: str
    gemini_primary_model: str
    gemini_fallback_model: str
    gemini_transcribe_model: str
    rate_limit_per_min: int
    max_body_bytes: int
    cors_origin: str
    avatar_pipeline_root: Path


def load_settings(env_path: Path | None = None) -> Settings:
    """Build immutable Settings from OS environment with .env fallback."""
    dotenv = load_dotenv(env_path or (PROJECT_ROOT / ".env"))

    def _get(name: str, default: str = "") -> str:
        return os.environ.get(name, dotenv.get(name, default))

    return Settings(
        host=_get("API_HOST", "127.0.0.1"),
        port=int(_get("API_PORT", "8080")),
        db_path=Path(_get("DB_PATH", str(PROJECT_ROOT / "data/roteiro_api.db"))),
        downloads_dir=Path(_get("DOWNLOADS_DIR", str(PROJECT_ROOT / "data/downloads"))),
        api_key=_get("API_KEY", ""),
        gemini_api_key=_get("GEMINI_API_KEY", ""),
        gemini_primary_model=_get("GEMINI_PRIMARY_MODEL", "gemini-3.5-flash"),
        gemini_fallback_model=_get("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite"),
        gemini_transcribe_model=_get("GEMINI_TRANSCRIBE_MODEL", "gemini-3.5-flash-lite"),
        rate_limit_per_min=int(_get("RATE_LIMIT_PER_MIN", "120")),
        max_body_bytes=int(_get("MAX_BODY_BYTES", str(2 * 1024 * 1024))),
        cors_origin=_get("CORS_ORIGIN", "*"),
        avatar_pipeline_root=Path(_get("AVATAR_PIPELINE_ROOT", str(Path.home() / "avatar-pipeline"))),
    )
