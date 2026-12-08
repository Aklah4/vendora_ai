import uuid

import pytest
from flask import jsonify
from flask_jwt_extended import (
    create_access_token,
    create_refresh_token,
    decode_token,
    jwt_required,
)
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.exc import SQLAlchemyError

from app import create_app
from app.api.routes import auth as auth_routes
from app.core.models import Business, User
from app.core.services import jwt_validation
from app.core.services.authentication import (
    AuthenticationPersistenceError,
    increment_user_token_version,
)
from app.extensions import db


class TestConfig:
    TESTING = True
    SECRET_KEY = "auth-logout-test-secret-0123456789"
    JWT_SECRET_KEY = "auth-logout-test-jwt-secret-0123456789"
    JWT_ACCESS_TOKEN_EXPIRES = 900
    JWT_REFRESH_TOKEN_EXPIRES = 2592000
    RATELIMIT_STORAGE_URI = "memory://"
    RATELIMIT_ENABLED = False
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    CORS_ORIGINS = ()
    JWT_COOKIE_SECURE = False
    JWT_COOKIE_SAMESITE = "Lax"
    JWT_COOKIE_DOMAIN = None
    JWT_COOKIE_CSRF_PROTECT = True
    JWT_CSRF_IN_COOKIES = True
    JWT_REFRESH_COOKIE_NAME = "vendora_refresh_token"
    JWT_REFRESH_COOKIE_PATH = "/api/v1/auth"
    JWT_REFRESH_COOKIE_LEGACY_PATH = "/api/v1/auth/refresh"
    JWT_REFRESH_CSRF_COOKIE_NAME = "vendora_refresh_csrf"
    JWT_REFRESH_CSRF_COOKIE_PATH = "/"
    JWT_REFRESH_CSRF_HEADER_NAME = "X-CSRF-TOKEN"


TABLES = (Business.__table__, User.__table__)


class FakeRedis:
    def __init__(self):
        self.keys = {}
        self.fail_reads = False
        self.failure_mode = None
        self.eval_calls = []

    def exists(self, key):
        if self.fail_reads:
            raise RedisConnectionError("simulated Redis read failure")
        return int(key in self.keys)

    def eval(self, script, numkeys, *args):
        self.eval_calls.append((script, numkeys, args))
        if self.failure_mode == "before":
            raise RedisConnectionError("simulated Redis write failure")

        access_key, refresh_key, session_key = args[:3]
        access_ttl, refresh_ttl, session_ttl = args[3:]
        self.keys[session_key] = ("1", session_ttl)
        if self.failure_mode == "after_session":
            raise RedisConnectionError("simulated partial script failure")
        self.keys[access_key] = ("1", access_ttl)
        self.keys[refresh_key] = ("1", refresh_ttl)
        if self.failure_mode == "lost_ack":
            raise RedisConnectionError("simulated lost Redis acknowledgement")
        return 1


@pytest.fixture
def app():
    app = create_app(TestConfig)
    app.extensions["vendora_jwt_redis"] = FakeRedis()

    @app.get("/access-protected")
    @jwt_required()
    def access_protected():
        return jsonify(status="ok")

    with app.app_context():
        db.metadata.create_all(bind=db.engine, tables=TABLES)
        yield app
        db.session.remove()
        db.metadata.drop_all(bind=db.engine, tables=TABLES)


@pytest.fixture
def client(app):
    return app.test_client()


def create_user():
    suffix = uuid.uuid4().hex
    business = Business(
        name="Logout Business",
        slug=f"logout-business-{suffix}",
    )
    user = User(
        business=business,
        first_name="Jordan",
        last_name="Owner",
        email=f"owner-{suffix}@example.com",
        role="owner",
    )
    user.set_password("A-Strong-Password-123")
    db.session.add(user)
    db.session.commit()
    return user, business


def login(client, user):
    response = client.post(
        "/api/v1/auth/login",
        json={
            "email": user.email,
            "password": "A-Strong-Password-123",
        },
    )
    assert response.status_code == 200
    refresh_cookie = next(
        cookie
        for cookie in response.headers.getlist("Set-Cookie")
        if cookie.startswith("vendora_refresh_token=")
        and "path=/api/v1/auth;" in cookie.lower()
    )
    refresh_token = refresh_cookie.split(";", 1)[0].split("=", 1)[1]
    return response.get_json(), refresh_token


def set_refresh_cookie(client, app, refresh_token, *, legacy=False):
    path_key = "JWT_REFRESH_COOKIE_LEGACY_PATH" if legacy else "JWT_REFRESH_COOKIE_PATH"
    client.set_cookie(
        app.config["JWT_REFRESH_COOKIE_NAME"],
        refresh_token,
        path=app.config[path_key],
    )


def cookie_header(response, name, path):
    return next(
        cookie
        for cookie in response.headers.getlist("Set-Cookie")
        if cookie.startswith(f"{name}=") and f"path={path}" in cookie.lower()
    )


def test_logout_revokes_entire_session_but_preserves_other_sessions(client, app):
    user, _business = create_user()
    first_body, first_refresh = login(client, user)
    with app.app_context():
        access_claims = decode_token(first_body["access_token"])
        sid = access_claims["sid"]
        older_access = create_access_token(
            identity=user.id,
            additional_claims={
                "token_version": user.token_version,
                "sid": sid,
            },
        )

    second_body, second_refresh = login(client, user)
    set_refresh_cookie(client, app, first_refresh)
    response = client.post(
        "/api/v1/auth/logout",
        headers={
            "Authorization": f"Bearer {first_body['access_token']}",
            "X-CSRF-TOKEN": first_body["csrf_token"],
        },
    )

    assert response.status_code == 204
    redis = app.extensions["vendora_jwt_redis"]
    with app.app_context():
        refresh_claims = decode_token(first_refresh)
    assert f"vendora:jwt:revoked:{access_claims['jti']}" in redis.keys
    assert f"vendora:jwt:revoked:{refresh_claims['jti']}" in redis.keys
    session_key = f"vendora:jwt:revoked-session:{sid}"
    assert (
        redis.keys[session_key][1]
        > redis.keys[f"vendora:jwt:revoked:{refresh_claims['jti']}"][1]
    )
    assert len(redis.eval_calls) == 1
    assert (
        cookie_header(
            response,
            "vendora_refresh_token",
            "/api/v1/auth",
        )
        .lower()
        .find("expires=thu, 01 jan 1970")
        >= 0
    )
    assert (
        cookie_header(
            response,
            "vendora_refresh_token",
            "/api/v1/auth/refresh",
        )
        .lower()
        .find("max-age=0")
        >= 0
    )
    assert (
        cookie_header(
            response,
            "vendora_refresh_csrf",
            "/",
        )
        .lower()
        .find("expires=thu, 01 jan 1970")
        >= 0
    )

    for token in (first_body["access_token"], older_access):
        rejected = client.get(
            "/access-protected",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert rejected.status_code == 401

    other_session = client.get(
        "/access-protected",
        headers={"Authorization": f"Bearer {second_body['access_token']}"},
    )
    assert other_session.status_code == 200
    set_refresh_cookie(client, app, second_refresh)
    other_refresh = client.get("/api/v1/auth/refresh/csrf")
    assert other_refresh.status_code == 200


def test_logout_rejects_mismatched_token_pairs_without_revoking(client, app):
    user, _business = create_user()
    first_body, _first_refresh = login(client, user)
    second_body, second_refresh = login(client, user)
    set_refresh_cookie(client, app, second_refresh)

    response = client.post(
        "/api/v1/auth/logout",
        headers={
            "Authorization": f"Bearer {first_body['access_token']}",
            "X-CSRF-TOKEN": second_body["csrf_token"],
        },
    )

    assert response.status_code == 401
    assert app.extensions["vendora_jwt_redis"].eval_calls == []


def test_logout_rejects_mismatched_subjects(client, app):
    access_user, _access_business = create_user()
    refresh_user, _refresh_business = create_user()
    sid = str(uuid.uuid4())
    with app.app_context():
        access_token = create_access_token(
            identity=access_user.id,
            additional_claims={
                "token_version": access_user.token_version,
                "sid": sid,
            },
        )
        refresh_token = create_refresh_token(
            identity=refresh_user.id,
            additional_claims={
                "token_version": refresh_user.token_version,
                "sid": sid,
            },
        )
        csrf = decode_token(refresh_token)["csrf"]
    set_refresh_cookie(client, app, refresh_token)

    response = client.post(
        "/api/v1/auth/logout",
        headers={
            "Authorization": f"Bearer {access_token}",
            "X-CSRF-TOKEN": csrf,
        },
    )

    assert response.status_code == 401
    assert app.extensions["vendora_jwt_redis"].eval_calls == []


def test_logout_rejects_mismatched_token_versions(client, app, monkeypatch):
    user, _business = create_user()
    sid = str(uuid.uuid4())
    with app.app_context():
        access_token = create_access_token(
            identity=user.id,
            additional_claims={
                "token_version": user.token_version,
                "sid": sid,
            },
        )
        refresh_token = create_refresh_token(
            identity=user.id,
            additional_claims={
                "token_version": user.token_version + 1,
                "sid": sid,
            },
        )
        csrf = decode_token(refresh_token)["csrf"]
    set_refresh_cookie(client, app, refresh_token)
    monkeypatch.setattr(
        jwt_validation,
        "is_token_version_current",
        lambda _user_id, _token_version: True,
    )

    response = client.post(
        "/api/v1/auth/logout",
        headers={
            "Authorization": f"Bearer {access_token}",
            "X-CSRF-TOKEN": csrf,
        },
    )

    assert response.status_code == 401
    assert app.extensions["vendora_jwt_redis"].eval_calls == []


@pytest.mark.parametrize("csrf_header", [None, "invalid-csrf-token"])
def test_logout_requires_refresh_cookie_and_valid_csrf(client, app, csrf_header):
    user, _business = create_user()
    body, refresh_token = login(client, user)
    set_refresh_cookie(client, app, refresh_token)
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    if csrf_header is not None:
        headers["X-CSRF-TOKEN"] = csrf_header

    response = client.post("/api/v1/auth/logout", headers=headers)

    assert response.status_code == 401
    assert app.extensions["vendora_jwt_redis"].eval_calls == []


def test_logout_rejects_missing_refresh_cookie(client):
    user, _business = create_user()
    body, _refresh_token = login(client, user)
    client.delete_cookie(
        "vendora_refresh_token",
        path="/api/v1/auth",
    )

    response = client.post(
        "/api/v1/auth/logout",
        headers={
            "Authorization": f"Bearer {body['access_token']}",
            "X-CSRF-TOKEN": body["csrf_token"],
        },
    )

    assert response.status_code == 401


@pytest.mark.parametrize("failure_mode", ["before", "after_session"])
def test_logout_redis_failures_never_report_success(client, app, failure_mode):
    user, _business = create_user()
    body, refresh_token = login(client, user)
    set_refresh_cookie(client, app, refresh_token)
    redis = app.extensions["vendora_jwt_redis"]
    redis.failure_mode = failure_mode

    response = client.post(
        "/api/v1/auth/logout",
        headers={
            "Authorization": f"Bearer {body['access_token']}",
            "X-CSRF-TOKEN": body["csrf_token"],
        },
    )

    assert response.status_code == 503
    assert not any(
        cookie.startswith("vendora_refresh_token=") and "max-age=0" in cookie.lower()
        for cookie in response.headers.getlist("Set-Cookie")
    )
    if failure_mode == "after_session":
        assert any("revoked-session:" in key for key in redis.keys)
        assert (
            client.get(
                "/access-protected",
                headers={"Authorization": f"Bearer {body['access_token']}"},
            ).status_code
            == 401
        )


def test_lost_redis_acknowledgement_is_safe_and_retry_requires_login(client, app):
    user, _business = create_user()
    body, refresh_token = login(client, user)
    set_refresh_cookie(client, app, refresh_token)
    redis = app.extensions["vendora_jwt_redis"]
    redis.failure_mode = "lost_ack"

    first_response = client.post(
        "/api/v1/auth/logout",
        headers={
            "Authorization": f"Bearer {body['access_token']}",
            "X-CSRF-TOKEN": body["csrf_token"],
        },
    )

    assert first_response.status_code == 503
    assert len(redis.keys) == 3
    redis.failure_mode = None
    retry_response = client.post(
        "/api/v1/auth/logout",
        headers={
            "Authorization": f"Bearer {body['access_token']}",
            "X-CSRF-TOKEN": body["csrf_token"],
        },
    )
    assert retry_response.status_code == 401


def test_logout_all_increments_version_and_invalidates_old_tokens(client, app):
    user, _business = create_user()
    old_body, old_refresh = login(client, user)
    original_version = user.token_version

    response = client.post(
        "/api/v1/auth/logout-all",
        headers={"Authorization": f"Bearer {old_body['access_token']}"},
    )

    assert response.status_code == 204
    db.session.refresh(user)
    assert user.token_version == original_version + 1
    cookie_header(response, "vendora_refresh_token", "/api/v1/auth")
    cookie_header(response, "vendora_refresh_token", "/api/v1/auth/refresh")
    cookie_header(response, "vendora_refresh_csrf", "/")

    assert (
        client.get(
            "/access-protected",
            headers={"Authorization": f"Bearer {old_body['access_token']}"},
        ).status_code
        == 401
    )
    set_refresh_cookie(client, app, old_refresh)
    assert (
        client.get(
            "/api/v1/auth/refresh/csrf",
        ).status_code
        == 401
    )

    new_body, new_refresh = login(client, user)
    assert new_body["access_token"]
    set_refresh_cookie(client, app, new_refresh)
    assert (
        client.get(
            "/access-protected",
            headers={"Authorization": f"Bearer {new_body['access_token']}"},
        ).status_code
        == 200
    )
    assert client.get("/api/v1/auth/refresh/csrf").status_code == 200


def test_logout_all_database_failure_returns_503_without_clearing_cookies(
    client, monkeypatch
):
    user, _business = create_user()
    body, _refresh_token = login(client, user)

    def fail_increment(_user_id):
        raise AuthenticationPersistenceError

    monkeypatch.setattr(auth_routes, "increment_user_token_version", fail_increment)
    response = client.post(
        "/api/v1/auth/logout-all",
        headers={"Authorization": f"Bearer {body['access_token']}"},
    )

    assert response.status_code == 503
    assert not any(
        "max-age=0" in cookie.lower()
        for cookie in response.headers.getlist("Set-Cookie")
    )


@pytest.mark.parametrize("failure_stage", ["update", "commit"])
def test_token_version_update_or_commit_failure_is_explicit(
    app, monkeypatch, failure_stage
):
    user, _business = create_user()

    def fail_database_operation(*_args, **_kwargs):
        raise SQLAlchemyError("simulated database failure")

    target = "execute" if failure_stage == "update" else "commit"
    monkeypatch.setattr(db.session, target, fail_database_operation)

    with app.app_context():
        with pytest.raises(AuthenticationPersistenceError):
            increment_user_token_version(user.id)
        assert not db.session().in_transaction()
