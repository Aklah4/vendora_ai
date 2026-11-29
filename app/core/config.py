import os
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlsplit

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(dotenv_path=PROJECT_ROOT / ".env")

APP_ENV = os.getenv("APP_ENV", os.getenv("FLASK_ENV", "development")).strip().lower()
IS_PRODUCTION = APP_ENV in {"prod", "production"}


class Config:
    """Application settings loaded from environment variables."""

    APP_ENV = APP_ENV
    SECRET_KEY = os.getenv("SECRET_KEY") or (
        None if IS_PRODUCTION else "dev-secret-change-me"
    )
    JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY") or (
        None if IS_PRODUCTION else SECRET_KEY
    )
    SQLALCHEMY_DATABASE_URI = os.getenv("DATABASE_URL", "sqlite:///vendora.db")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    REDIS_URL = os.getenv("REDIS_URL")
    RATELIMIT_STORAGE_URI = REDIS_URL or (None if IS_PRODUCTION else "memory://")
    CORS_ORIGINS: ClassVar[list[str]] = [
        origin.strip()
        for origin in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",")
        if origin.strip()
    ]


class ProductionConfigurationError(RuntimeError):
    """Raised when required production security configuration is missing or weak."""


def _is_secure_signing_key(value):
    if not isinstance(value, str):
        return False
    normalized = value.strip().lower()
    if len(normalized) < 32:
        return False
    return not any(
        marker in normalized
        for marker in ("change-me", "replace-me", "placeholder", "example")
    )


def validate_production_config(config):
    """Fail fast when production is configured with unsafe secrets or storage."""
    app_env = str(config.get("APP_ENV", "development")).strip().lower()
    if app_env not in {"prod", "production"}:
        return

    secret_key = config.get("SECRET_KEY")
    jwt_secret_key = config.get("JWT_SECRET_KEY")
    for key, value in (
        ("SECRET_KEY", secret_key),
        ("JWT_SECRET_KEY", jwt_secret_key),
    ):
        if not _is_secure_signing_key(value):
            raise ProductionConfigurationError(
                f"Production requires a unique, non-placeholder {key} "
                "with at least 32 characters."
            )
    if secret_key == jwt_secret_key:
        raise ProductionConfigurationError(
            "Production requires distinct SECRET_KEY and JWT_SECRET_KEY values."
        )

    storage_uri = config.get("RATELIMIT_STORAGE_URI") or config.get("REDIS_URL")
    if not isinstance(storage_uri, str) or urlsplit(storage_uri).scheme not in {
        "redis",
        "rediss",
    }:
        raise ProductionConfigurationError(
            "Production requires REDIS_URL configured with a redis:// or "
            "rediss:// URI for rate-limit storage."
        )
