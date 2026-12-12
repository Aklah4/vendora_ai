import pytest
from sqlalchemy import select

from app import create_app
from app.core.models import (
    Business,
    BusinessLocation,
    LocationAccessEvent,
    Staff,
    StaffLocation,
    User,
    UserLocationAccess,
)
from app.core.services.authorization import (
    AuthorizationResourceNotFound,
    BUSINESS_MANAGE,
    CAPABILITIES_MANAGE,
    LOCATION_ACCESS_MANAGE,
    LOCATION_DATA_READ_ASSIGNED,
    LOCATIONS_MANAGE,
    PermissionDeniedError,
    authorize_business_permission,
)
from app.core.services.location_access import (
    grant_user_location_access,
    revoke_user_location_access,
)
from app.core.services.location_authorization import authorize_location
from app.core.services.tenant_queries import (
    BusinessContext,
    TenantAccessDenied,
    load_business_context,
    tenant_select,
)
from app.extensions import db


class TestConfig:
    TESTING = True
    SECRET_KEY = "location-auth-test-secret"
    JWT_SECRET_KEY = "location-auth-test-jwt-secret"
    RATELIMIT_STORAGE_URI = "memory://"
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    CORS_ORIGINS = ()


TABLES = (
    Business.__table__,
    User.__table__,
    Staff.__table__,
    BusinessLocation.__table__,
    UserLocationAccess.__table__,
    StaffLocation.__table__,
    LocationAccessEvent.__table__,
)


@pytest.fixture
def app():
    app = create_app(TestConfig)
    with app.app_context():
        with db.engine.connect() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        db.metadata.create_all(bind=db.engine, tables=TABLES)
        yield app
        db.session.remove()
        db.metadata.drop_all(bind=db.engine, tables=TABLES)


def create_user(business, email, role):
    return User(
        business=business,
        first_name="Test",
        last_name="User",
        email=email,
        password_hash="test-hash",
        role=role,
    )


def create_location(business, slug="main", status="active"):
    return BusinessLocation(
        business=business,
        slug=slug,
        name=slug.title(),
        timezone="UTC",
        status=status,
    )


def test_role_permissions_are_explicit_and_unknown_permissions_deny(app):
    business = Business(name="Business", slug="business")
    owner = create_user(business, "owner@example.test", "owner")
    admin = create_user(business, "admin@example.test", "admin")
    staff = create_user(business, "staff@example.test", "staff")
    db.session.add_all([owner, admin, staff])
    db.session.commit()

    authorize_business_permission(load_business_context(owner.id), BUSINESS_MANAGE)
    authorize_business_permission(
        load_business_context(admin.id),
        LOCATION_ACCESS_MANAGE,
    )
    with pytest.raises(PermissionDeniedError):
        authorize_business_permission(load_business_context(admin.id), BUSINESS_MANAGE)
    with pytest.raises(PermissionDeniedError):
        authorize_business_permission(
            load_business_context(admin.id),
            CAPABILITIES_MANAGE,
        )
    with pytest.raises(PermissionDeniedError):
        authorize_business_permission(load_business_context(staff.id), LOCATIONS_MANAGE)
    with pytest.raises(PermissionDeniedError):
        authorize_business_permission(load_business_context(owner.id), "unknown.action")
    with pytest.raises(PermissionDeniedError):
        authorize_business_permission(load_business_context(owner.id), [])
    with pytest.raises(PermissionDeniedError):
        authorize_business_permission(
            BusinessContext(user_id=owner.id, business_id=business.id, role="unknown"),
            BUSINESS_MANAGE,
        )


def test_location_access_is_separate_from_staff_scheduling_and_is_audited(app):
    business = Business(name="Business", slug="business")
    owner = create_user(business, "owner@example.test", "owner")
    staff_user = create_user(business, "staff@example.test", "staff")
    location = create_location(business)
    staff = Staff(
        business=business,
        user=staff_user,
        first_name="Staff",
        last_name="Member",
    )
    db.session.add_all([owner, staff_user, location, staff])
    db.session.flush()
    assignment = StaffLocation(
        business_id=business.id,
        staff_id=staff.id,
        location_id=location.id,
        is_active=True,
    )
    db.session.add(assignment)
    db.session.commit()

    owner_context = load_business_context(owner.id)
    staff_context = load_business_context(staff_user.id)
    with pytest.raises(AuthorizationResourceNotFound):
        authorize_location(
            staff_context,
            location.id,
            LOCATION_DATA_READ_ASSIGNED,
        )

    assert grant_user_location_access(owner_context, staff_user.id, location.id)
    db.session.commit()
    assert (
        authorize_location(
            staff_context,
            location.id,
            LOCATION_DATA_READ_ASSIGNED,
        ).id
        == location.id
    )
    assert not grant_user_location_access(owner_context, staff_user.id, location.id)
    events = db.session.scalars(
        select(LocationAccessEvent).order_by(LocationAccessEvent.created_at)
    ).all()
    assert [(event.action, event.actor_user_id) for event in events] == [
        ("granted", owner.id)
    ]

    assert revoke_user_location_access(owner_context, staff_user.id, location.id)
    db.session.commit()
    assert (
        db.session.get(
            UserLocationAccess,
            (business.id, staff_user.id, location.id),
        ).is_active
        is False
    )
    assert assignment.is_active is True
    with pytest.raises(AuthorizationResourceNotFound):
        authorize_location(
            staff_context,
            location.id,
            LOCATION_DATA_READ_ASSIGNED,
        )
    assert not revoke_user_location_access(owner_context, staff_user.id, location.id)
    events = db.session.scalars(
        select(LocationAccessEvent).order_by(LocationAccessEvent.created_at)
    ).all()
    assert [(event.action, event.actor_user_id) for event in events] == [
        ("granted", owner.id),
        ("revoked", owner.id),
    ]


def test_location_and_record_lookups_are_scoped_to_active_tenant(app):
    business_a = Business(name="Business A", slug="business-a")
    business_b = Business(name="Business B", slug="business-b")
    user_a = create_user(business_a, "user-a@example.test", "staff")
    own_location = create_location(business_a)
    other_location = create_location(business_b)
    inactive_location = create_location(business_a, "inactive", status="inactive")
    db.session.add_all(
        [
            business_a,
            business_b,
            user_a,
            own_location,
            other_location,
            inactive_location,
        ]
    )
    db.session.commit()
    context = load_business_context(user_a.id)

    with pytest.raises(TenantAccessDenied):
        tenant_select(
            BusinessLocation,
            context=context,
            business_id=business_b.id,
        )
    own_locations = db.session.scalars(
        tenant_select(BusinessLocation, context=context)
    ).all()
    assert {location.id for location in own_locations} == {
        own_location.id,
        inactive_location.id,
    }
    assert (
        db.session.scalar(
            tenant_select(BusinessLocation, context=context).where(
                BusinessLocation.id == other_location.id
            )
        )
        is None
    )

    for location_id in ("missing-location", other_location.id, inactive_location.id):
        with pytest.raises(AuthorizationResourceNotFound):
            authorize_location(context, location_id, LOCATION_DATA_READ_ASSIGNED)


def test_owner_and_admin_access_is_business_wide_for_active_locations(app):
    business = Business(name="Business", slug="business")
    owner = create_user(business, "owner@example.test", "owner")
    admin = create_user(business, "admin@example.test", "admin")
    active_location = create_location(business)
    inactive_location = create_location(business, "inactive", status="inactive")
    db.session.add_all([owner, admin, active_location, inactive_location])
    db.session.commit()

    assert (
        authorize_location(
            load_business_context(owner.id),
            active_location.id,
            LOCATIONS_MANAGE,
        ).id
        == active_location.id
    )
    assert (
        authorize_location(
            load_business_context(admin.id),
            active_location.id,
            LOCATIONS_MANAGE,
        ).id
        == active_location.id
    )
    with pytest.raises(PermissionDeniedError):
        authorize_location(
            load_business_context(admin.id),
            active_location.id,
            CAPABILITIES_MANAGE,
        )
    with pytest.raises(AuthorizationResourceNotFound):
        authorize_location(
            load_business_context(owner.id),
            inactive_location.id,
            LOCATIONS_MANAGE,
        )
