import uuid

import pytest
from flask import jsonify
from flask_jwt_extended import create_access_token

from app import create_app
from app.api.decorators import (
    require_business_permission,
    require_location_permission,
)
from app.core.models import Business, BusinessLocation, User, UserLocationAccess
from app.core.services.authorization import (
    BUSINESS_MANAGE,
    LOCATION_DATA_READ_ASSIGNED,
)
from app.extensions import db


class TestConfig:
    TESTING = True
    SECRET_KEY = "authorization-errors-test-secret"
    JWT_SECRET_KEY = "authorization-errors-test-jwt-secret"
    JWT_ACCESS_TOKEN_EXPIRES = 900
    RATELIMIT_STORAGE_URI = "memory://"
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    CORS_ORIGINS = ()


TABLES = (
    Business.__table__,
    User.__table__,
    BusinessLocation.__table__,
    UserLocationAccess.__table__,
)


class FakeRedis:
    def exists(self, _key):
        return 0


@pytest.fixture
def app():
    app = create_app(TestConfig)
    app.extensions["vendora_jwt_redis"] = FakeRedis()

    @app.get("/authorization/business")
    @require_business_permission(BUSINESS_MANAGE)
    def manage_business():
        return jsonify(status="ok")

    @app.get("/authorization/location/<location_id>")
    @require_location_permission(LOCATION_DATA_READ_ASSIGNED)
    def read_location(location_id):
        return jsonify(location_id=location_id)

    with app.app_context():
        with db.engine.connect() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        db.metadata.create_all(bind=db.engine, tables=TABLES)
        yield app
        db.session.remove()
        db.metadata.drop_all(bind=db.engine, tables=TABLES)


@pytest.fixture
def client(app):
    return app.test_client()


def create_user(business, email, role):
    return User(
        business=business,
        first_name="Test",
        last_name="User",
        email=email,
        password_hash="test-hash",
        role=role,
    )


def access_token(user, **claims):
    additional_claims = {
        "sid": str(uuid.uuid4()),
        "token_version": user.token_version,
        "business_id": "untrusted-business",
        "role": "untrusted-role",
    }
    additional_claims.update(claims)
    return create_access_token(
        identity=user.id,
        additional_claims=additional_claims,
    )


def test_missing_authentication_returns_consistent_401(client):
    response = client.get("/authorization/business")

    assert response.status_code == 401
    assert response.get_json() == {
        "error": {
            "code": "invalid_token",
            "message": "Authentication is no longer valid.",
        }
    }


def test_insufficient_role_returns_generic_403(client, app):
    business = Business(name="Business", slug="business")
    staff = create_user(business, "staff@example.test", "staff")
    db.session.add(staff)
    db.session.commit()
    token = access_token(staff, role="owner", business_id="another-business")

    response = client.get(
        "/authorization/business",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 403
    assert response.get_json() == {
        "error": {
            "code": "permission_denied",
            "message": "You do not have permission to perform this action.",
        }
    }


def test_inaccessible_cross_business_and_inactive_locations_share_generic_404(
    client,
):
    business_a = Business(name="Business A", slug="business-a")
    business_b = Business(name="Business B", slug="business-b")
    staff = create_user(business_a, "staff@example.test", "staff")
    own_location = BusinessLocation(
        business=business_a,
        slug="own",
        name="Own",
        timezone="UTC",
    )
    other_location = BusinessLocation(
        business=business_b,
        slug="other",
        name="Other",
        timezone="UTC",
    )
    inactive_location = BusinessLocation(
        business=business_a,
        slug="inactive",
        name="Inactive",
        timezone="UTC",
        status="inactive",
    )
    db.session.add_all([staff, own_location, other_location, inactive_location])
    db.session.commit()
    token = access_token(staff)
    headers = {"Authorization": f"Bearer {token}"}

    responses = [
        client.get(f"/authorization/location/{own_location.id}", headers=headers),
        client.get(f"/authorization/location/{other_location.id}", headers=headers),
        client.get(f"/authorization/location/{inactive_location.id}", headers=headers),
        client.get("/authorization/location/missing", headers=headers),
    ]
    assert [response.status_code for response in responses] == [404, 404, 404, 404]
    assert all(
        response.get_json()
        == {
            "error": {
                "code": "not_found",
                "message": "Resource not found.",
            }
        }
        for response in responses
    )
