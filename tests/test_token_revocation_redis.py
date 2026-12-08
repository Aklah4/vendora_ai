import time
import uuid
from datetime import timedelta

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app import create_app
from app.core.services.token_revocation import (
    RevocationStoreUnavailable,
    is_token_revoked,
    revoke_session_tokens,
)

pytestmark = pytest.mark.redis


class RedisIntegrationConfig:
    APP_ENV = "testing"
    TESTING = True
    SECRET_KEY = "redis-integration-test-secret"
    JWT_SECRET_KEY = "redis-integration-test-jwt-secret"
    JWT_ACCESS_TOKEN_EXPIRES = timedelta(minutes=5)
    RATELIMIT_STORAGE_URI = "memory://"
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    CORS_ORIGINS = ()
    REDIS_URL = None


@pytest.fixture
def redis_app(redis_test_url):
    config = type(
        "ConfiguredRedisIntegrationConfig",
        (RedisIntegrationConfig,),
        {"REDIS_URL": redis_test_url},
    )
    app = create_app(config)
    client = app.extensions["vendora_jwt_redis"]
    client.ping()
    try:
        yield app, client
    finally:
        client.close()


def _revocation_values():
    return (
        f"access-{uuid.uuid4().hex}",
        time.time() + 180,
        f"refresh-{uuid.uuid4().hex}",
        time.time() + 900,
        str(uuid.uuid4()),
    )


def _revocation_keys(access_jti, refresh_jti, sid):
    return (
        f"vendora:jwt:revoked:{access_jti}",
        f"vendora:jwt:revoked:{refresh_jti}",
        f"vendora:jwt:revoked-session:{sid}",
    )


def test_real_redis_lua_revokes_both_jtis_and_session(redis_app):
    app, client = redis_app
    values = _revocation_values()
    access_jti, access_exp, refresh_jti, refresh_exp, sid = values
    access_key, refresh_key, session_key = _revocation_keys(
        access_jti,
        refresh_jti,
        sid,
    )
    keys = (access_key, refresh_key, session_key)

    try:
        client.delete(*keys)
        with app.app_context():
            session_ttl = revoke_session_tokens(*values)
            assert is_token_revoked(access_jti, sid)

        assert client.exists(access_key)
        assert client.exists(refresh_key)
        assert client.exists(session_key)
        assert 0 < client.ttl(access_key) <= 181
        assert 0 < client.ttl(refresh_key) <= 901
        assert client.ttl(session_key) > client.ttl(refresh_key)
        assert session_ttl > 900
    finally:
        client.delete(*keys)


def test_real_lua_retry_is_safe_after_lost_acknowledgement(redis_app):
    app, client = redis_app
    values = _revocation_values()
    access_jti, _access_exp, refresh_jti, _refresh_exp, sid = values
    keys = _revocation_keys(access_jti, refresh_jti, sid)

    class LoseAcknowledgementOnce:
        def __init__(self, wrapped_client):
            self.wrapped_client = wrapped_client
            self.calls = 0

        def eval(self, *args):
            self.calls += 1
            result = self.wrapped_client.eval(*args)
            if self.calls == 1:
                raise RedisConnectionError("simulated lost acknowledgement")
            return result

    wrapper = LoseAcknowledgementOnce(client)
    try:
        client.delete(*keys)
        app.extensions["vendora_jwt_redis"] = wrapper
        with app.app_context(), pytest.raises(RevocationStoreUnavailable):
            revoke_session_tokens(*values)

        assert all(client.exists(key) for key in keys)
        app.extensions["vendora_jwt_redis"] = client
        with app.app_context():
            revoke_session_tokens(*values)
            assert is_token_revoked(access_jti, sid)
        assert wrapper.calls == 1
        assert all(client.exists(key) for key in keys)
    finally:
        app.extensions["vendora_jwt_redis"] = client
        client.delete(*keys)
