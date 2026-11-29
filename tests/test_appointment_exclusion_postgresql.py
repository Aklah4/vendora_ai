import os
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from app import create_app
from app.core.models import Appointment, Business, Customer, Service, Staff
from app.extensions import db


class PostgreSQLTestConfig:
    TESTING = True
    SECRET_KEY = "postgres-test-secret"
    JWT_SECRET_KEY = "postgres-test-jwt-secret"
    RATELIMIT_STORAGE_URI = "memory://"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    CORS_ORIGINS = ()


@pytest.fixture
def postgres_session():
    database_url = os.environ.get("VENDORA_TEST_POSTGRESQL_URL")
    if not database_url:
        pytest.skip(
            "Set VENDORA_TEST_POSTGRESQL_URL to run PostgreSQL integration tests."
        )

    url = make_url(database_url)
    if url.drivername not in {"postgresql", "postgresql+psycopg2"}:
        pytest.fail("PostgreSQL integration tests require a PostgreSQL connection URL.")
    if url.host not in {"localhost", "127.0.0.1", "::1"}:
        pytest.fail("PostgreSQL integration tests are restricted to a local database.")
    if url.port != 5433 or url.query:
        pytest.fail(
            "PostgreSQL integration tests require the local Docker PostgreSQL port "
            "without URL query overrides."
        )
    if url.database != "vendora_migration_test":
        pytest.fail(
            "PostgreSQL integration tests are restricted to the explicitly "
            "approved vendora_migration_test database."
        )

    PostgreSQLTestConfig.SQLALCHEMY_DATABASE_URI = database_url
    app = create_app(PostgreSQLTestConfig)
    with app.app_context():
        connection = None
        transaction = None
        session_factory = db.session.session_factory
        original_bind = session_factory.kw.get("bind")
        try:
            connection = db.engine.connect()
            version, database, schema = connection.execute(
                text("SELECT version(), current_database(), current_schema()")
            ).one()
            if not version.startswith("PostgreSQL 16"):
                pytest.fail("PostgreSQL integration tests require PostgreSQL 16.")
            if database != "vendora_migration_test" or schema != "public":
                pytest.fail(
                    "PostgreSQL integration tests require "
                    "vendora_migration_test.public."
                )
            revision = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            if revision != "6c6cb8359cb6":
                pytest.fail(
                    "Apply the initial Vendora migration before integration tests."
                )

            connection.rollback()
            transaction = connection.begin()
            db.session.remove()
            db.session.configure(bind=connection)
            yield db.session
        finally:
            try:
                db.session.remove()
            finally:
                try:
                    if transaction is not None and transaction.is_active:
                        transaction.rollback()
                finally:
                    try:
                        db.session.remove()
                    finally:
                        try:
                            db.session.configure(bind=original_bind)
                        finally:
                            if connection is not None:
                                connection.close()


def _create_booking_context(session):
    suffix = uuid.uuid4().hex
    business = Business(name="PostgreSQL Test", slug=f"pg-test-{suffix}")
    customer_a = Customer(
        business=business,
        first_name="Casey",
        last_name="Customer",
    )
    customer_b = Customer(
        business=business,
        first_name="Riley",
        last_name="Customer",
    )
    customer_c = Customer(
        business=business,
        first_name="Jordan",
        last_name="Customer",
    )
    service = Service(
        business=business,
        name="PostgreSQL Test Service",
        slug=f"pg-test-service-{suffix}",
        duration_minutes=60,
        price=Decimal("25.00"),
        requires_staff=True,
    )
    staff_a = Staff(
        business=business,
        first_name="Staff",
        last_name="One",
    )
    staff_b = Staff(
        business=business,
        first_name="Staff",
        last_name="Two",
    )
    staff_a.services.append(service)
    staff_b.services.append(service)
    session.add_all(
        [business, customer_a, customer_b, customer_c, service, staff_a, staff_b]
    )
    session.flush()
    return (
        business,
        customer_a,
        customer_b,
        customer_c,
        service,
        staff_a,
        staff_b,
        suffix,
    )


def _appointment(
    *,
    business,
    customer,
    service,
    staff,
    suffix,
    start,
    status="pending",
    before=0,
    after=0,
):
    appointment = Appointment(
        business_id=business.id,
        customer_id=customer.id,
        service_id=service.id,
        staff_id=staff.id,
        appointment_number=f"PG-{suffix[:8]}-{uuid.uuid4().hex}",
        customer_name_snapshot="Test Customer",
        service_name_snapshot=service.name,
        service_price_snapshot=service.price,
        currency=service.currency,
        duration_minutes_snapshot=service.duration_minutes,
        requires_staff_snapshot=service.requires_staff,
        staff_name_snapshot=staff.display_name or staff.full_name,
        start_at=start,
        end_at=start + timedelta(minutes=60),
        status=status,
        booking_source="dashboard",
    )
    appointment.buffer_before_minutes_snapshot = before
    appointment.buffer_after_minutes_snapshot = after
    return appointment


def _assert_exclusion_violation(session, appointment, expected_constraint):
    with pytest.raises(IntegrityError) as error, session.begin_nested():
        session.add(appointment)
        session.flush()
    assert error.value.orig.diag.constraint_name == expected_constraint


def test_postgresql_staff_exclusion_applies_buffers_and_half_open_boundaries(
    postgres_session,
):
    (
        business,
        customer_a,
        customer_b,
        customer_c,
        service,
        staff_a,
        _,
        suffix,
    ) = _create_booking_context(postgres_session)
    start = datetime(2026, 6, 1, 9, tzinfo=UTC)
    first = _appointment(
        business=business,
        customer=customer_a,
        service=service,
        staff=staff_a,
        suffix=suffix,
        start=start,
        before=10,
        after=15,
    )
    postgres_session.add(first)
    postgres_session.flush()
    assert first.buffered_start_at == start - timedelta(minutes=10)
    assert first.buffered_end_at == start + timedelta(minutes=75)

    adjacent = _appointment(
        business=business,
        customer=customer_c,
        service=service,
        staff=staff_a,
        suffix=suffix,
        start=start + timedelta(minutes=75),
    )
    postgres_session.add(adjacent)
    postgres_session.flush()

    overlapping = _appointment(
        business=business,
        customer=customer_b,
        service=service,
        staff=staff_a,
        suffix=suffix,
        start=start + timedelta(minutes=74),
    )
    _assert_exclusion_violation(
        postgres_session,
        overlapping,
        "ex_appointments_staff_no_overlap",
    )


def test_postgresql_before_buffer_only_overlap_is_rejected(postgres_session):
    business, customer_a, customer_b, _, service, staff_a, _, suffix = (
        _create_booking_context(postgres_session)
    )
    start = datetime(2026, 6, 4, 9, tzinfo=UTC)
    buffered = _appointment(
        business=business,
        customer=customer_a,
        service=service,
        staff=staff_a,
        suffix=suffix,
        start=start,
        before=10,
    )
    postgres_session.add(buffered)
    postgres_session.flush()
    assert buffered.buffered_start_at == start - timedelta(minutes=10)

    prior = _appointment(
        business=business,
        customer=customer_b,
        service=service,
        staff=staff_a,
        suffix=suffix,
        start=start - timedelta(minutes=65),
    )
    assert prior.end_at == start - timedelta(minutes=5)
    _assert_exclusion_violation(
        postgres_session,
        prior,
        "ex_appointments_staff_no_overlap",
    )


def test_postgresql_customer_exclusion_ignores_non_active_and_detects_active_overlap(
    postgres_session,
):
    business, customer_a, _, _, service, staff_a, staff_b, suffix = (
        _create_booking_context(postgres_session)
    )
    start = datetime(2026, 6, 2, 9, tzinfo=UTC)
    cancelled = _appointment(
        business=business,
        customer=customer_a,
        service=service,
        staff=staff_a,
        suffix=suffix,
        start=start,
        status="cancelled",
    )
    postgres_session.add(cancelled)
    postgres_session.flush()

    active = _appointment(
        business=business,
        customer=customer_a,
        service=service,
        staff=staff_b,
        suffix=suffix,
        start=start,
        status="confirmed",
    )
    postgres_session.add(active)
    postgres_session.flush()

    overlap = _appointment(
        business=business,
        customer=customer_a,
        service=service,
        staff=staff_a,
        suffix=suffix,
        start=start + timedelta(minutes=30),
    )
    _assert_exclusion_violation(
        postgres_session,
        overlap,
        "ex_appointments_customer_no_overlap",
    )


def test_postgresql_completed_appointment_does_not_block_rebooking(postgres_session):
    business, customer_a, _, _, service, staff_a, _, suffix = _create_booking_context(
        postgres_session
    )
    start = datetime(2026, 6, 5, 9, tzinfo=UTC)
    completed = _appointment(
        business=business,
        customer=customer_a,
        service=service,
        staff=staff_a,
        suffix=suffix,
        start=start,
        status="completed",
    )
    rebooking = _appointment(
        business=business,
        customer=customer_a,
        service=service,
        staff=staff_a,
        suffix=suffix,
        start=start,
    )
    postgres_session.add_all([completed, rebooking])
    postgres_session.flush()


def test_postgresql_overlaps_are_allowed_for_different_customers_and_staff(
    postgres_session,
):
    business, customer_a, customer_b, _, service, staff_a, staff_b, suffix = (
        _create_booking_context(postgres_session)
    )
    start = datetime(2026, 6, 6, 9, tzinfo=UTC)
    first = _appointment(
        business=business,
        customer=customer_a,
        service=service,
        staff=staff_a,
        suffix=suffix,
        start=start,
    )
    second = _appointment(
        business=business,
        customer=customer_b,
        service=service,
        staff=staff_b,
        suffix=suffix,
        start=start + timedelta(minutes=30),
    )
    postgres_session.add_all([first, second])
    postgres_session.flush()
    assert first.buffered_start_at < second.buffered_end_at
    assert second.buffered_start_at < first.buffered_end_at


def test_postgresql_trigger_recalculates_buffers_on_direct_updates_across_dst(
    postgres_session,
):
    business, customer_a, _, _, service, staff_a, _, suffix = _create_booking_context(
        postgres_session
    )
    start = datetime(2026, 11, 1, 6, 30, tzinfo=UTC)
    appointment = _appointment(
        business=business,
        customer=customer_a,
        service=service,
        staff=staff_a,
        suffix=suffix,
        start=start,
        before=5,
        after=10,
    )
    postgres_session.add(appointment)
    postgres_session.flush()
    assert appointment.buffered_start_at == start - timedelta(minutes=5)
    assert appointment.buffered_end_at == start + timedelta(minutes=70)

    next_start = datetime(2026, 3, 8, 6, 30, tzinfo=UTC)
    postgres_session.execute(
        text(
            "UPDATE appointments "
            "SET start_at = :start_at, end_at = :end_at, "
            "buffer_before_minutes_snapshot = 20, "
            "buffer_after_minutes_snapshot = 25 "
            ", buffered_start_at = :wrong_buffer_start "
            ", buffered_end_at = :wrong_buffer_end "
            "WHERE id = :appointment_id"
        ),
        {
            "start_at": next_start,
            "end_at": next_start + timedelta(minutes=60),
            "wrong_buffer_start": next_start,
            "wrong_buffer_end": next_start,
            "appointment_id": appointment.id,
        },
    )
    postgres_session.expire(appointment)
    assert appointment.buffered_start_at == next_start - timedelta(minutes=20)
    assert appointment.buffered_end_at == next_start + timedelta(minutes=85)
