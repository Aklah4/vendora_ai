import json
import uuid
from datetime import datetime, timedelta, UTC

import pytest
from flask_jwt_extended import decode_token
from sqlalchemy import select

from app import create_app
from app.api.routes import auth as auth_routes
from app.core.models import Business, User
from app.core.services.authentication import (
    AuthenticationPersistenceError,
    authenticate_user,
)
from app.extensions import bcrypt, db, limiter


class TestConfig:
    TESTING = True
    SECRET_KEY = "auth-login-test-secret-0123456789"
    JWT_SECRET_KEY = "auth-login-test-jwt-secret-0123456789"
    JWT_ACCESS_TOKEN_EXPIRES = 900
    JWT_REFRESH_TOKEN_EXPIRES = 2592000
    RATELIMIT_STORAGE_URI = "memory://"
    RATELIMIT_ENABLED = False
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


class RateLimitConfig(TestConfig):
    RATELIMIT_ENABLED = True


TABLES = (Business.__table__, User.__table__)


@pytest.fixture
def app():
    app = create_app(TestConfig)
    with app.app_context():
        db.metadata.create_all(bind=db.engine, tables=TABLES)
        yield app
        db.session.remove()
        db.metadata.drop_all(bind=db.engine, tables=TABLES)


@pytest.fixture
def client(app):
    return app.test_client()


def create_user(
    *,
    email="owner@example.com",
    password="A-Strong-Password-123",
    user_status="active",
    business_status="active",
):
    suffix = uuid.uuid4().hex
    business = Business(
        name="Login Business",
        slug=f"login-business-{suffix}",
        status=business_status,
    )
    user = User(
        business=business,
        first_name="Jordan",
        last_name="Owner",
        email=email,
        role="owner",
        status=user_status,
        email_verified=False,
    )
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    return user, business


def login_payload(email="owner@example.com", password="A-Strong-Password-123"):
    return {"email": email, "password": password}


def as_utc(value):
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def test_login_issues_access_and_refresh_tokens_with_server_claims(client, app):
    user, business = create_user(email="  OWNER@EXAMPLE.COM  ")
    user.last_login_at = datetime.now(UTC) - timedelta(days=1)
    db.session.commit()
    previous_login = as_utc(user.last_login_at)

    response = client.post(
        "/api/v1/auth/login",
        json=login_payload(email=" OWNER@EXAMPLE.COM "),
    )

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    body = response.get_json()
    assert body["message"] == "Login successful."
    assert body["user"] == {
        "id": user.id,
        "first_name": "Jordan",
        "last_name": "Owner",
        "email": "owner@example.com",
        "role": "owner",
    }
    assert body["business"] == {"id": business.id, "name": business.name}
    assert body["access_token"]
    assert body["csrf_token"]
    assert "refresh_token" not in body
    assert "password" not in body
    assert "password_hash" not in body

    cookies = response.headers.getlist("Set-Cookie")
    refresh_cookie = next(
        cookie for cookie in cookies if cookie.startswith("vendora_refresh_token=")
    )
    csrf_cookie = next(
        cookie for cookie in cookies if cookie.startswith("vendora_refresh_csrf=")
    )
    refresh_token = refresh_cookie.split(";", 1)[0].split("=", 1)[1]
    csrf_cookie_value = csrf_cookie.split(";", 1)[0].split("=", 1)[1]
    assert "httponly" in refresh_cookie.lower()
    assert "path=/api/v1/auth" in refresh_cookie.lower()
    assert "max-age=2592000" in refresh_cookie.lower()
    assert "samesite=lax" in refresh_cookie.lower()
    assert "secure" not in refresh_cookie.lower()
    assert "domain=" not in refresh_cookie.lower()
    assert "httponly" not in csrf_cookie.lower()
    assert "path=/" in csrf_cookie.lower()
    assert csrf_cookie_value == body["csrf_token"]
    legacy_cookie = next(
        cookie
        for cookie in cookies
        if cookie.startswith("vendora_refresh_token=")
        and "path=/api/v1/auth/refresh" in cookie.lower()
    )
    assert "max-age=0" in legacy_cookie.lower()
    assert "httponly" in legacy_cookie.lower()

    with app.app_context():
        access = decode_token(body["access_token"])
        refresh = decode_token(refresh_token)

    for token, token_type, expires_in in (
        (access, "access", 900),
        (refresh, "refresh", 2592000),
    ):
        assert token["sub"] == user.id
        assert token["type"] == token_type
        assert token["business_id"] == business.id
        assert token["role"] == "owner"
        assert token["token_version"] == user.token_version
        assert token["exp"] - token["iat"] == expires_in

    sid = access["sid"]
    parsed_sid = uuid.UUID(sid)
    assert access["sid"] == refresh["sid"]
    assert parsed_sid.version == 4
    assert str(parsed_sid) == sid

    db.session.refresh(user)
    assert as_utc(user.last_login_at) > previous_login
    assert user.email_verified is False


def test_separate_logins_create_distinct_session_ids(client, app):
    user, _business = create_user()

    responses = [
        client.post(
            "/api/v1/auth/login",
            json=login_payload(email=user.email),
        )
        for _ in range(2)
    ]
    assert all(response.status_code == 200 for response in responses)

    with app.app_context():
        session_ids = [
            decode_token(response.get_json()["access_token"])["sid"]
            for response in responses
        ]

    assert session_ids[0] != session_ids[1]


def test_login_database_failure_returns_service_unavailable(client, monkeypatch):
    def fail_authentication(**_kwargs):
        raise AuthenticationPersistenceError

    monkeypatch.setattr(auth_routes, "authenticate_user", fail_authentication)
    response = client.post(
        "/api/v1/auth/login",
        json=login_payload(),
    )

    assert response.status_code == 503
    assert response.get_json()["error"]["code"] == "authentication_unavailable"


def test_login_returns_same_generic_401_for_invalid_or_ineligible_accounts(client):
    create_user()
    create_user(
        email="inactive@example.com",
        user_status="inactive",
    )
    create_user(
        email="suspended@example.com",
        user_status="suspended",
    )
    create_user(
        email="inactive-business@example.com",
        business_status="inactive",
    )

    attempts = (
        login_payload(email="missing@example.com"),
        login_payload(password="incorrect-password"),
        login_payload(email="inactive@example.com"),
        login_payload(email="suspended@example.com"),
        login_payload(email="inactive-business@example.com"),
        login_payload(email="not-an-email"),
    )
    responses = [
        client.post("/api/v1/auth/login", json=payload) for payload in attempts
    ]

    assert all(response.status_code == 401 for response in responses)
    assert all(response.get_json() == responses[0].get_json() for response in responses)
    assert responses[0].get_json() == {
        "error": {
            "code": "invalid_credentials",
            "message": "Email or password is incorrect.",
        }
    }


def test_login_requires_json_object_and_credentials(client):
    missing_credentials = client.post("/api/v1/auth/login", json={})
    assert missing_credentials.status_code == 400
    assert missing_credentials.get_json()["error"]["fields"] == {
        "email": "This field is required.",
        "password": "This field is required.",
    }

    malformed_json = client.post(
        "/api/v1/auth/login",
        data="{",
        content_type="application/json",
    )
    assert malformed_json.status_code == 400

    non_json = client.post("/api/v1/auth/login", data="{}")
    assert non_json.status_code == 415


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        (login_payload(email=""), "email"),
        (login_payload(email="   "), "email"),
        (login_payload(password=""), "password"),
    ],
)
def test_login_rejects_empty_credentials(client, payload, field):
    response = client.post("/api/v1/auth/login", json=payload)

    assert response.status_code == 400
    assert response.get_json()["error"]["fields"][field] == "Must not be empty."


def test_login_rejects_client_supplied_business_or_role(client):
    create_user()
    response = client.post(
        "/api/v1/auth/login",
        json=login_payload() | {"business_id": "attacker-business", "role": "owner"},
    )

    assert response.status_code == 400
    assert response.get_json()["error"]["fields"]["request"] == (
        "Unexpected fields are not allowed."
    )


def test_login_rejects_client_supplied_sid(client):
    create_user()
    response = client.post(
        "/api/v1/auth/login",
        json=login_payload() | {"sid": str(uuid.uuid4())},
    )

    assert response.status_code == 400
    assert response.get_json()["error"]["fields"]["request"] == (
        "Unexpected fields are not allowed."
    )


def test_login_rate_limit_uses_configured_memory_storage():
    rate_app = create_app(RateLimitConfig)
    with rate_app.app_context():
        db.metadata.create_all(bind=db.engine, tables=TABLES)
        client = rate_app.test_client()
        limiter.reset()
        try:
            responses = [
                client.post(
                    "/api/v1/auth/login",
                    json=login_payload(email=f"missing-{attempt}@example.com"),
                    environ_overrides={"REMOTE_ADDR": "198.51.100.41"},
                )
                for attempt in range(6)
            ]
        finally:
            limiter.reset()
            db.session.remove()
            db.metadata.drop_all(bind=db.engine, tables=TABLES)

    assert [response.status_code for response in responses[:5]] == [401] * 5
    assert responses[5].status_code == 429
    assert responses[5].get_json()["error"]["code"] == "rate_limit_exceeded"


def test_login_preserves_valid_multibyte_unicode_password(client):
    password = "  Unicode-Pāss🔐e\u0301  "
    create_user(password=password)

    response = client.post(
        "/api/v1/auth/login",
        json=login_payload(password=password),
    )

    assert response.status_code == 200


@pytest.mark.parametrize("email", ["owner@example.com", "missing@example.com"])
def test_login_handles_passwords_over_bcrypt_limit_as_invalid_credentials(
    client, email
):
    create_user()
    response = client.post(
        "/api/v1/auth/login",
        json=login_payload(email=email, password="é" * 37),
    )

    assert response.status_code == 401
    assert response.get_json() == {
        "error": {
            "code": "invalid_credentials",
            "message": "Email or password is incorrect.",
        }
    }


def test_login_treats_unencodable_password_as_invalid_credentials(client):
    payload = login_payload(password="\ud800")
    response = client.post(
        "/api/v1/auth/login",
        data=json.dumps(payload, ensure_ascii=True),
        content_type="application/json",
    )

    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "invalid_credentials"


@pytest.mark.parametrize(
    ("email", "user_status"),
    [
        ("missing@example.com", None),
        ("inactive@example.com", "inactive"),
    ],
)
def test_ineligible_account_paths_run_dummy_password_verification(
    client, monkeypatch, email, user_status
):
    if user_status is not None:
        create_user(email=email, user_status=user_status)

    check_password_hash = bcrypt.check_password_hash
    calls = []

    def record_check(password_hash, password):
        calls.append((password_hash, password))
        return check_password_hash(password_hash, password)

    monkeypatch.setattr(bcrypt, "check_password_hash", record_check)
    password = "A-Strong-Password-123"
    response = client.post(
        "/api/v1/auth/login",
        json=login_payload(email=email, password=password),
    )

    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "invalid_credentials"
    assert len(calls) == 1
    assert calls[0][1] == password


def test_authentication_rolls_back_and_reraises_unexpected_exceptions(
    client, monkeypatch
):
    user, _ = create_user()

    def raise_unexpected_error(_self, _password):
        raise RuntimeError("simulated password verification failure")

    monkeypatch.setattr(User, "check_password", raise_unexpected_error)

    with pytest.raises(RuntimeError, match="simulated password verification failure"):
        authenticate_user(email=user.email, password="A-Strong-Password-123")

    assert not db.session().in_transaction()


def test_login_lookup_uses_globally_unique_email(client):
    user, _ = create_user()
    assert (
        db.session.scalar(select(User.id).where(User.email == "owner@example.com"))
        == user.id
    )
