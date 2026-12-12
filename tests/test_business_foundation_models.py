import pytest
from sqlalchemy import delete, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app import create_app
from app.core.models import (
    Business,
    BusinessCapability,
    BusinessLocation,
    LocationAccessEvent,
    Product,
    Service,
    Staff,
    StaffLocation,
    User,
    UserLocationAccess,
    staff_services,
)
from app.core.services.business_locations import (
    BusinessLocationConflictError,
    BusinessLocationInactiveError,
    create_business_location,
    deactivate_business_location,
    set_default_business_location,
)
from app.extensions import db


class TestConfig:
    TESTING = True
    SECRET_KEY = "business-foundation-test-secret"
    JWT_SECRET_KEY = "business-foundation-test-jwt-secret"
    RATELIMIT_STORAGE_URI = "memory://"
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    CORS_ORIGINS = ()


TABLES = (
    Business.__table__,
    User.__table__,
    Staff.__table__,
    Product.__table__,
    Service.__table__,
    staff_services,
    BusinessCapability.__table__,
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


def create_user(business, email, role="staff"):
    return User(
        business=business,
        first_name="Test",
        last_name="User",
        email=email,
        password_hash="test-hash",
        role=role,
    )


def test_capability_key_is_composite_and_disabling_preserves_catalog(app):
    business = Business(name="Business", slug="business")
    user = create_user(business, "owner@example.test", role="owner")
    product = Product(
        business=business,
        name="Product",
        slug="product",
        price=10,
    )
    db.session.add_all([user, product])
    db.session.flush()
    capability = BusinessCapability(
        business_id=business.id,
        capability_key="products",
        state="enabled",
        updated_by_user_id=user.id,
    )
    db.session.add(capability)
    db.session.commit()
    assert capability.updated_by_user.id == user.id

    capability.state = "disabled"
    db.session.commit()
    assert db.session.get(Product, product.id) is not None
    assert (
        db.session.get(
            BusinessCapability,
            (business.id, "products"),
        ).state
        == "disabled"
    )

    with pytest.raises(IntegrityError):
        db.session.execute(
            insert(BusinessCapability).values(
                business_id=business.id,
                capability_key="products",
                state="pending",
            )
        )
    db.session.rollback()


def test_capability_updater_must_belong_to_the_same_business(app):
    business_a = Business(name="Business A", slug="business-a")
    business_b = Business(name="Business B", slug="business-b")
    user_b = create_user(business_b, "user-b@example.test")
    db.session.add_all([business_a, user_b])
    db.session.flush()

    db.session.add(
        BusinessCapability(
            business_id=business_a.id,
            capability_key="services",
            state="enabled",
            updated_by_user_id=user_b.id,
        )
    )
    with pytest.raises(IntegrityError):
        db.session.flush()
    db.session.rollback()


def test_location_and_assignment_relationships_are_tenant_scoped(app):
    business_a = Business(name="Business A", slug="business-a")
    business_b = Business(name="Business B", slug="business-b")
    user_a = create_user(business_a, "user-a@example.test")
    staff_a = Staff(
        business=business_a,
        user=user_a,
        first_name="Staff",
        last_name="Member",
    )
    location_a = BusinessLocation(
        business=business_a,
        slug="main",
        name="Main",
        timezone="UTC",
    )
    location_b = BusinessLocation(
        business=business_b,
        slug="main",
        name="Main",
        timezone="UTC",
    )
    db.session.add_all([business_a, business_b, user_a, staff_a])
    db.session.flush()
    assert user_a.location_accesses == []
    assert staff_a.location_assignments == []

    access = UserLocationAccess(
        business_id=business_a.id,
        user_id=user_a.id,
        location_id=location_a.id,
    )
    assignment = StaffLocation(
        business_id=business_a.id,
        staff_id=staff_a.id,
        location_id=location_a.id,
    )
    db.session.add_all([access, assignment])
    db.session.commit()

    assert user_a.location_accesses == [access]
    assert staff_a.location_assignments == [assignment]
    assert location_a.user_accesses == [access]
    assert location_a.staff_assignments == [assignment]

    deactivate_business_location(
        business_id=business_a.id,
        location_id=location_a.id,
    )
    db.session.commit()
    assert (
        db.session.get(
            UserLocationAccess,
            (business_a.id, user_a.id, location_a.id),
        ).is_active
        is True
    )
    assert (
        db.session.get(
            StaffLocation,
            (business_a.id, staff_a.id, location_a.id),
        ).is_active
        is True
    )

    with pytest.raises(IntegrityError):
        db.session.add(
            UserLocationAccess(
                business_id=business_a.id,
                user_id=user_a.id,
                location_id=location_b.id,
            )
        )
        db.session.flush()
    db.session.rollback()

    with pytest.raises(IntegrityError):
        db.session.add(
            StaffLocation(
                business_id=business_a.id,
                staff_id=staff_a.id,
                location_id=location_b.id,
            )
        )
        db.session.flush()
    db.session.rollback()

    assert (
        db.session.scalar(
            select(UserLocationAccess).where(
                UserLocationAccess.user_id == user_a.id,
                UserLocationAccess.location_id == location_a.id,
            )
        )
        is not None
    )
    assert (
        db.session.scalar(
            select(StaffLocation).where(StaffLocation.staff_id == staff_a.id)
        )
        is not None
    )

    with pytest.raises(IntegrityError):
        db.session.execute(
            delete(BusinessLocation.__table__).where(
                BusinessLocation.id == location_a.id
            )
        )
    db.session.rollback()
    assert (
        db.session.get(
            UserLocationAccess,
            (business_a.id, user_a.id, location_a.id),
        )
        is not None
    )
    assert (
        db.session.get(
            StaffLocation,
            (business_a.id, staff_a.id, location_a.id),
        )
        is not None
    )


def test_location_access_audit_requires_same_business_actor_and_subject(app):
    business_a = Business(name="Business A", slug="business-a")
    business_b = Business(name="Business B", slug="business-b")
    subject = create_user(business_a, "subject@example.test")
    actor = create_user(business_b, "actor@example.test", role="owner")
    location = BusinessLocation(
        business=business_a,
        slug="main",
        name="Main",
        timezone="UTC",
    )
    db.session.add_all([business_a, business_b, subject, actor, location])
    db.session.flush()

    db.session.add(
        LocationAccessEvent(
            business_id=business_a.id,
            location_id=location.id,
            subject_user_id=subject.id,
            actor_user_id=actor.id,
            action="granted",
        )
    )
    with pytest.raises(IntegrityError):
        db.session.flush()
    db.session.rollback()


def test_location_default_lifecycle_and_inactive_guard(app):
    business = Business(
        name="Business",
        slug="business",
        timezone="America/Toronto",
    )
    db.session.add(business)
    db.session.commit()

    first = create_business_location(
        business_id=business.id,
        slug="first",
        name="First",
    )
    second = create_business_location(
        business_id=business.id,
        slug="second",
        name="Second",
    )
    db.session.commit()

    assert first.is_default is True
    assert first.timezone == business.timezone
    assert second.is_default is False

    second.is_default = True
    with pytest.raises(IntegrityError):
        db.session.flush()
    db.session.rollback()

    first = db.session.get(BusinessLocation, first.id)
    second = db.session.get(BusinessLocation, second.id)
    set_default_business_location(
        business_id=business.id,
        location_id=second.id,
    )
    db.session.commit()
    db.session.refresh(first)
    db.session.refresh(second)
    assert first.is_default is False
    assert second.is_default is True

    deactivate_business_location(
        business_id=business.id,
        location_id=second.id,
    )
    db.session.commit()
    assert second.status == "inactive"
    assert second.is_default is False
    with pytest.raises(BusinessLocationInactiveError):
        set_default_business_location(
            business_id=business.id,
            location_id=second.id,
        )


def test_location_creation_normalizes_and_uniquely_constrains_slugs(app):
    business = Business(name="Business", slug="business")
    db.session.add(business)
    db.session.commit()

    location = create_business_location(
        business_id=business.id,
        slug="  North---Wing  ",
        name="North Wing",
    )
    db.session.commit()
    assert location.slug == "north-wing"

    with pytest.raises(ValueError, match="at least one letter or number"):
        create_business_location(
            business_id=business.id,
            slug="---",
            name="Invalid",
        )

    with pytest.raises(BusinessLocationConflictError):
        create_business_location(
            business_id=business.id,
            slug="NORTH wing",
            name="Duplicate canonical slug",
        )


def test_location_uses_sqlalchemy_optimistic_versioning(app):
    business = Business(name="Business", slug="business")
    location = BusinessLocation(
        business=business,
        slug="main",
        name="Main",
        timezone="UTC",
    )
    db.session.add(location)
    db.session.commit()

    first_session = Session(db.engine)
    second_session = Session(db.engine)
    try:
        first_copy = first_session.get(BusinessLocation, location.id)
        second_copy = second_session.get(BusinessLocation, location.id)
        first_copy.name = "Updated by first session"
        first_session.commit()
        second_copy.name = "Stale update"
        with pytest.raises(StaleDataError):
            second_session.commit()
        second_session.rollback()
    finally:
        first_session.close()
        second_session.close()
