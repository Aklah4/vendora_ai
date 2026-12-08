import uuid
from datetime import timedelta

import pytest
from flask_jwt_extended import (
    create_access_token,
    create_refresh_token,
    decode_token,
    jwt_required,
)
from sqlalchemy import select, update

from app import create_app
from app.api.routes import auth as auth_routes
from app.core.models import Business, User
from app.core.services.authentication import AuthenticationPersistenceError
from app.extensions import db


class TestConfig:
    TESTING = True
    SECRET_KEY = "auth-refresh-test-secret-0123456789"
    JWT_SECRET_KEY = "auth-refresh-test-jwt-secret-0123456789"
    JWT_ACCESS_TOKEN_EXPIRES = 900
    JWT_REFRESH_TOKEN_EXPIRES = 2592000
    RATELIMIT_STORAGE_URI = "memory://"
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    CORS_ORIGINS = ("http://localhost:5173",)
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

    def exists(self, _key):
        return int(_key in self.keys)


@pytest.fixture
def app():
    app = create_app(TestConfig)
    app.extensions["vendora_jwt_redis"] = FakeRedis()
    with app.app_context():
        db.metadata.create_all(bind=db.engine, tables=TABLES)
        yield app
        db.session.remove()
        db.metadata.drop_all(bind=db.engine, tables=TABLES)


@pytest.fixture
def client(app):
    return app.test_client()


def create_user(*, user_status="active", business_status="active"):
    suffix = uuid.uuid4().hex
    business = Business(
        name="Refresh Business",
        slug=f"refresh-business-{suffix}",
        status=business_status,
    )
    user = User(
        business=business,
        first_name="Jordan",
        last_name="Owner",
        email=f"owner-{suffix}@example.com",
        role="owner",
        status=user_status,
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
    return response.get_json()


def set_refresh_cookie(client, app, token):
    client.set_cookie(
        app.config["JWT_REFRESH_COOKIE_NAME"],
        token,
        path=app.config["JWT_REFRESH_COOKIE_PATH"],
    )


def set_legacy_refresh_cookie(client, app, token):
    client.set_cookie(
        app.config["JWT_REFRESH_COOKIE_NAME"],
        token,
        path=app.config["JWT_REFRESH_COOKIE_LEGACY_PATH"],
    )


def test_refresh_uses_current_database_claims(client, app):
    user, business = create_user()
    login(client, user)
    user.role = "admin"
    db.session.commit()
    sid = str(uuid.uuid4())
    stale_refresh_token = create_refresh_token(
        identity=user.id,
        additional_claims={
            "business_id": "stale-business",
            "role": "staff",
            "token_version": user.token_version,
            "sid": sid,
        },
    )
    csrf = decode_token(stale_refresh_token)["csrf"]
    set_refresh_cookie(client, app, stale_refresh_token)

    response = client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-TOKEN": csrf},
    )

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    body = response.get_json()
    assert body["token_type"] == "Bearer"
    assert body["access_token"]
    assert "refresh_token" not in body
    with app.app_context():
        access_token = decode_token(body["access_token"])
    assert access_token["sub"] == user.id
    assert access_token["type"] == "access"
    assert access_token["business_id"] == business.id
    assert access_token["role"] == "admin"
    assert access_token["token_version"] == user.token_version
    assert access_token["sid"] == sid
    cookie_headers = response.headers.getlist("Set-Cookie")
    assert any(
        "path=/api/v1/auth;" in cookie.lower()
        and cookie.startswith("vendora_refresh_token=")
        for cookie in cookie_headers
    )
    assert any(
        "path=/api/v1/auth/refresh" in cookie.lower() and "max-age=0" in cookie.lower()
        for cookie in cookie_headers
        if cookie.startswith("vendora_refresh_token=")
    )


def test_refresh_migrates_legacy_path_cookie_after_verification(client, app):
    user, _business = create_user()
    with app.app_context():
        token = create_refresh_token(
            identity=user.id,
            additional_claims={
                "token_version": user.token_version,
                "sid": str(uuid.uuid4()),
            },
        )
        csrf = decode_token(token)["csrf"]
    set_legacy_refresh_cookie(client, app, token)

    response = client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-TOKEN": csrf},
    )

    assert response.status_code == 200
    cookie_headers = response.headers.getlist("Set-Cookie")
    assert any(
        cookie.startswith("vendora_refresh_token=")
        and "path=/api/v1/auth;" in cookie.lower()
        and "max-age=" in cookie.lower()
        for cookie in cookie_headers
    )
    assert any(
        cookie.startswith("vendora_refresh_token=")
        and "path=/api/v1/auth/refresh" in cookie.lower()
        and "max-age=0" in cookie.lower()
        for cookie in cookie_headers
    )


def test_refresh_rechecks_session_revocation_before_issuing_access(
    client, app, monkeypatch
):
    user, _business = create_user()
    body = login(client, user)
    with app.app_context():
        sid = decode_token(body["access_token"])["sid"]
    original_lookup = auth_routes.load_active_user_for_refresh

    def revoke_after_initial_validation(user_id):
        account = original_lookup(user_id)
        app.extensions["vendora_jwt_redis"].keys[
            f"vendora:jwt:revoked-session:{sid}"
        ] = ("1", 60)
        return account

    monkeypatch.setattr(
        auth_routes,
        "load_active_user_for_refresh",
        revoke_after_initial_validation,
    )
    response = client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-TOKEN": body["csrf_token"]},
    )

    assert response.status_code == 401


def test_refresh_discards_access_if_session_is_revoked_during_mint(
    client, app, monkeypatch
):
    user, _business = create_user()
    body = login(client, user)
    with app.app_context():
        sid = decode_token(body["access_token"])["sid"]
    original_create_access_token = auth_routes.create_access_token

    def revoke_during_mint(*args, **kwargs):
        token = original_create_access_token(*args, **kwargs)
        app.extensions["vendora_jwt_redis"].keys[
            f"vendora:jwt:revoked-session:{sid}"
        ] = ("1", 60)
        return token

    monkeypatch.setattr(auth_routes, "create_access_token", revoke_during_mint)
    response = client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-TOKEN": body["csrf_token"]},
    )

    assert response.status_code == 401


def test_refresh_does_not_accept_client_supplied_sid(client, app):
    user, _business = create_user()
    login_body = login(client, user)
    with app.app_context():
        original_sid = decode_token(login_body["access_token"])["sid"]

    response = client.post(
        "/api/v1/auth/refresh?sid=query-supplied-sid",
        json={"sid": "body-supplied-sid"},
        headers={"X-CSRF-TOKEN": login_body["csrf_token"]},
    )

    assert response.status_code == 200
    with app.app_context():
        refreshed_access = decode_token(response.get_json()["access_token"])
    assert refreshed_access["sid"] == original_sid


def test_refresh_csrf_bootstrap_returns_token_for_frontend(client):
    user, _ = create_user()
    login_body = login(client, user)

    response = client.get("/api/v1/auth/refresh/csrf")

    assert response.status_code == 200
    assert response.get_json() == {"csrf_token": login_body["csrf_token"]}
    assert response.headers["Cache-Control"] == "no-store"


def test_refresh_database_failure_returns_service_unavailable(client, app, monkeypatch):
    user, _business = create_user()
    login_body = login(client, user)

    def fail_refresh_lookup(_user_id):
        raise AuthenticationPersistenceError

    monkeypatch.setattr(
        auth_routes,
        "load_active_user_for_refresh",
        fail_refresh_lookup,
    )
    response = client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-TOKEN": login_body["csrf_token"]},
    )

    assert response.status_code == 503
    assert response.get_json()["error"]["code"] == "authentication_unavailable"


def test_refresh_rejects_missing_cookie(client):
    response = client.post("/api/v1/auth/refresh")

    assert response.status_code == 401


def test_refresh_rejects_expired_token(client, app):
    user, _ = create_user()
    with app.app_context():
        token = create_refresh_token(
            identity=user.id,
            expires_delta=timedelta(seconds=-1),
        )
        csrf = decode_token(token, allow_expired=True)["csrf"]
    set_refresh_cookie(client, app, token)

    response = client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-TOKEN": csrf},
    )

    assert response.status_code == 401


def test_refresh_rejects_invalid_token(client, app):
    set_refresh_cookie(client, app, "not-a-valid-jwt")

    response = client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-TOKEN": "not-a-csrf-token"},
    )

    assert response.status_code == 401


def test_refresh_rejects_access_token_in_refresh_cookie(client, app):
    user, _business = create_user()
    with app.app_context():
        token = create_access_token(
            identity=user.id,
            additional_claims={
                "token_version": user.token_version,
                "sid": str(uuid.uuid4()),
            },
        )
        csrf = decode_token(token)["csrf"]
    set_refresh_cookie(client, app, token)

    response = client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-TOKEN": csrf},
    )

    assert response.status_code == 401


def test_refresh_token_is_rejected_as_access_token(client, app):
    user, _ = create_user()
    token = create_refresh_token(
        identity=user.id,
        additional_claims={
            "token_version": user.token_version,
            "sid": str(uuid.uuid4()),
        },
    )

    @jwt_required()
    def protected_resource():
        return "ok"

    app.add_url_rule(
        "/test-protected",
        "test_protected",
        protected_resource,
    )
    response = client.get(
        "/test-protected",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401


@pytest.mark.parametrize("csrf_header", [None, "invalid-csrf-token"])
def test_refresh_rejects_missing_or_invalid_csrf(client, user, csrf_header):
    login(client, user)
    headers = {} if csrf_header is None else {"X-CSRF-TOKEN": csrf_header}

    response = client.post("/api/v1/auth/refresh", headers=headers)

    assert response.status_code == 401


@pytest.fixture
def user(app):
    return create_user()[0]


@pytest.mark.parametrize(
    ("user_status", "business_status"),
    [
        ("inactive", "active"),
        ("suspended", "active"),
        ("active", "inactive"),
    ],
)
def test_refresh_rejects_inactive_users_or_businesses(
    client, user_status, business_status
):
    user, business = create_user()
    login_body = login(client, user)
    user.status = user_status
    business.status = business_status
    db.session.commit()

    response = client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-TOKEN": login_body["csrf_token"]},
    )

    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "invalid_token"


def test_refresh_rejects_deleted_user(client):
    user, _ = create_user()
    login_body = login(client, user)
    user_id = user.id
    db.session.delete(user)
    db.session.commit()

    response = client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-TOKEN": login_body["csrf_token"]},
    )

    assert db.session.scalar(select(User.id).where(User.id == user_id)) is None
    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "invalid_token"


def test_refresh_rejects_user_with_missing_business(client, user):
    login_body = login(client, user)
    db.session.execute(
        update(User).where(User.id == user.id).values(business_id="missing-business")
    )
    db.session.commit()
    db.session.expire_all()

    response = client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-TOKEN": login_body["csrf_token"]},
    )

    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "invalid_token"


def test_refresh_preflight_allows_credentialed_frontend(client):
    origin = "http://localhost:5173"
    response = client.options(
        "/api/v1/auth/refresh",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "X-CSRF-TOKEN",
        },
    )

    assert response.status_code == 200
    assert response.headers["Access-Control-Allow-Origin"] == origin
    assert response.headers["Access-Control-Allow-Credentials"] == "true"
    assert "x-csrf-token" in response.headers["Access-Control-Allow-Headers"].lower()
