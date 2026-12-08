import pytest

from tests.conftest import (
    _integration_url,
    validate_postgresql_test_url,
    validate_redis_test_url,
)


def test_postgresql_test_url_accepts_only_disposable_local_database():
    value = "postgresql+psycopg2://ci-user:ci-password@127.0.0.1:55432/vendora_ci_test"
    assert validate_postgresql_test_url(value) == value


@pytest.mark.parametrize(
    "value",
    [
        "postgresql+psycopg2://user:pass@127.0.0.1:55432/vendora_dev",
        "postgresql+psycopg2://user:pass@127.0.0.1:55432/vendora_migration_test",
        "postgresql+psycopg2://user:pass@db.example.test:55432/vendora_ci_test",
        "postgresql+psycopg2://user:pass@127.0.0.1:5433/vendora_ci_test",
        "postgresql+psycopg2://user:pass@127.0.0.1:55432/vendora_ci_test?sslmode=disable",
    ],
)
def test_postgresql_test_url_rejects_non_ci_targets(value):
    with pytest.raises(ValueError):
        validate_postgresql_test_url(value)


def test_redis_test_url_accepts_only_dedicated_local_service():
    value = "redis://127.0.0.1:56379/0"
    assert validate_redis_test_url(value) == value


@pytest.mark.parametrize(
    "value",
    [
        "redis://127.0.0.1:6379/0",
        "redis://redis.example.test:56379/0",
        "redis://user:pass@127.0.0.1:56379/0",
        "redis://127.0.0.1:56379/1",
        "redis://127.0.0.1:56379/0?ssl_cert_reqs=none",
    ],
)
def test_redis_test_url_rejects_non_ci_targets(value):
    with pytest.raises(ValueError):
        validate_redis_test_url(value)


@pytest.mark.parametrize(
    ("url_env", "required_env", "validator"),
    [
        (
            "VENDORA_TEST_POSTGRESQL_URL",
            "VENDORA_REQUIRE_POSTGRESQL",
            validate_postgresql_test_url,
        ),
        (
            "VENDORA_TEST_REDIS_URL",
            "VENDORA_REQUIRE_REDIS",
            validate_redis_test_url,
        ),
    ],
)
def test_required_integration_url_fails_instead_of_skipping(
    monkeypatch,
    url_env,
    required_env,
    validator,
):
    monkeypatch.delenv(url_env, raising=False)
    monkeypatch.setenv(required_env, "1")

    with pytest.raises(pytest.fail.Exception):
        _integration_url(url_env, required_env, validator)
