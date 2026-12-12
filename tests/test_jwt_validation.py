import time
import uuid

import pytest
from flask import g, jsonify, request
from flask_jwt_extended import (
    create_access_token,
    create_refresh_token,
    get_jwt_identity,
    jwt_required,
)
from redis.exceptions import ConnectionError as RedisConnectionError

from app import create_app
from app.api.decorators import require_business_permission
from app.core.services.authorization import BUSINESS_MANAGE, BUSINESS_READ
from app.core.models import Business, User
from app.core.services import jwt_validation, tenant_queries
from app.core.services.authentication import AuthenticationPersistenceError
from app.extensions import db


class TestConfig:
    TESTING = True
    SECRET_KEY = "jwt-validation-test-secret-0123456789"
    JWT_SECRET_KEY = "jwt-validation-test-jwt-secret-0123456789"
    JWT_ACCESS_TOKEN_EXPIRES = 900
    JWT_REFRESH_TOKEN_EXPIRES = 2592000
    RATELIMIT_STORAGE_URI = "memory://"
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
        self.fail_writes = False

    def exists(self, key):
        if self.fail_reads:
            raise RedisConnectionError("simulated Redis read failure")
        return int(key in self.keys)

    def set(self, key, value, ex):
        if self.fail_writes:
            raise RedisConnectionError("simulated Redis write failure")
        self.keys[key] = (value, ex)
        return True


@pytest.fixture
def app():
    app = create_app(TestConfig)
    app.extensions["vendora_jwt_redis"] = FakeRedis()

    @app.get("/jwt-protected")
    @jwt_required()
    def protected_resource():
        return jsonify(user_id=get_jwt_identity())

    @app.get("/jwt-tenant-protected")
    @jwt_required()
    def tenant_protected_resource():
        tenant_queries.tenant_select(
            User,
            authenticated_user_id=get_jwt_identity(),
            business_id=request.args["business_id"],
        )
        return jsonify(status="ok")

    @app.get("/jwt-business-protected")
    @require_business_permission(BUSINESS_READ)
    def business_protected_resource():
        return jsonify(
            business_id=g.business_context.business_id,
            role=g.business_context.role,
        )

    @app.get("/jwt-business-manage-protected")
    @require_business_permission(BUSINESS_MANAGE)
    def business_manage_protected_resource():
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
    business = Business(name="JWT Business", slug=f"jwt-business-{suffix}")
    user = User(
        business=business,
        first_name="Jordan",
        last_name="Owner",
        email=f"jwt-{suffix}@example.com",
        password_hash="test-hash",
        role="owner",
        status="active",
    )
    db.session.add(user)
    db.session.commit()
    return user, business


def issue_token(user, *, token_type="access", include_sid=True, **claims):
    additional_claims = {
        "business_id": "stale-business",
        "role": "stale-role",
        "token_version": user.token_version,
    }
    if include_sid:
        additional_claims["sid"] = str(uuid.uuid4())
    additional_claims.update(claims)
    creator = create_access_token if token_type == "access" else create_refresh_token
    return creator(identity=user.id, additional_claims=additional_claims)


def set_refresh_cookie(client, app, token):
    client.set_cookie(
        app.config["JWT_REFRESH_COOKIE_NAME"],
        token,
        path=app.config["JWT_REFRESH_COOKIE_PATH"],
    )


def test_current_database_version_status_and_stale_claims(client, app):
    user, _business = create_user()
    token = issue_token(user, role="stale-role", business_id="stale-business")

    response = client.get(
        "/jwt-protected",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.get_json() == {"user_id": user.id}

    user.token_version += 1
    db.session.commit()
    response = client.get(
        "/jwt-protected",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "invalid_token"


def test_authorization_uses_database_business_and_role_not_jwt_claims(client, app):
    user, business = create_user()
    other_business = Business(
        name="Other Business",
        slug=f"other-business-{uuid.uuid4().hex}",
    )
    db.session.add(other_business)
    db.session.commit()
    token = issue_token(
        user,
        role="staff",
        business_id=other_business.id,
    )

    response = client.get(
        "/jwt-business-protected",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.get_json() == {
        "business_id": business.id,
        "role": "owner",
    }

    user.role = "staff"
    db.session.commit()
    response = client.get(
        "/jwt-business-manage-protected",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 403
    assert response.get_json()["error"]["code"] == "permission_denied"


def test_legacy_token_without_token_version_is_rejected(client, app):
    user, _business = create_user()
    token = create_access_token(
        identity=user.id,
        additional_claims={"sid": str(uuid.uuid4())},
    )

    response = client.get(
        "/jwt-protected",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "invalid_token"


@pytest.mark.parametrize(
    ("token_type", "sid_claim", "include_sid"),
    [
        ("access", None, False),
        ("refresh", None, False),
        ("access", "", True),
        ("refresh", "", True),
        ("access", None, True),
        ("refresh", None, True),
        ("access", 123, True),
        ("refresh", 123, True),
        ("access", "not-a-uuid", True),
        ("refresh", "not-a-uuid", True),
        ("access", "00000000-0000-1000-8000-000000000000", True),
        ("refresh", "00000000-0000-1000-8000-000000000000", True),
        ("access", "A3A6B1F8-1E9B-4DF7-9B49-57B957CB1EE3", True),
        ("refresh", "A3A6B1F8-1E9B-4DF7-9B49-57B957CB1EE3", True),
        ("access", "a3a6b1f81e9b4df79b4957b957cb1ee3", True),
        ("refresh", "a3a6b1f81e9b4df79b4957b957cb1ee3", True),
    ],
)
def test_tokens_with_missing_or_noncanonical_sid_are_rejected(
    client, app, token_type, sid_claim, include_sid
):
    user, _business = create_user()
    claims = {} if not include_sid else {"sid": sid_claim}
    token = issue_token(
        user,
        token_type=token_type,
        include_sid=include_sid,
        **claims,
    )

    if token_type == "access":
        response = client.get(
            "/jwt-protected",
            headers={"Authorization": f"Bearer {token}"},
        )
    else:
        set_refresh_cookie(client, app, token)
        response = client.get("/api/v1/auth/refresh/csrf")

    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "invalid_token"


def test_refresh_token_is_rejected_as_access_token(client):
    user, _business = create_user()
    token = issue_token(user, token_type="refresh")

    response = client.get(
        "/jwt-protected",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401


@pytest.mark.parametrize(
    ("user_status", "business_status"),
    [
        ("suspended", "active"),
        ("inactive", "active"),
        ("active", "inactive"),
    ],
)
def test_current_account_status_is_checked_for_access_tokens(
    client, user_status, business_status
):
    user, business = create_user()
    token = issue_token(user)
    user.status = user_status
    business.status = business_status
    db.session.commit()

    response = client.get(
        "/jwt-protected",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "invalid_token"


@pytest.mark.parametrize("token_type", ["access", "refresh"])
def test_jti_blocklist_applies_to_access_and_refresh(client, app, token_type):
    user, _business = create_user()
    token = issue_token(user, token_type=token_type)
    with app.app_context():
        from flask_jwt_extended import decode_token

        jti = decode_token(token)["jti"]
    app.extensions["vendora_jwt_redis"].keys[f"vendora:jwt:revoked:{jti}"] = ("1", 60)

    if token_type == "access":
        response = client.get(
            "/jwt-protected",
            headers={"Authorization": f"Bearer {token}"},
        )
    else:
        set_refresh_cookie(client, app, token)
        response = client.get("/api/v1/auth/refresh/csrf")

    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "invalid_token"


@pytest.mark.parametrize("token_type", ["access", "refresh"])
def test_session_marker_revokes_access_and_refresh_tokens(client, app, token_type):
    user, _business = create_user()
    token = issue_token(user, token_type=token_type)
    with app.app_context():
        from flask_jwt_extended import decode_token

        sid = decode_token(token)["sid"]
    app.extensions["vendora_jwt_redis"].keys[f"vendora:jwt:revoked-session:{sid}"] = (
        "1",
        60,
    )

    if token_type == "access":
        response = client.get(
            "/jwt-protected",
            headers={"Authorization": f"Bearer {token}"},
        )
    else:
        set_refresh_cookie(client, app, token)
        response = client.get("/api/v1/auth/refresh/csrf")

    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "invalid_token"


@pytest.mark.parametrize("token_type", ["access", "refresh"])
def test_redis_read_failure_returns_503(client, app, token_type):
    user, _business = create_user()
    token = issue_token(user, token_type=token_type)
    app.extensions["vendora_jwt_redis"].fail_reads = True

    if token_type == "access":
        response = client.get(
            "/jwt-protected",
            headers={"Authorization": f"Bearer {token}"},
        )
    else:
        set_refresh_cookie(client, app, token)
        response = client.get("/api/v1/auth/refresh/csrf")

    assert response.status_code == 503
    assert response.get_json()["error"]["code"] == "authentication_unavailable"


def test_missing_redis_client_fails_closed(client, app):
    user, _business = create_user()
    app.extensions["vendora_jwt_redis"] = None
    token = issue_token(user)

    response = client.get(
        "/jwt-protected",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 503


def test_database_read_failure_returns_503(client, monkeypatch):
    user, _business = create_user()
    token = issue_token(user)

    def fail_database_read(_user_id, _token_version):
        raise AuthenticationPersistenceError

    monkeypatch.setattr(
        jwt_validation,
        "is_token_version_current",
        fail_database_read,
    )
    response = client.get(
        "/jwt-protected",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 503
    assert response.get_json()["error"]["code"] == "authentication_unavailable"


def test_tenant_membership_database_failure_returns_503(client, monkeypatch):
    user, business = create_user()
    token = issue_token(user)
    monkeypatch.setattr(
        jwt_validation,
        "is_token_version_current",
        lambda _user_id, _token_version: True,
    )

    def fail_membership_query(_statement):
        raise AuthenticationPersistenceError

    monkeypatch.setattr(db.session, "execute", fail_membership_query)
    response = client.get(
        f"/jwt-tenant-protected?business_id={business.id}",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 503
    assert response.get_json()["error"]["code"] == "authentication_unavailable"


def test_unexpected_validation_error_remains_a_server_error(client, app, monkeypatch):
    app.config["PROPAGATE_EXCEPTIONS"] = False
    user, _business = create_user()
    token = issue_token(user)

    def fail_unexpectedly(_user_id, _token_version):
        raise RuntimeError("unexpected validation failure")

    monkeypatch.setattr(
        jwt_validation,
        "is_token_version_current",
        fail_unexpectedly,
    )
    response = client.get(
        "/jwt-protected",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 500


def test_revocation_write_uses_remaining_token_lifetime(app):
    from app.core.services.token_revocation import revoke_jti

    client_stub = app.extensions["vendora_jwt_redis"]
    expiration = int(time.time()) + 60

    with app.app_context():
        ttl = revoke_jti("sample-jti", expiration)

    assert 1 <= ttl <= 60
    assert client_stub.keys["vendora:jwt:revoked:sample-jti"] == ("1", ttl)


def test_redis_write_failure_is_explicit(app):
    from app.core.services.token_revocation import (
        RevocationStoreUnavailable,
        revoke_jti,
    )

    app.extensions["vendora_jwt_redis"].fail_writes = True

    with app.app_context(), pytest.raises(RevocationStoreUnavailable):
        revoke_jti("sample-jti", int(time.time()) + 60)
