"""Secrets from the environment, and limits from config.toml."""
from __future__ import annotations

import os
import tomllib
from functools import lru_cache
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

BACKEND = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND.parent / ".env")


@lru_cache
def settings() -> dict[str, Any]:
    return tomllib.loads((BACKEND / "config.toml").read_text("utf-8"))


def database_url() -> str:
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        if os.getenv("RENDER"):
            raise RuntimeError("DATABASE_URL is not set")
        return f"sqlite:///{(BACKEND / 'local.sqlite3').as_posix()}"
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def secret_key() -> str:
    key = os.getenv("SECRET_KEY", "").strip()
    if len(key) < 32:
        raise RuntimeError("SECRET_KEY must be set to at least 32 characters")
    return key


def cors_origins() -> list[str]:
    raw = os.getenv("CORS_ORIGINS", "http://localhost:5195,https://barazaninaor.github.io")
    return [origin.strip().rstrip("/") for origin in raw.split(",") if origin.strip()]
