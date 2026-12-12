import uuid
from datetime import time
from decimal import Decimal

import pytest
from flask_jwt_extended import create_access_token
from sqlalchemy import event, select
from sqlalchemy.exc import SQLAlchemyError

from app import create_app
from app.api.schemas.common import RequestValidationError
from app.core.models import (
    Business,
    BusinessCapability,
    BusinessHours,
    BusinessLocation,
    Product,
    Service,
    User,
)
from app.core.services.business_management import (
    BusinessCapabilityUnavailable,
    require_enabled_capability,
    update_business_capabilities,
    update_business_profile,
    update_business_settings,
)
from app.core.services.business_locations import (
    create_location_for_context,
    update_location_for_context,
)
from app.core.services.tenant_queries import BusinessContext
from app.extensions import db


class BusinessManagementTestConfig:
    APP_ENV = "testing"
    TESTING = True
    SECRET_KEY = "business-management-test-secret"
    JWT_SECRET_KEY = "business-management-test-jwt-secret"
    JWT_ACCESS_TOKEN_EXPIRES = 900
    REDIS_URL = None
    RATELIMIT_STORAGE_URI = "memory://"
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    CORS_ORIGINS = ("https://frontend.example.test",)


TABLES = (
    Business.__table__,
    User.__table__,
    BusinessCapability.__table__,
    BusinessLocation.__table__,
    BusinessHours.__table__,
    Product.__table__,
    Service.__table__,
)


class FakeRedis:
    def exists(self, _key):
        return 0


@pytest.fixture
def app():
    app = create_app(BusinessManagementTestConfig)
    app.extensions["vendora_jwt_redis"] = FakeRedis()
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


def _create_user(business, email, role, *, status="active"):
    return User(
        business=business,
        first_name=role.title(),
        last_name="User",
        email=email,
        password_hash="test-hash",
        role=role,
        status=status,
    )


def _create_business(name, slug):
    business = Business(name=name, slug=slug)
    business.capabilities.extend(
        [
            BusinessCapability(capability_key="products", state="pending"),
            BusinessCapability(capability_key="services", state="pending"),
        ]
    )
    return business


def _token(user):
    return create_access_token(
        identity=user.id,
        additional_claims={
            "sid": str(uuid.uuid4()),
            "token_version": user.token_version,
            "business_id": "untrusted-business",
            "role": "owner",
        },
    )


def _headers(user):
    return {"Authorization": f"Bearer {_token(user)}"}


def _weekly_hours():
    return [
        {
            "day_of_week": 0,
            "is_closed": False,
            "intervals": [
                {"opens": "09:00", "closes": "12:00"},
                {"opens": "13:00", "closes": "17:00"},
            ],
        },
        *[
            {
                "day_of_week": day,
                "is_closed": True,
                "intervals": [],
            }
            for day in range(1, 7)
        ],
    ]


@pytest.mark.parametrize(
    ("target", "values"),
    [
        ("business", {"status": "inactive"}),
        ("business", {"business_id": "other"}),
        ("business", {"name": ""}),
        ("location", {"business_id": "other"}),
        ("location", {"version": 100}),
        ("location", {"is_default": "yes"}),
        ("location", {"timezone": "not/a-timezone"}),
    ],
)
def test_service_updates_reject_privileged_and_invalid_fields(app, target, values):
    business = _create_business("Direct service", "direct-service")
    owner = _create_user(business, "direct@example.test", "owner")
    location = BusinessLocation(
        business=business, slug="main", name="Main", timezone="UTC"
    )
    db.session.add_all([owner, location])
    db.session.commit()
    context = BusinessContext(user_id=owner.id, business_id=business.id, role="owner")
    with pytest.raises(RequestValidationError):
        if target == "business":
            update_business_profile(context, values)
        else:
            update_location_for_context(
                context, location.id, values, expected_version=location.version
            )
    assert business.status == "active"
    assert location.business_id == business.id
    assert location.version == 1


@pytest.mark.parametrize(
    "values",
    [
        {"slug": "main", "name": "", "timezone": "UTC"},
        {"slug": "main", "name": "Main", "timezone": "not/a-timezone"},
        {"slug": "main", "name": "Main", "version": 100},
        {"slug": "main", "name": "Main", "status": "inactive"},
        {"slug": "main", "name": "Main", "id": "caller-selected"},
    ],
)
def test_location_create_service_rejects_invalid_or_privileged_fields(app, values):
    business = _create_business("Create service", "create-service")
    owner = _create_user(business, "create-service@example.test", "owner")
    db.session.add(owner)
    db.session.commit()
    context = BusinessContext(user_id=owner.id, business_id=business.id, role="owner")

    with pytest.raises(RequestValidationError):
        create_location_for_context(context, **values)
    assert (
        db.session.scalars(
            select(BusinessLocation).where(BusinessLocation.business_id == business.id)
        ).all()
        == []
    )


@pytest.mark.parametrize(
    "values",
    [
        None,
        {},
        {"products": "enabled"},
        {"products": "pending", "services": "disabled"},
        {
            "products": "enabled",
            "services": "disabled",
            "capabilities_configured_at": "2026-01-01",
        },
    ],
)
def test_capability_service_rejects_incomplete_or_privileged_values(app, values):
    business = _create_business("Service capabilities", "service-capabilities")
    owner = _create_user(business, "service-capabilities@example.test", "owner")
    db.session.add(owner)
    db.session.commit()
    context = BusinessContext(user_id=owner.id, business_id=business.id, role="owner")

    with pytest.raises(RequestValidationError):
        update_business_capabilities(context, values)

    assert business.capabilities_configured_at is None
    assert {row.capability_key: row.state for row in business.capabilities} == {
        "products": "pending",
        "services": "pending",
    }


def test_capability_service_preserves_initial_configuration_time(app):
    business = _create_business("Direct capabilities", "direct-capabilities")
    owner = _create_user(business, "direct-capabilities@example.test", "owner")
    db.session.add(owner)
    db.session.commit()
    context = BusinessContext(user_id=owner.id, business_id=business.id, role="owner")

    update_business_capabilities(
        context, {"products": "enabled", "services": "disabled"}
    )
    db.session.commit()
    db.session.refresh(business)
    first_configured_at = business.capabilities_configured_at
    assert first_configured_at is not None
    update_business_capabilities(
        context, {"products": "disabled", "services": "enabled"}
    )
    assert business.capabilities_configured_at == first_configured_at
    assert {row.capability_key: row.state for row in business.capabilities} == {
        "products": "disabled",
        "services": "enabled",
    }


@pytest.mark.parametrize(
    "values",
    [
        None,
        {},
        {"currency": "ZZZ"},
        {"timezone": "Not/A_Timezone"},
        {"business_hours": []},
        {"business_hours": _weekly_hours()[:-1]},
        {"business_id": "other"},
        {"currency": "USD", "status": "inactive"},
        {
            "business_hours": [
                {
                    "day_of_week": 0,
                    "is_closed": False,
                    "intervals": [{"opens": "09:00:60", "closes": "17:00"}],
                },
                *_weekly_hours()[1:],
            ]
        },
        {
            "business_hours": [
                {
                    "day_of_week": 0,
                    "is_closed": False,
                    "intervals": [
                        {"opens": "09:00", "closes": "12:00"},
                        {"opens": "11:00", "closes": "13:00"},
                    ],
                },
                *_weekly_hours()[1:],
            ]
        },
    ],
)
def test_settings_service_rejects_invalid_values_without_mutation(app, values):
    business = _create_business("Service settings", "service-settings")
    owner = _create_user(business, "service-settings@example.test", "owner")
    db.session.add(owner)
    db.session.commit()
    context = BusinessContext(user_id=owner.id, business_id=business.id, role="owner")

    with pytest.raises(RequestValidationError):
        update_business_settings(context, values)

    assert business.currency == "CAD"
    assert business.timezone == "UTC"
    assert not business.business_hours


def test_location_etag_is_exposed_only_to_allowed_origins(client):
    business = _create_business("CORS", "cors")
    owner = _create_user(business, "cors@example.test", "owner")
    location = BusinessLocation(
        business=business, slug="main", name="Main", timezone="UTC"
    )
    db.session.add_all([owner, location])
    db.session.commit()
    path = f"/api/v1/business/locations/{location.id}"
    allowed = client.get(
        path, headers={**_headers(owner), "Origin": "https://frontend.example.test"}
    )
    assert allowed.status_code == 200
    assert allowed.headers["ETag"]
    assert "ETag" in allowed.headers["Access-Control-Expose-Headers"]
    assert allowed.headers["Access-Control-Allow-Credentials"] == "true"
    denied = client.get(
        path, headers={**_headers(owner), "Origin": "https://other.example.test"}
    )
    assert "Access-Control-Allow-Origin" not in denied.headers
    preflight_headers = {
        "Origin": "https://frontend.example.test",
        "Access-Control-Request-Method": "PATCH",
        "Access-Control-Request-Headers": "authorization, content-type, if-match",
    }
    preflight = client.options(path, headers=preflight_headers)
    assert preflight.status_code == 200
    assert (
        preflight.headers["Access-Control-Allow-Origin"] == preflight_headers["Origin"]
    )
    assert preflight.headers["Access-Control-Allow-Credentials"] == "true"
    assert "PATCH" in preflight.headers["Access-Control-Allow-Methods"]
    allowed_headers = preflight.headers["Access-Control-Allow-Headers"].lower()
    assert all(
        header in allowed_headers
        for header in ("authorization", "content-type", "if-match")
    )
    denied_preflight = client.options(
        path, headers={**preflight_headers, "Origin": "https://other.example.test"}
    )
    assert "Access-Control-Allow-Origin" not in denied_preflight.headers


def test_existing_business_hours_preserve_seconds(client):
    business = _create_business("Legacy hours", "legacy-hours")
    owner = _create_user(business, "hours@example.test", "owner")
    db.session.add_all(
        [
            owner,
            BusinessHours(
                business=business,
                day_of_week=0,
                is_closed=False,
                opening_time=time(9, 0, 12),
                closing_time=time(17, 0, 0, 123456),
            ),
            *[
                BusinessHours(business=business, day_of_week=day, is_closed=True)
                for day in range(1, 7)
            ],
        ]
    )
    db.session.commit()
    response = client.get("/api/v1/business/settings", headers=_headers(owner))
    assert response.status_code == 200
    assert response.json["settings"]["business_hours"]["days"][0]["intervals"] == [
        {"opens": "09:00:12", "closes": "17:00:00.123456"}
    ]
    days = response.json["settings"]["business_hours"]["days"]
    updated = client.patch(
        "/api/v1/business/settings",
        headers=_headers(owner),
        json={"business_hours": days},
    )
    assert updated.status_code == 200
    assert updated.json["settings"]["business_hours"]["days"] == days
    persisted = db.session.scalar(
        select(BusinessHours).where(
            BusinessHours.business_id == business.id, BusinessHours.day_of_week == 0
        )
    )
    assert persisted.opening_time == time(9, 0, 12)
    assert persisted.closing_time == time(17, 0, 0, 123456)


def test_conflicting_legacy_hours_are_visible_and_preserved(client):
    business = _create_business("Conflicting hours", "conflicting-hours")
    owner = _create_user(business, "conflicting-hours@example.test", "owner")
    db.session.add_all(
        [
            owner,
            BusinessHours(business=business, day_of_week=0, is_closed=True),
            BusinessHours(
                business=business,
                day_of_week=0,
                is_closed=False,
                opening_time=time(9, 0, 0),
                closing_time=time(17, 0, 0),
            ),
            *[
                BusinessHours(business=business, day_of_week=day, is_closed=True)
                for day in range(1, 7)
            ],
        ]
    )
    db.session.commit()
    response = client.get("/api/v1/business/settings", headers=_headers(owner))
    days = response.json["settings"]["business_hours"]["days"]
    assert days[0] == {
        "day_of_week": 0,
        "is_closed": True,
        "intervals": [{"opens": "09:00", "closes": "17:00"}],
    }
    unchanged = client.patch(
        "/api/v1/business/settings", headers=_headers(owner), json={"timezone": "UTC"}
    )
    assert unchanged.status_code == 200
    assert unchanged.json["settings"]["business_hours"]["days"] == days
    rejected = client.patch(
        "/api/v1/business/settings",
        headers=_headers(owner),
        json={"business_hours": days},
    )
    assert rejected.status_code == 400
    assert (
        len(
            db.session.scalars(
                select(BusinessHours).where(
                    BusinessHours.business_id == business.id,
                    BusinessHours.day_of_week == 0,
                )
            ).all()
        )
        == 2
    )


def test_business_profile_permissions_validation_and_tenant_context(client):
    business_a = _create_business("Business A", "business-a")
    business_b = _create_business("Business B", "business-b")
    owner_a = _create_user(business_a, "owner-a@example.test", "owner")
    admin_a = _create_user(business_a, "admin-a@example.test", "admin")
    staff_a = _create_user(business_a, "staff-a@example.test", "staff")
    owner_b = _create_user(business_b, "owner-b@example.test", "owner")
    db.session.add_all([owner_a, admin_a, staff_a, owner_b])
    db.session.commit()

    assert client.get("/api/v1/business", headers=_headers(owner_a)).status_code == 200
    assert client.get("/api/v1/business", headers=_headers(admin_a)).status_code == 200
    assert client.get("/api/v1/business", headers=_headers(staff_a)).status_code == 403
    assert (
        client.patch(
            "/api/v1/business",
            headers=_headers(admin_a),
            json={"name": "Admin edit"},
        ).status_code
        == 403
    )

    updated = client.patch(
        "/api/v1/business",
        headers=_headers(owner_a),
        json={
            "name": "Updated Business",
            "description": "A verified profile update.",
            "mailing_country_code": "ca",
        },
    )
    assert updated.status_code == 200
    assert updated.get_json()["business"]["name"] == "Updated Business"
    assert updated.get_json()["business"]["mailing_country_code"] == "CA"

    invalid_requests = (
        {"email": "not-an-email"},
        {"business_id": business_b.id},
        {"updated_by_user_id": owner_b.id},
        {"status": "inactive"},
        {"name": ""},
    )
    for payload in invalid_requests:
        response = client.patch(
            "/api/v1/business",
            headers=_headers(owner_a),
            json=payload,
        )
        assert response.status_code == 400
        assert response.get_json()["error"]["code"] == "validation_error"

    db.session.expire_all()
    assert db.session.get(Business, business_b.id).name == "Business B"


def test_capability_configuration_permissions_timestamps_and_guard(client):
    business = _create_business("Capabilities", "capabilities")
    owner = _create_user(business, "cap-owner@example.test", "owner")
    admin = _create_user(business, "cap-admin@example.test", "admin")
    staff = _create_user(business, "cap-staff@example.test", "staff")
    product = Product(
        business=business,
        name="Existing product",
        slug="existing-product",
        price=Decimal("10.00"),
        currency="CAD",
    )
    service = Service(
        business=business,
        name="Existing service",
        slug="existing-service",
        duration_minutes=30,
        price=Decimal("20.00"),
        currency="CAD",
    )
    db.session.add_all([owner, admin, staff, product, service])
    db.session.flush()
    product_id = product.id
    service_id = service.id
    db.session.commit()

    initial = client.get(
        "/api/v1/business/capabilities",
        headers=_headers(admin),
    )
    assert initial.status_code == 200
    assert {
        key: value["state"] for key, value in initial.get_json()["capabilities"].items()
    } == {"products": "pending", "services": "pending"}
    assert (
        client.get(
            "/api/v1/business/capabilities",
            headers=_headers(staff),
        ).status_code
        == 403
    )
    assert (
        client.put(
            "/api/v1/business/capabilities",
            headers=_headers(admin),
            json={"products": "enabled", "services": "enabled"},
        ).status_code
        == 403
    )

    configured = client.put(
        "/api/v1/business/capabilities",
        headers=_headers(owner),
        json={"products": "enabled", "services": "disabled"},
    )
    assert configured.status_code == 200
    configured_at = configured.get_json()["capabilities_configured_at"]
    assert configured_at
    assert configured.get_json()["capabilities"]["products"]["state"] == "enabled"
    assert configured.get_json()["capabilities"]["services"]["state"] == "disabled"

    invalid = client.put(
        "/api/v1/business/capabilities",
        headers=_headers(owner),
        json={"products": "pending", "services": "disabled"},
    )
    assert invalid.status_code == 400
    assert (
        client.put(
            "/api/v1/business/capabilities",
            headers=_headers(owner),
            json={
                "products": "enabled",
                "services": "enabled",
                "updated_by_user_id": staff.id,
            },
        ).status_code
        == 400
    )

    for product_state, service_state in (
        ("disabled", "enabled"),
        ("enabled", "enabled"),
    ):
        combination = client.put(
            "/api/v1/business/capabilities",
            headers=_headers(owner),
            json={
                "products": product_state,
                "services": service_state,
            },
        )
        assert combination.status_code == 200
        assert (
            combination.get_json()["capabilities"]["products"]["state"] == product_state
        )
        assert (
            combination.get_json()["capabilities"]["services"]["state"] == service_state
        )
        assert combination.get_json()["capabilities_configured_at"] == configured_at

    second_update = client.put(
        "/api/v1/business/capabilities",
        headers=_headers(owner),
        json={"products": "disabled", "services": "disabled"},
    )
    assert second_update.status_code == 200
    assert second_update.get_json()["capabilities_configured_at"] == configured_at
    assert (
        db.session.scalar(select(Product.id).where(Product.business_id == business.id))
        == product_id
    )
    assert (
        db.session.scalar(select(Service.id).where(Service.business_id == business.id))
        == service_id
    )

    context = BusinessContext(
        user_id=owner.id,
        business_id=business.id,
        role="owner",
    )
    with pytest.raises(BusinessCapabilityUnavailable) as disabled:
        require_enabled_capability(context, "products")
    assert disabled.value.state == "disabled"

    product = db.session.scalar(
        select(BusinessCapability).where(
            BusinessCapability.business_id == business.id,
            BusinessCapability.capability_key == "products",
        )
    )
    product.state = "enabled"
    db.session.flush()
    require_enabled_capability(context, "products")

    product.state = "pending"
    db.session.flush()
    with pytest.raises(BusinessCapabilityUnavailable) as pending:
        require_enabled_capability(context, "products")
    assert pending.value.state == "pending"


def test_location_crud_permissions_etags_defaults_and_tenant_isolation(client):
    business_a = _create_business("Locations A", "locations-a")
    business_b = _create_business("Locations B", "locations-b")
    owner_a = _create_user(business_a, "locations-owner-a@example.test", "owner")
    admin_a = _create_user(business_a, "locations-admin-a@example.test", "admin")
    staff_a = _create_user(business_a, "locations-staff-a@example.test", "staff")
    owner_b = _create_user(business_b, "locations-owner-b@example.test", "owner")
    foreign_location = BusinessLocation(
        business=business_b,
        slug="foreign",
        name="Foreign",
        timezone="UTC",
    )
    db.session.add_all([owner_a, admin_a, staff_a, owner_b, foreign_location])
    db.session.commit()

    created = client.post(
        "/api/v1/business/locations",
        headers=_headers(admin_a),
        json={
            "slug": "Main Office",
            "name": "Main Office",
            "timezone": "America/Toronto",
            "country_code": "ca",
        },
    )
    assert created.status_code == 201
    first = created.get_json()["location"]
    first_id = first["id"]
    assert first["slug"] == "main-office"
    assert first["is_default"] is True
    assert created.headers["ETag"] == '"location-v1"'

    listed = client.get(
        "/api/v1/business/locations",
        headers=_headers(owner_a),
    )
    assert listed.status_code == 200
    assert len(listed.get_json()["locations"]) == 1
    fetched = client.get(
        f"/api/v1/business/locations/{first_id}",
        headers=_headers(admin_a),
    )
    assert fetched.status_code == 200
    assert fetched.headers["ETag"] == '"location-v1"'

    missing_etag = client.patch(
        f"/api/v1/business/locations/{first_id}",
        headers=_headers(owner_a),
        json={"name": "Renamed"},
    )
    assert missing_etag.status_code == 428

    stale_etag = client.patch(
        f"/api/v1/business/locations/{first_id}",
        headers={**_headers(owner_a), "If-Match": '"location-v99"'},
        json={"name": "Renamed"},
    )
    assert stale_etag.status_code == 412

    updated = client.patch(
        f"/api/v1/business/locations/{first_id}",
        headers={**_headers(owner_a), "If-Match": created.headers["ETag"]},
        json={"name": "Renamed"},
    )
    assert updated.status_code == 200
    assert updated.headers["ETag"] == '"location-v2"'
    assert updated.get_json()["location"]["name"] == "Renamed"

    second = client.post(
        "/api/v1/business/locations",
        headers=_headers(owner_a),
        json={"slug": "second", "name": "Second"},
    )
    assert second.status_code == 201
    second_location = second.get_json()["location"]
    select_default = client.patch(
        f"/api/v1/business/locations/{second_location['id']}",
        headers={**_headers(owner_a), "If-Match": second.headers["ETag"]},
        json={"is_default": True},
    )
    assert select_default.status_code == 200
    assert select_default.get_json()["location"]["is_default"] is True
    db.session.expire_all()
    assert db.session.get(BusinessLocation, first_id).is_default is False

    assert (
        client.get(
            f"/api/v1/business/locations/{foreign_location.id}",
            headers=_headers(owner_a),
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/v1/business/locations/{foreign_location.id}",
            headers={**_headers(owner_a), "If-Match": '"location-v1"'},
            json={"name": "Cross-tenant edit"},
        ).status_code
        == 404
    )
    assert (
        client.get(
            "/api/v1/business/locations/invalid-id",
            headers=_headers(owner_a),
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/v1/business/locations/{first_id}",
            headers={**_headers(staff_a), "If-Match": '"location-v2"'},
            json={"name": "Staff edit"},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/v1/business/locations/{first_id}",
            headers={**_headers(owner_a), "If-Match": '"location-v2"'},
            json={"business_id": business_b.id},
        ).status_code
        == 400
    )

    deactivated = client.delete(
        f"/api/v1/business/locations/{second_location['id']}",
        headers=_headers(admin_a),
    )
    assert deactivated.status_code == 200
    assert deactivated.get_json()["location"]["status"] == "inactive"
    assert deactivated.get_json()["location"]["is_default"] is False
    assert (
        client.get(
            f"/api/v1/business/locations/{second_location['id']}",
            headers=_headers(owner_a),
        ).status_code
        == 404
    )


def test_settings_timezone_currency_and_complete_weekly_hours(client):
    business = _create_business("Settings", "settings")
    owner = _create_user(business, "settings-owner@example.test", "owner")
    admin = _create_user(business, "settings-admin@example.test", "admin")
    db.session.add_all([owner, admin])
    db.session.commit()

    response = client.patch(
        "/api/v1/business/settings",
        headers=_headers(owner),
        json={
            "timezone": "America/Toronto",
            "currency": "usd",
            "business_hours": _weekly_hours(),
        },
    )
    assert response.status_code == 200
    settings = response.get_json()["settings"]
    assert settings["timezone"] == "America/Toronto"
    assert settings["currency"] == "USD"
    assert settings["business_hours"]["complete"] is True
    assert len(settings["business_hours"]["days"]) == 7
    assert settings["business_hours"]["days"][0]["intervals"] == [
        {"opens": "09:00", "closes": "12:00"},
        {"opens": "13:00", "closes": "17:00"},
    ]

    fetched = client.get(
        "/api/v1/business/settings",
        headers=_headers(admin),
    )
    assert fetched.status_code == 200
    assert fetched.get_json()["settings"] == settings
    assert (
        client.patch(
            "/api/v1/business/settings",
            headers=_headers(admin),
            json={"currency": "CAD"},
        ).status_code
        == 403
    )

    invalid_payloads = (
        {"currency": "ZZZ"},
        {"timezone": "Not/A_Timezone"},
        {"business_hours": _weekly_hours()[:-1]},
        {
            "business_hours": [
                {
                    "day_of_week": 0,
                    "is_closed": False,
                    "intervals": [
                        {"opens": "09:00", "closes": "12:00"},
                        {"opens": "11:00", "closes": "13:00"},
                    ],
                },
                *_weekly_hours()[1:],
            ]
        },
        {
            "business_hours": [
                {
                    "day_of_week": 0,
                    "is_closed": False,
                    "intervals": [{"opens": "22:00", "closes": "02:00"}],
                },
                *_weekly_hours()[1:],
            ]
        },
    )
    for payload in invalid_payloads:
        invalid = client.patch(
            "/api/v1/business/settings",
            headers=_headers(owner),
            json=payload,
        )
        assert invalid.status_code == 400

    replacement = _weekly_hours()
    replacement[0] = {
        "day_of_week": 0,
        "is_closed": True,
        "intervals": [],
    }
    replaced = client.patch(
        "/api/v1/business/settings",
        headers=_headers(owner),
        json={"business_hours": replacement},
    )
    assert replaced.status_code == 200
    assert replaced.get_json()["settings"]["business_hours"]["days"][0] == {
        "day_of_week": 0,
        "is_closed": True,
        "intervals": [],
    }
    assert db.session.scalar(
        select(BusinessHours.id).where(
            BusinessHours.business_id == business.id,
            BusinessHours.day_of_week == 0,
            BusinessHours.is_closed.is_(True),
        )
    )


def test_inactive_membership_is_concealed(client):
    business = _create_business("Inactive Membership", "inactive-membership")
    inactive_user = _create_user(
        business,
        "inactive-member@example.test",
        "owner",
        status="inactive",
    )
    db.session.add(inactive_user)
    db.session.commit()

    response = client.get(
        "/api/v1/business",
        headers=_headers(inactive_user),
    )
    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "invalid_token"


@pytest.mark.usefixtures("app")
def test_business_settings_service_rollback_preserves_database_state():
    business = _create_business("Rollback", "rollback")
    owner = _create_user(business, "rollback-owner@example.test", "owner")
    db.session.add(owner)
    db.session.commit()

    context = BusinessContext(
        user_id=owner.id,
        business_id=business.id,
        role="owner",
    )
    update_business_settings(context, {"currency": "USD"})
    db.session.rollback()
    db.session.expire_all()
    persisted = db.session.get(Business, business.id)
    assert persisted.currency == "CAD"
    assert (
        db.session.scalars(
            select(BusinessHours).where(BusinessHours.business_id == business.id)
        ).all()
        == []
    )


def test_failed_commit_returns_error_and_rolls_back(client):
    business = _create_business("Commit Failure", "commit-failure")
    owner = _create_user(business, "commit-owner@example.test", "owner")
    db.session.add(owner)
    db.session.commit()

    session = db.session()

    def fail_before_commit(_session):
        raise SQLAlchemyError("simulated commit failure")

    event.listen(session, "before_commit", fail_before_commit, once=True)
    response = client.patch(
        "/api/v1/business",
        headers=_headers(owner),
        json={"name": "Must Not Persist"},
    )
    assert response.status_code == 503
    db.session.expire_all()
    assert db.session.get(Business, business.id).name == "Commit Failure"
