"""Settings loaded from environment / .env. Secrets live only in .env."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv


class ConfigError(RuntimeError):
    """A required setting is missing."""


def _require(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(f"Missing required setting {name} (see .env.example)")
    return value


@dataclass(frozen=True)
class Settings:
    pdf_password: str
    database_url: str

    def __repr__(self) -> str:  # never print secrets in logs
        return "Settings(pdf_password=***, database_url=***)"


def load_settings() -> Settings:
    load_dotenv()
    user = _require("POSTGRES_USER")
    password = _require("POSTGRES_PASSWORD")
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    db = _require("POSTGRES_DB")
    return Settings(
        pdf_password=_require("DIME_PDF_PASSWORD"),
        database_url=f"postgresql://{user}:{password}@{host}:{port}/{db}",
    )
