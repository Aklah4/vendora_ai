import json
from unittest.mock import Mock

import pytest
from sqlalchemy import select

from app import create_app
from app.core.models import Business, BusinessCapability, User
from app.core.services import business_registration
from app.core.services.business_registration import register_business_owner
from app.extensions import db


class TestConfig:
    TESTING = True
    SECRET_KEY = "auth-registration-test-secret"
    JWT_SECRET_KEY = "auth-registration-test-jwt-secret"
    RATELIMIT_STORAGE_URI = "memory://"
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    CORS_ORIGINS = ()


TABLES = (
    Business.__table__,
    User.__table__,
    BusinessCapability.__table__,
)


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


def registration_payload(**overrides):
    payload = {
        "business_name": "Example Store",
        "first_name": "John",
        "last_name": "Doe",
        "email": "john@example.com",
        "password": "A-Strong-Password-123",
    }
    payload.update(overrides)
    return payload


def test_health_endpoint_remains_available(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_registration_creates_business_and_owner_without_exposing_credentials(client):
    response = client.post(
        "/api/v1/auth/register",
        json=registration_payload(
            business_name="  Example Store  ",
            first_name=" John ",
            last_name=" Doe ",
            email=" JOHN@EXAMPLE.COM ",
        ),
    )

    assert response.status_code == 201
    body = response.get_json()
    assert body["message"] == "Business registered successfully."
    assert body["business"]["name"] == "Example Store"
    assert body["user"]["first_name"] == "John"
    assert body["user"]["last_name"] == "Doe"
    assert body["user"]["email"] == "john@example.com"
    assert body["user"]["role"] == "owner"
    assert "password" not in body
    assert "password_hash" not in body

    user = db.session.get(User, body["user"]["id"])
    assert user is not None
    assert user.role == "owner"
    assert user.status == "active"
    assert user.email_verified is False
    assert user.password_hash != registration_payload()["password"]
    assert user.check_password(registration_payload()["password"])

    business = db.session.get(Business, body["business"]["id"])
    assert business is not None
    assert business.slug == "example-store"
    assert user.business_id == business.id
    assert {
        capability.capability_key: capability.state
        for capability in business.capabilities
    } == {
        "products": "pending",
        "services": "pending",
    }


def test_registration_requires_json_object(client):
    no_content_type = client.post("/api/v1/auth/register", data="{}")
    assert no_content_type.status_code == 415
    assert no_content_type.get_json()["error"]["code"] == "invalid_content_type"

    malformed_json = client.post(
        "/api/v1/auth/register",
        data="{",
        content_type="application/json",
    )
    assert malformed_json.status_code == 400
    assert malformed_json.get_json()["error"]["code"] == "invalid_json"

    non_object = client.post("/api/v1/auth/register", json=["not", "an", "object"])
    assert non_object.status_code == 400
    assert non_object.get_json()["error"]["code"] == "invalid_json"


def test_registration_reports_missing_required_fields(client):
    response = client.post("/api/v1/auth/register", json={})

    assert response.status_code == 400
    assert response.get_json()["error"]["fields"] == {
        "business_name": "This field is required.",
        "email": "This field is required.",
        "first_name": "This field is required.",
        "last_name": "This field is required.",
        "password": "This field is required.",
    }


@pytest.mark.parametrize(
    ("field", "value", "expected_error"),
    [
        ("email", "not-an-email", "Must be a valid email address."),
        ("email", f"{'a' * 244}@example.com", "Must be at most 255 characters."),
        ("password", "short", "Must be at least 12 characters."),
        ("password", "é" * 37, "Must be no more than 72 UTF-8 bytes."),
        ("business_name", " " * 3, "Must not be empty."),
        ("first_name", "x" * 101, "Must be at most 100 characters."),
        ("last_name", "x" * 101, "Must be at most 100 characters."),
        ("business_name", "x" * 151, "Must be at most 150 characters."),
    ],
)
def test_registration_rejects_invalid_fields(client, field, value, expected_error):
    response = client.post(
        "/api/v1/auth/register",
        json=registration_payload(**{field: value}),
    )

    assert response.status_code == 400
    assert response.get_json()["error"]["fields"][field] == expected_error
    assert db.session.scalar(select(Business.id)) is None
    assert db.session.scalar(select(User.id)) is None


def test_registration_rejects_password_that_is_not_valid_utf8(client):
    payload = registration_payload(password="\ud800" + "a" * 11)
    response = client.post(
        "/api/v1/auth/register",
        data=json.dumps(payload, ensure_ascii=True),
        content_type="application/json",
    )

    assert response.status_code == 400
    assert (
        response.get_json()["error"]["fields"]["password"]
        == "Must contain valid UTF-8 text."
    )


@pytest.mark.parametrize(
    "privileged_field", ["role", "business_id", "status", "email_verified"]
)
def test_registration_rejects_client_supplied_privileged_fields(
    client, privileged_field
):
    response = client.post(
        "/api/v1/auth/register",
        json=registration_payload(**{privileged_field: "admin"}),
    )

    assert response.status_code == 400
    assert response.get_json()["error"]["fields"]["request"] == (
        "Unexpected fields are not allowed."
    )
    assert db.session.scalar(select(Business.id)) is None
    assert db.session.scalar(select(User.id)) is None


def test_duplicate_business_name_gets_a_unique_slug(client):
    first = client.post(
        "/api/v1/auth/register",
        json=registration_payload(),
    )
    second = client.post(
        "/api/v1/auth/register",
        json=registration_payload(email="jane@example.com"),
    )

    assert first.status_code == 201
    assert second.status_code == 201
    first_business = db.session.get(Business, first.get_json()["business"]["id"])
    second_business = db.session.get(Business, second.get_json()["business"]["id"])
    assert first_business.slug == "example-store"
    assert second_business.slug == "example-store-2"
    assert first.get_json()["user"]["email"] != second.get_json()["user"]["email"]


def test_registration_rejects_email_used_by_another_business(client):
    first = client.post(
        "/api/v1/auth/register",
        json=registration_payload(),
    )
    second = client.post(
        "/api/v1/auth/register",
        json=registration_payload(
            business_name="Another Store",
        ),
    )

    assert first.status_code == 201
    assert second.status_code == 409
    assert second.get_json()["error"]["code"] == "registration_conflict"
    assert "sql" not in second.get_json()["error"]["message"].lower()
    assert len(db.session.scalars(select(Business.id)).all()) == 1
    assert len(db.session.scalars(select(User.id)).all()) == 1


def test_registration_retries_slug_after_a_concurrent_unique_conflict(
    client, monkeypatch
):
    db.session.add(Business(name="Existing Store", slug="example-store"))
    db.session.commit()
    candidate_slugs = iter(("example-store", "example-store-2"))
    monkeypatch.setattr(
        business_registration,
        "_next_available_slug",
        lambda base: next(candidate_slugs),
    )

    response = client.post(
        "/api/v1/auth/register",
        json=registration_payload(),
    )

    assert response.status_code == 201
    business = db.session.get(Business, response.get_json()["business"]["id"])
    assert business.slug == "example-store-2"


def test_registration_rolls_back_business_when_user_creation_fails(app, monkeypatch):
    monkeypatch.setattr(
        business_registration,
        "User",
        Mock(side_effect=RuntimeError("simulated user creation failure")),
    )
    registration = {
        "business_name": "Rollback Store",
        "first_name": "Rae",
        "last_name": "Tester",
        "email": "rae@example.com",
        "password": "A-Strong-Password-123",
    }

    with (
        app.app_context(),
        pytest.raises(RuntimeError, match="simulated user creation failure"),
    ):
        register_business_owner(**registration)

    with app.app_context():
        assert db.session.scalar(select(Business.id)) is None
        assert db.session.scalar(select(User.id)) is None
