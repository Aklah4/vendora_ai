from datetime import date, datetime, time, timedelta, timezone, UTC
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import delete, insert
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.schema import CreateTable

from app import create_app
from app.core.models import (
    Appointment,
    AppointmentHistoryDeletionError,
    AvailabilityException,
    Business,
    BusinessLocation,
    BusinessHours,
    Customer,
    Service,
    Staff,
    StaffLocation,
    StaffAvailability,
    User,
    local_schedule_datetime_to_utc,
    staff_services,
)
from app.core.services.tenant_queries import TenantAccessDenied, tenant_select
from app.core.services.business_locations import deactivate_business_location
from app.extensions import db


class TestConfig:
    TESTING = True
    SECRET_KEY = "test-secret"
    JWT_SECRET_KEY = "test-jwt-secret"
    RATELIMIT_STORAGE_URI = "memory://"
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    CORS_ORIGINS = ()


TABLES = (
    Business.__table__,
    BusinessLocation.__table__,
    User.__table__,
    Customer.__table__,
    Service.__table__,
    Staff.__table__,
    StaffLocation.__table__,
    staff_services,
    BusinessHours.__table__,
    StaffAvailability.__table__,
    AvailabilityException.__table__,
    Appointment.__table__,
)


@pytest.fixture
def app():
    app = create_app(TestConfig)
    with app.app_context():
        with db.engine.connect() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            # The full Conversation DDL uses PostgreSQL-specific SET NULL syntax.
            connection.exec_driver_sql(
                "CREATE TABLE conversations ("
                "id VARCHAR(36) NOT NULL, "
                "business_id VARCHAR(36) NOT NULL, "
                "UNIQUE (business_id, id))"
            )
        db.metadata.create_all(bind=db.engine, tables=TABLES)
        yield app
        db.session.remove()
        db.metadata.drop_all(bind=db.engine, tables=TABLES)
        with db.engine.connect() as connection:
            connection.exec_driver_sql("DROP TABLE conversations")


def make_business(name, slug, currency="CAD", timezone_name="UTC"):
    return Business(
        name=name,
        slug=slug,
        currency=currency,
        timezone=timezone_name,
    )


def make_service(business, *, name="Consultation", requires_staff=True):
    return Service(
        business=business,
        name=name,
        slug=name.lower().replace(" ", "-"),
        duration_minutes=60,
        price=Decimal("45.00"),
        requires_staff=requires_staff,
    )


def make_staff(business, *, first_name="Sam", user_id=None):
    return Staff(
        business=business,
        user_id=user_id,
        first_name=first_name,
        last_name="Provider",
    )


def as_utc(value):
    if value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def test_service_creation_defaults_currency_and_validates_duration_price(app):
    business = make_business("Studio", "studio", currency="USD")
    service = make_service(business, requires_staff=False)
    db.session.add(service)
    db.session.commit()
    assert service.currency == "USD"
    assert service.price == Decimal("45.00")

    free_service = Service(
        business=business,
        name="Free introduction",
        slug="free-introduction",
        duration_minutes=30,
        price=Decimal("0.00"),
        currency="USD",
    )
    db.session.add(free_service)
    db.session.commit()
    assert free_service.price == Decimal("0.00")

    invalid_duration = Service(
        business=business,
        name="Invalid duration",
        slug="invalid-duration",
        duration_minutes=0,
        price=Decimal("0.00"),
        currency="USD",
    )
    db.session.add(invalid_duration)
    with pytest.raises(IntegrityError):
        db.session.flush()
    db.session.rollback()

    invalid_price = Service(
        business=business,
        name="Invalid price",
        slug="invalid-price",
        duration_minutes=30,
        price=Decimal("-1.00"),
        currency="USD",
    )
    db.session.add(invalid_price)
    with pytest.raises(IntegrityError):
        db.session.flush()
    db.session.rollback()


def test_staff_service_assignments_are_tenant_scoped_and_unique(app):
    business_a = make_business("Studio A", "studio-a")
    business_b = make_business("Studio B", "studio-b")
    staff_a = make_staff(business_a)
    service_a = make_service(business_a)
    service_b = make_service(business_b)
    db.session.add_all([staff_a, service_a, service_b])
    db.session.commit()

    staff_a.services.append(service_a)
    db.session.commit()
    assert staff_a.services == [service_a]

    with pytest.raises(IntegrityError):
        db.session.execute(
            insert(staff_services).values(
                business_id=business_a.id,
                staff_id=staff_a.id,
                service_id=service_a.id,
            )
        )
    db.session.rollback()

    with pytest.raises(IntegrityError):
        db.session.execute(
            insert(staff_services).values(
                business_id=business_a.id,
                staff_id=staff_a.id,
                service_id=service_b.id,
            )
        )
    db.session.rollback()


def test_staff_user_link_cannot_cross_businesses(app):
    business_a = make_business("Studio A", "studio-a")
    business_b = make_business("Studio B", "studio-b")
    user_b = User(
        business=business_b,
        first_name="Lee",
        last_name="User",
        email="lee@example.com",
        password_hash="test-hash",
    )
    db.session.add(user_b)
    db.session.commit()

    invalid_staff = make_staff(business_a, user_id=user_b.id)
    db.session.add(invalid_staff)
    with pytest.raises(IntegrityError):
        db.session.flush()
    db.session.rollback()


def test_business_hours_split_shifts_and_staff_availability(app):
    business = make_business("Studio", "studio")
    staff = make_staff(business)
    db.session.add_all(
        [
            BusinessHours(
                business=business,
                day_of_week=0,
                opening_time=time(9),
                closing_time=time(12),
            ),
            BusinessHours(
                business=business,
                day_of_week=0,
                opening_time=time(13),
                closing_time=time(17),
            ),
            StaffAvailability(
                business=business,
                staff=staff,
                day_of_week=0,
                start_time=time(10),
                end_time=time(16),
                is_available=True,
            ),
        ]
    )
    db.session.commit()

    assert len(business.business_hours) == 2
    assert staff.availability[0].start_time == time(10)

    invalid_hours = BusinessHours(
        business=business,
        day_of_week=1,
        opening_time=time(17),
        closing_time=time(9),
    )
    db.session.add(invalid_hours)
    with pytest.raises(IntegrityError):
        db.session.flush()
    db.session.rollback()


def test_availability_exceptions_use_utc_and_business_timezone_conversion(app):
    business = make_business(
        "Toronto Studio",
        "toronto-studio",
        timezone_name="America/Toronto",
    )
    staff = make_staff(business)
    exception = AvailabilityException(
        business=business,
        staff=staff,
        exception_type="staff_leave",
        starts_at=datetime(2026, 1, 5, 9, tzinfo=timezone(timedelta(hours=-5))),
        ends_at=datetime(2026, 1, 5, 17, tzinfo=timezone(timedelta(hours=-5))),
        is_available=False,
    )
    db.session.add(exception)
    assert exception.starts_at == datetime(2026, 1, 5, 14, tzinfo=UTC)
    db.session.commit()

    local_open = local_schedule_datetime_to_utc(
        business,
        date(2026, 1, 5),
        time(9),
    )
    assert local_open == datetime(2026, 1, 5, 14, tzinfo=UTC)
    first_ambiguous_time = local_schedule_datetime_to_utc(
        business,
        date(2026, 11, 1),
        time(1, 30),
        fold=0,
    )
    second_ambiguous_time = local_schedule_datetime_to_utc(
        business,
        date(2026, 11, 1),
        time(1, 30),
        fold=1,
    )
    assert second_ambiguous_time - first_ambiguous_time == timedelta(hours=1)
    with pytest.raises(ValueError, match="does not exist"):
        local_schedule_datetime_to_utc(
            business,
            date(2026, 3, 8),
            time(2, 30),
        )


def test_appointment_snapshots_transitions_and_retention(app):
    business = make_business("Studio", "studio")
    service = make_service(business)
    staff = make_staff(business)
    customer = Customer(
        business=business,
        first_name="Taylor",
        last_name="Client",
        email="taylor@example.com",
        phone="555-0100",
    )
    staff.services.append(service)
    start = datetime(2026, 1, 5, 15, tzinfo=UTC)
    appointment = Appointment(
        business=business,
        service=service,
        staff=staff,
        customer=customer,
        appointment_number="APT-001",
        start_at=start,
        end_at=start + timedelta(minutes=60),
        booking_source="website",
    )
    db.session.add(appointment)
    db.session.commit()

    assert appointment.location_id is None
    assert appointment.customer_name_snapshot == "Taylor Client"
    assert appointment.service_name_snapshot == "Consultation"
    assert appointment.service_price_snapshot == Decimal("45.00")
    assert appointment.duration_minutes_snapshot == 60
    assert appointment.currency == "CAD"
    assert appointment.staff_name_snapshot == "Sam Provider"
    assert as_utc(appointment.buffered_start_at) == start
    assert as_utc(appointment.buffered_end_at) == start + timedelta(minutes=60)

    service.name = "Updated service"
    service.price = Decimal("90.00")
    service.active = False
    service.booking_enabled = False
    customer.first_name = "Changed"
    staff.display_name = "Updated display name"
    db.session.commit()
    assert appointment.service_name_snapshot == "Consultation"
    assert appointment.service_price_snapshot == Decimal("45.00")
    assert appointment.duration_minutes_snapshot == 60
    assert appointment.currency == "CAD"
    assert appointment.customer_name_snapshot == "Taylor Client"
    assert appointment.staff_name_snapshot == "Sam Provider"

    appointment.start_at = datetime(2026, 1, 6, 15, tzinfo=UTC)
    appointment.end_at = datetime(2026, 1, 6, 16, tzinfo=UTC)
    db.session.commit()
    assert as_utc(appointment.buffered_start_at) == as_utc(appointment.start_at)
    assert as_utc(appointment.buffered_end_at) == as_utc(appointment.end_at)
    assert appointment.service_name_snapshot == "Consultation"
    assert appointment.service_price_snapshot == Decimal("45.00")
    assert appointment.duration_minutes_snapshot == 60
    assert appointment.currency == "CAD"

    transition_time = datetime(2026, 1, 1, tzinfo=UTC)
    appointment.transition_to("confirmed", at=transition_time)
    appointment.transition_to("completed", at=transition_time + timedelta(days=1))
    assert appointment.confirmed_at == transition_time
    assert appointment.completed_at == transition_time + timedelta(days=1)
    db.session.commit()
    with pytest.raises(ValueError, match="Cannot transition"):
        appointment.transition_to("cancelled")

    with pytest.raises(AppointmentHistoryDeletionError):
        db.session.delete(appointment)
        db.session.flush()
    db.session.rollback()
    with pytest.raises(AppointmentHistoryDeletionError):
        db.session.execute(delete(Appointment))


def test_appointment_locations_are_optional_tenant_scoped_and_historical(app):
    business_a = make_business("Business A", "business-a")
    business_b = make_business("Business B", "business-b")
    service_a = make_service(business_a)
    staff_a = make_staff(business_a)
    location_a = BusinessLocation(
        business=business_a,
        slug="main",
        name="Main location",
        timezone=business_a.timezone,
        is_default=True,
    )
    location_b = BusinessLocation(
        business=business_b,
        slug="main",
        name="Main location",
        timezone=business_b.timezone,
        is_default=True,
    )
    staff_a.services.append(service_a)
    db.session.add_all([business_a, business_b, service_a, staff_a])
    db.session.flush()

    assignment = StaffLocation(
        business_id=business_a.id,
        staff_id=staff_a.id,
        location_id=location_a.id,
    )
    appointment = Appointment(
        business=business_a,
        service=service_a,
        staff=staff_a,
        location=location_a,
        appointment_number="APT-LOCATION",
        customer_name_snapshot="Guest",
        start_at=datetime(2026, 2, 1, 13, tzinfo=UTC),
        end_at=datetime(2026, 2, 1, 14, tzinfo=UTC),
        booking_source="dashboard",
    )
    db.session.add_all([assignment, appointment])
    db.session.commit()

    assert appointment.location_id == location_a.id
    assert appointment.location.id == location_a.id
    assignment.is_active = False
    db.session.commit()
    assert db.session.get(Appointment, appointment.id) is not None
    assert (
        db.session.get(
            StaffLocation,
            (business_a.id, staff_a.id, location_a.id),
        ).is_active
        is False
    )
    deactivate_business_location(
        business_id=business_a.id,
        location_id=location_a.id,
    )
    db.session.commit()
    assert db.session.get(Appointment, appointment.id) is not None
    assert (
        db.session.get(
            StaffLocation,
            (business_a.id, staff_a.id, location_a.id),
        )
        is not None
    )

    cross_tenant_appointment = Appointment(
        business=business_a,
        service=service_a,
        staff=staff_a,
        location=location_b,
        appointment_number="APT-CROSS-LOCATION",
        customer_name_snapshot="Guest",
        start_at=datetime(2026, 2, 2, 13, tzinfo=UTC),
        end_at=datetime(2026, 2, 2, 14, tzinfo=UTC),
        booking_source="dashboard",
    )
    db.session.add(cross_tenant_appointment)
    with pytest.raises(IntegrityError):
        db.session.flush()
    db.session.rollback()


def test_persisted_appointment_service_cannot_be_changed(app):
    business = make_business("Studio", "studio")
    original_service = make_service(
        business,
        name="Initial consultation",
        requires_staff=False,
    )
    replacement_service = make_service(
        business,
        name="Follow-up consultation",
        requires_staff=False,
    )
    start = datetime(2026, 3, 1, 15, tzinfo=UTC)
    appointment = Appointment(
        business=business,
        service=original_service,
        appointment_number="APT-SNAPSHOT-001",
        customer_name_snapshot="Guest Client",
        start_at=start,
        end_at=start + timedelta(minutes=60),
        booking_source="dashboard",
    )
    db.session.add_all([appointment, replacement_service])
    db.session.commit()

    original_snapshot = (
        appointment.service_name_snapshot,
        appointment.service_price_snapshot,
        appointment.currency,
        appointment.duration_minutes_snapshot,
    )
    original_service.name = "Renamed consultation"
    original_service.price = Decimal("90.00")
    db.session.commit()

    appointment.service = original_service
    assert (
        appointment.service_name_snapshot,
        appointment.service_price_snapshot,
        appointment.currency,
        appointment.duration_minutes_snapshot,
    ) == original_snapshot

    with pytest.raises(ValueError, match="service cannot be changed"):
        appointment.service = replacement_service
    with pytest.raises(ValueError, match="service cannot be changed"):
        appointment.service_id = replacement_service.id

    assert appointment.service_id == original_service.id
    assert (
        appointment.service_name_snapshot,
        appointment.service_price_snapshot,
        appointment.currency,
        appointment.duration_minutes_snapshot,
    ) == original_snapshot

    new_appointment = Appointment(
        business=business,
        service=replacement_service,
        appointment_number="APT-SNAPSHOT-002",
        customer_name_snapshot="Guest Client",
        start_at=start + timedelta(days=2),
        end_at=start + timedelta(days=2, minutes=60),
        booking_source="dashboard",
    )
    db.session.add(new_appointment)
    db.session.commit()
    assert new_appointment.service_name_snapshot == "Follow-up consultation"
    assert new_appointment.service_price_snapshot == Decimal("45.00")
    assert new_appointment.currency == "CAD"


@pytest.mark.parametrize(
    ("local_start", "expected_start_utc"),
    [
        (
            datetime(2026, 11, 1, 1, 30, tzinfo=ZoneInfo("America/New_York"), fold=1),
            datetime(2026, 11, 1, 6, 30, tzinfo=UTC),
        ),
        (
            datetime(2026, 3, 8, 1, 30, tzinfo=ZoneInfo("America/New_York")),
            datetime(2026, 3, 8, 6, 30, tzinfo=UTC),
        ),
    ],
)
def test_appointment_buffers_use_utc_elapsed_time_across_dst(
    app, local_start, expected_start_utc
):
    business = make_business("Toronto Studio", "toronto-studio")
    service = make_service(business, requires_staff=False)
    service.buffer_before_minutes = 30
    service.buffer_after_minutes = 45
    start_utc = local_start.astimezone(UTC)
    appointment = Appointment(
        business=business,
        service=service,
        appointment_number="APT-DST",
        customer_name_snapshot="Guest Client",
        start_at=local_start,
        end_at=start_utc + timedelta(minutes=60),
        booking_source="dashboard",
    )
    db.session.add(appointment)
    db.session.commit()

    assert as_utc(appointment.start_at) == expected_start_utc
    assert as_utc(appointment.buffered_start_at) == expected_start_utc - timedelta(
        minutes=30
    )
    assert as_utc(appointment.buffered_end_at) == expected_start_utc + timedelta(
        minutes=105
    )

    with pytest.raises(ValueError, match="calculated automatically"):
        appointment.buffered_start_at = expected_start_utc

    appointment.start_at = expected_start_utc + timedelta(days=1)
    appointment.end_at = expected_start_utc + timedelta(days=1, minutes=60)
    db.session.commit()
    assert as_utc(appointment.buffered_start_at) == as_utc(
        appointment.start_at
    ) - timedelta(minutes=30)
    assert as_utc(appointment.buffered_end_at) == as_utc(
        appointment.end_at
    ) + timedelta(minutes=45)


def test_tenant_select_and_staff_assignment_constraints(app):
    business_a = make_business("Studio A", "studio-a")
    business_b = make_business("Studio B", "studio-b")
    user_a = User(
        business=business_a,
        first_name="Alex",
        last_name="Owner",
        email="alex@example.com",
        password_hash="test-hash",
    )
    customer_b = Customer(
        business=business_b,
        first_name="Guest",
        last_name="Client",
    )
    service_a = make_service(business_a, requires_staff=False)
    staff_a = make_staff(business_a)
    service_b = make_service(business_b)
    db.session.add_all([user_a, customer_b, service_a, staff_a, service_b])
    db.session.commit()

    assert db.session.scalars(
        tenant_select(
            Service,
            authenticated_user_id=user_a.id,
            business_id=business_a.id,
        )
    ).all() == [service_a]
    with pytest.raises(TenantAccessDenied):
        tenant_select(
            Service,
            authenticated_user_id=user_a.id,
            business_id=business_b.id,
        )

    cross_tenant_appointment = Appointment(
        business=business_a,
        service=service_a,
        customer=customer_b,
        appointment_number="APT-CROSS-TENANT",
        start_at=datetime(2026, 2, 1, 13, tzinfo=UTC),
        end_at=datetime(2026, 2, 1, 14, tzinfo=UTC),
        booking_source="dashboard",
    )
    db.session.add(cross_tenant_appointment)
    with pytest.raises(IntegrityError):
        db.session.flush()
    db.session.rollback()

    appointment = Appointment(
        business=business_a,
        service=service_a,
        staff=staff_a,
        appointment_number="APT-BAD-ASSIGNMENT",
        customer_name_snapshot="Guest",
        start_at=datetime(2026, 2, 1, 15, tzinfo=UTC),
        end_at=datetime(2026, 2, 1, 16, tzinfo=UTC),
        booking_source="dashboard",
    )
    db.session.add(appointment)
    with pytest.raises(IntegrityError):
        db.session.flush()
    db.session.rollback()


def test_postgresql_appointment_constraints_compile_for_overlap_and_buffers():
    ddl = str(
        CreateTable(Appointment.__table__).compile(
            dialect=postgresql.dialect(server_version_info=(16, 0))
        )
    )
    assert "EXCLUDE USING gist" in ddl
    assert "ex_appointments_staff_no_overlap" in ddl
    assert "ex_appointments_customer_no_overlap" in ddl
    assert "tstzrange(buffered_start_at, buffered_end_at, '[)')" in ddl
    assert "tstzrange(start_at -" not in ddl
    assert "INTERVAL '1 minute'" in ddl
    assert "ck_appointments_duration_matches_time" in ddl
