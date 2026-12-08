import math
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
    JWT_ACCESS_TOKEN_EXPIRES = int(os.getenv("JWT_ACCESS_TOKEN_EXPIRES_SECONDS", "900"))
    JWT_REFRESH_TOKEN_EXPIRES = int(
        os.getenv("JWT_REFRESH_TOKEN_EXPIRES_SECONDS", "2592000")
    )
    SQLALCHEMY_DATABASE_URI = os.getenv("DATABASE_URL", "sqlite:///vendora.db")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    REDIS_URL = os.getenv("REDIS_URL")
    JWT_REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS = float(
        os.getenv("JWT_REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS", "2")
    )
    JWT_REDIS_SOCKET_TIMEOUT_SECONDS = float(
        os.getenv("JWT_REDIS_SOCKET_TIMEOUT_SECONDS", "2")
    )
    RATELIMIT_STORAGE_URI = REDIS_URL or (None if IS_PRODUCTION else "memory://")
    CORS_ORIGINS: ClassVar[list[str]] = [
        origin.strip()
        for origin in os.getenv(
            "CORS_ORIGINS",
            "" if IS_PRODUCTION else "http://localhost:5173",
        ).split(",")
        if origin.strip()
    ]
    JWT_COOKIE_SECURE = IS_PRODUCTION
    JWT_COOKIE_SAMESITE = os.getenv("JWT_COOKIE_SAMESITE", "Lax").strip().capitalize()
    JWT_COOKIE_DOMAIN = os.getenv("JWT_COOKIE_DOMAIN") or None
    JWT_COOKIE_CSRF_PROTECT = True
    JWT_CSRF_IN_COOKIES = True
    JWT_REFRESH_COOKIE_NAME = os.getenv(
        "JWT_REFRESH_COOKIE_NAME", "vendora_refresh_token"
    )
    JWT_REFRESH_COOKIE_PATH = "/api/v1/auth"
    JWT_REFRESH_COOKIE_LEGACY_PATH = "/api/v1/auth/refresh"
    JWT_REFRESH_CSRF_COOKIE_NAME = os.getenv(
        "JWT_REFRESH_CSRF_COOKIE_NAME", "vendora_refresh_csrf"
    )
    JWT_REFRESH_CSRF_COOKIE_PATH = os.getenv("JWT_REFRESH_CSRF_COOKIE_PATH", "/")
    JWT_REFRESH_CSRF_HEADER_NAME = os.getenv(
        "JWT_REFRESH_CSRF_HEADER_NAME", "X-CSRF-TOKEN"
    )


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
    samesite = config.get("JWT_COOKIE_SAMESITE", "Lax")
    if samesite not in {"Lax", "Strict", "None"}:
        raise ValueError("JWT_COOKIE_SAMESITE must be Lax, Strict, or None.")
    if samesite == "None" and not config.get("JWT_COOKIE_SECURE"):
        raise ValueError("SameSite=None cookies require JWT_COOKIE_SECURE=True.")

    for key in (
        "JWT_REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS",
        "JWT_REDIS_SOCKET_TIMEOUT_SECONDS",
    ):
        try:
            timeout = float(config.get(key))
        except (TypeError, ValueError):
            raise ValueError(f"{key} must be a positive finite number.") from None
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError(f"{key} must be a positive finite number.")

    if app_env not in {"prod", "production"}:
        return

    redis_url = config.get("REDIS_URL")
    try:
        redis_scheme = (
            urlsplit(redis_url).scheme if isinstance(redis_url, str) else None
        )
    except ValueError:
        redis_scheme = None
    if redis_scheme not in {"redis", "rediss"}:
        raise ProductionConfigurationError(
            "Production requires REDIS_URL configured with a redis:// or "
            "rediss:// URI for JWT revocation."
        )

    cors_origins = config.get("CORS_ORIGINS")
    if not isinstance(cors_origins, (list, tuple, set)) or not cors_origins:
        raise ProductionConfigurationError(
            "Production requires explicit CORS_ORIGINS for credentialed requests."
        )
    if any(not isinstance(origin, str) or "*" in origin for origin in cors_origins):
        raise ProductionConfigurationError(
            "Production CORS_ORIGINS must contain only explicit origins."
        )
    if not config.get("JWT_COOKIE_SECURE"):
        raise ProductionConfigurationError(
            "Production requires JWT_COOKIE_SECURE=True."
        )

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
