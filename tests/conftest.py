import os
from urllib.parse import urlsplit

import pytest
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


_POSTGRESQL_REQUIRED_ENV = "VENDORA_REQUIRE_POSTGRESQL"
_POSTGRESQL_URL_ENV = "VENDORA_TEST_POSTGRESQL_URL"
_REDIS_REQUIRED_ENV = "VENDORA_REQUIRE_REDIS"
_REDIS_URL_ENV = "VENDORA_TEST_REDIS_URL"


def validate_postgresql_test_url(value):
    try:
        url = make_url(value)
    except (ArgumentError, TypeError):
        raise ValueError(
            "VENDORA_TEST_POSTGRESQL_URL must be a PostgreSQL URL."
        ) from None

    try:
        port = url.port
    except ValueError:
        raise ValueError("VENDORA_TEST_POSTGRESQL_URL must use port 55432.") from None

    if url.drivername != "postgresql+psycopg2":
        raise ValueError(
            "PostgreSQL integration tests require the configured psycopg2 driver."
        )
    if url.host != "127.0.0.1" or port != 55432:
        raise ValueError(
            "PostgreSQL integration tests require the isolated service at "
            "127.0.0.1:55432."
        )
    if url.database != "vendora_ci_test":
        raise ValueError(
            "PostgreSQL integration tests require the disposable "
            "vendora_ci_test database."
        )
    if url.query:
        raise ValueError("PostgreSQL test URLs must not contain query overrides.")
    return value


def validate_redis_test_url(value):
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise ValueError("VENDORA_TEST_REDIS_URL must be a valid Redis URL.") from None

    if (
        url.scheme != "redis"
        or url.hostname != "127.0.0.1"
        or port != 56379
        or url.path != "/0"
        or url.username
        or url.password
        or url.query
        or url.fragment
    ):
        raise ValueError(
            "Redis integration tests require the isolated service at "
            "redis://127.0.0.1:56379/0 without URL overrides."
        )
    return value


def _integration_url(url_env, required_env, validator):
    value = os.environ.get(url_env)
    required = os.environ.get(required_env, "").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    if not value:
        if required:
            pytest.fail(f"{url_env} is required when {required_env} is enabled.")
        pytest.skip(f"Set {url_env} to run this integration test.")
    try:
        return validator(value)
    except ValueError as error:
        pytest.fail(str(error))


@pytest.fixture(scope="session")
def postgresql_test_url():
    return _integration_url(
        _POSTGRESQL_URL_ENV,
        _POSTGRESQL_REQUIRED_ENV,
        validate_postgresql_test_url,
    )


@pytest.fixture(scope="session")
def redis_test_url():
    return _integration_url(
        _REDIS_URL_ENV,
        _REDIS_REQUIRED_ENV,
        validate_redis_test_url,
    )
