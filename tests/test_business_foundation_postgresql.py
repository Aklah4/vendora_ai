import importlib.util
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from alembic import command as alembic_command
from alembic.migration import MigrationContext
from alembic.operations import Operations
import pytest
from sqlalchemy import delete, insert, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app import create_app
from app.core.models import (
    Appointment,
    Business,
    BusinessCapability,
    BusinessLocation,
    Customer,
    LocationAccessEvent,
    Product,
    Service,
    Staff,
    StaffLocation,
    User,
    UserLocationAccess,
)
from app.core.services.business_locations import (
    deactivate_location_for_context,
    set_default_business_location,
)
from app.core.services.authorization import AuthorizationResourceNotFound
from app.core.services.location_access import (
    grant_user_location_access,
    revoke_user_location_access,
)
from app.core.services.tenant_queries import load_business_context
from app.extensions import db

pytestmark = pytest.mark.postgresql


class PostgreSQLTestConfig:
    APP_ENV = "testing"
    TESTING = True
    SECRET_KEY = "postgres-business-test-secret"
    JWT_SECRET_KEY = "postgres-business-test-jwt-secret"
    REDIS_URL = None
    RATELIMIT_STORAGE_URI = "memory://"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    CORS_ORIGINS = ()


@pytest.fixture
def postgres_app(postgresql_test_url):
    PostgreSQLTestConfig.SQLALCHEMY_DATABASE_URI = postgresql_test_url
    app = create_app(PostgreSQLTestConfig)
    with app.app_context():
        with db.engine.connect() as connection:
            version, database, schema = connection.execute(
                text("SELECT version(), current_database(), current_schema()")
            ).one()
            if not version.startswith("PostgreSQL 16"):
                pytest.fail("PostgreSQL integration tests require PostgreSQL 16.")
            if database != "vendora_ci_test" or schema != "public":
                pytest.fail(
                    "PostgreSQL integration tests require vendora_ci_test.public."
                )
            revision = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            if revision != "f4b3c9d2a617":
                pytest.fail(
                    "Apply the current Vendora migrations before integration tests."
                )
    return app


def load_migration():
    migration_path = (
        Path(__file__).parents[1]
        / "migrations"
        / "versions"
        / "d5c7a19e4f32_business_core_models.py"
    )
    spec = importlib.util.spec_from_file_location(
        "business_core_models_migration",
        migration_path,
    )
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


_D5_PROFILE_FIELDS = (
    "description",
    "mailing_address_line1",
    "mailing_address_line2",
    "mailing_city",
    "mailing_region",
    "mailing_postal_code",
    "mailing_country_code",
    "capabilities_configured_at",
)


_D5_GUARD_CASES = [
    pytest.param("business_capabilities", None, id="business-capabilities"),
    pytest.param("business_locations", None, id="business-locations"),
    pytest.param(
        "user_location_access",
        None,
        id="business-location-and-user-access",
    ),
    pytest.param(
        "staff_locations",
        None,
        id="business-location-and-staff-assignment",
    ),
    pytest.param("appointment_location", None, id="appointment-and-location"),
    *[
        pytest.param("business_profile", field, id=f"business-profile-{field}")
        for field in _D5_PROFILE_FIELDS
    ],
]


def _assert_d5_guard_has_no_preexisting_data(connection):
    guard_queries = (
        "SELECT EXISTS (SELECT 1 FROM business_capabilities)",
        "SELECT EXISTS (SELECT 1 FROM business_locations)",
        "SELECT EXISTS (SELECT 1 FROM user_location_access)",
        "SELECT EXISTS (SELECT 1 FROM staff_locations)",
        "SELECT EXISTS (SELECT 1 FROM location_access_events)",
        "SELECT EXISTS (SELECT 1 FROM appointments WHERE location_id IS NOT NULL)",
        """
        SELECT EXISTS (
            SELECT 1 FROM businesses
            WHERE description IS NOT NULL
               OR mailing_address_line1 IS NOT NULL
               OR mailing_address_line2 IS NOT NULL
               OR mailing_city IS NOT NULL
               OR mailing_region IS NOT NULL
               OR mailing_postal_code IS NOT NULL
               OR mailing_country_code IS NOT NULL
               OR capabilities_configured_at IS NOT NULL
        )
        """,
    )
    assert not any(
        connection.execute(text(query)).scalar_one() for query in guard_queries
    ), "The guarded PostgreSQL test database contains pre-existing downgrade data."


def _d5_schema_snapshot(connection):
    revision = connection.execute(
        text("SELECT version_num FROM alembic_version")
    ).scalar_one()
    tables = tuple(
        connection.execute(
            text(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public'
                  AND table_name IN (
                      'business_capabilities',
                      'business_locations',
                      'user_location_access',
                      'staff_locations',
                      'location_access_events'
                  )
                ORDER BY table_name
                """
            )
        ).scalars()
    )
    columns = tuple(
        connection.execute(
            text(
                """
                SELECT table_name, column_name
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND (
                      (table_name = 'businesses' AND column_name IN (
                          'description',
                          'mailing_address_line1',
                          'mailing_address_line2',
                          'mailing_city',
                          'mailing_region',
                          'mailing_postal_code',
                          'mailing_country_code',
                          'capabilities_configured_at'
                      ))
                      OR (table_name = 'appointments' AND column_name = 'location_id')
                      OR table_name = 'location_access_events'
                  )
                ORDER BY table_name, column_name
                """
            )
        ).all()
    )
    constraints = tuple(
        connection.execute(
            text(
                """
                SELECT conname, contype, confdeltype, pg_get_constraintdef(oid)
                FROM pg_constraint
                WHERE conname IN (
                    'fk_business_locations_business',
                    'fk_business_capabilities_business',
                    'fk_business_capabilities_updated_by_user',
                    'fk_user_location_access_location',
                    'fk_staff_locations_location',
                    'fk_appointments_business_location',
                    'ck_business_locations_slug_canonical',
                    'ck_business_locations_slug_lower_trimmed',
                    'fk_location_access_events_location',
                    'fk_location_access_events_subject_user',
                    'fk_location_access_events_actor_user',
                    'ck_location_access_events_action'
                )
                ORDER BY conname
                """
            )
        ).all()
    )
    indexes = tuple(
        connection.execute(
            text(
                """
                SELECT indexname, indexdef
                FROM pg_indexes
                WHERE schemaname = 'public'
                  AND indexname IN (
                      'uq_business_locations_one_active_default',
                      'ix_appointments_business_location',
                      'ix_location_access_events_business_location_created'
                  )
                ORDER BY indexname
                """
            )
        ).all()
    )

    assert revision == "f4b3c9d2a617"
    assert set(tables) == {
        "business_capabilities",
        "business_locations",
        "location_access_events",
        "staff_locations",
        "user_location_access",
    }
    assert len(columns) == 16
    constraint_map = {
        name: (kind, delete_rule, definition)
        for name, kind, delete_rule, definition in constraints
    }
    assert set(constraint_map) == {
        "fk_business_locations_business",
        "fk_business_capabilities_business",
        "fk_business_capabilities_updated_by_user",
        "fk_user_location_access_location",
        "fk_staff_locations_location",
        "fk_appointments_business_location",
        "ck_business_locations_slug_canonical",
        "ck_business_locations_slug_lower_trimmed",
        "fk_location_access_events_location",
        "fk_location_access_events_subject_user",
        "fk_location_access_events_actor_user",
        "ck_location_access_events_action",
    }
    assert constraint_map["fk_user_location_access_location"][:2] == ("f", "r")
    assert constraint_map["fk_staff_locations_location"][:2] == ("f", "r")
    assert constraint_map["fk_appointments_business_location"][:2] == ("f", "r")
    assert constraint_map["ck_business_locations_slug_canonical"][0] == "c"
    assert constraint_map["ck_business_locations_slug_lower_trimmed"][0] == "c"
    assert {name for name, _ in indexes} == {
        "uq_business_locations_one_active_default",
        "ix_appointments_business_location",
        "ix_location_access_events_business_location_created",
    }
    return revision, tables, columns, constraints, indexes


def _assert_d5_case_rows(connection, predicate, profile_field, business_id):
    counts = {
        table: connection.execute(
            text(f"SELECT count(*) FROM {table} WHERE business_id = :business_id"),
            {"business_id": business_id},
        ).scalar_one()
        for table in (
            "business_capabilities",
            "business_locations",
            "user_location_access",
            "staff_locations",
            "appointments",
        )
    }
    assert (
        connection.execute(
            text("SELECT count(*) FROM businesses WHERE id = :business_id"),
            {"business_id": business_id},
        ).scalar_one()
        == 1
    )

    expected = {table: 0 for table in counts}
    if predicate == "business_capabilities":
        expected["business_capabilities"] = 1
    elif predicate == "business_locations":
        expected["business_locations"] = 1
    elif predicate == "user_location_access":
        expected.update(business_locations=1, user_location_access=1)
    elif predicate == "staff_locations":
        expected.update(business_locations=1, staff_locations=1)
    elif predicate == "appointment_location":
        expected.update(business_locations=1, appointments=1)
        assert (
            connection.execute(
                text(
                    """
                    SELECT count(*)
                    FROM appointments AS appointment
                    JOIN business_locations AS location
                      ON location.business_id = appointment.business_id
                     AND location.id = appointment.location_id
                    WHERE appointment.business_id = :business_id
                      AND appointment.location_id IS NOT NULL
                    """
                ),
                {"business_id": business_id},
            ).scalar_one()
            == 1
        )
    else:
        assert predicate == "business_profile"
        assert (
            connection.execute(
                select(getattr(Business, profile_field)).where(
                    Business.id == business_id
                )
            ).scalar_one()
            is not None
        )
    assert counts == expected


def _cleanup_d5_case(connection, business_id):
    for table in (
        "appointments",
        "user_location_access",
        "staff_locations",
        "business_capabilities",
        "staff_services",
        "business_locations",
        "staff",
        "services",
        "customers",
        "users",
        "businesses",
    ):
        column = "id" if table == "businesses" else "business_id"
        connection.execute(
            text(f"DELETE FROM {table} WHERE {column} = :business_id"),
            {"business_id": business_id},
        )


def _assert_d5_case_clean(connection, business_id):
    for table in (
        "businesses",
        "business_capabilities",
        "business_locations",
        "user_location_access",
        "staff_locations",
        "appointments",
        "staff_services",
        "staff",
        "services",
        "customers",
        "users",
    ):
        column = "id" if table == "businesses" else "business_id"
        assert (
            connection.execute(
                text(f"SELECT count(*) FROM {table} WHERE {column} = :business_id"),
                {"business_id": business_id},
            ).scalar_one()
            == 0
        )


def test_capability_backfill_uses_existing_records_without_guessing(postgres_app):
    migration = load_migration()

    with postgres_app.app_context():
        businesses = [
            Business(name=f"Backfill {index}", slug=f"backfill-{index}")
            for index in range(4)
        ]
        db.session.add_all(businesses)
        db.session.flush()
        db.session.add_all(
            [
                Product(
                    business=businesses[0],
                    name="Product only",
                    slug="product-only",
                    price=10,
                    currency="CAD",
                ),
                Service(
                    business=businesses[1],
                    name="Service only",
                    slug="service-only",
                    duration_minutes=30,
                    price=10,
                    currency="CAD",
                ),
                Product(
                    business=businesses[2],
                    name="Both product",
                    slug="both-product",
                    price=10,
                    currency="CAD",
                ),
                Service(
                    business=businesses[2],
                    name="Both service",
                    slug="both-service",
                    duration_minutes=30,
                    price=10,
                    currency="CAD",
                ),
            ]
        )
        db.session.flush()

        migration._backfill_business_capabilities(db.session.connection())

        result = {
            business.slug: {
                row.capability_key: row.state
                for row in db.session.scalars(
                    select(BusinessCapability).where(
                        BusinessCapability.business_id == business.id
                    )
                )
            }
            for business in businesses
        }
        assert result == {
            "backfill-0": {"products": "enabled", "services": "pending"},
            "backfill-1": {"products": "pending", "services": "enabled"},
            "backfill-2": {"products": "enabled", "services": "enabled"},
            "backfill-3": {"products": "pending", "services": "pending"},
        }
        assert all(
            business.capabilities_configured_at is None for business in businesses
        )
        db.session.rollback()


@pytest.mark.parametrize(("predicate", "profile_field"), _D5_GUARD_CASES)
def test_first_stage_downgrade_refuses_populated_data(
    postgres_app,
    predicate,
    profile_field,
):
    migration = load_migration()
    suffix = uuid.uuid4().hex
    business_id = None
    test_error = None
    rollback_errors = []
    cleanup_errors = []
    verification_errors = []
    try:
        with postgres_app.app_context():
            with db.engine.connect() as connection:
                _assert_d5_guard_has_no_preexisting_data(connection)

            business_values = {
                "name": "D5 downgrade test",
                "slug": f"d5-downgrade-{suffix}",
            }
            if predicate == "business_profile":
                business_values[profile_field] = (
                    datetime.now(UTC)
                    if profile_field == "capabilities_configured_at"
                    else (
                        "CA"
                        if profile_field == "mailing_country_code"
                        else (
                            suffix[:30]
                            if profile_field == "mailing_postal_code"
                            else f"test-{suffix}"
                        )
                    )
                )
            business = Business(**business_values)
            db.session.add(business)
            db.session.flush()
            business_id = business.id

            if predicate == "business_capabilities":
                db.session.add(
                    BusinessCapability(
                        business_id=business_id,
                        capability_key="products",
                        state="enabled",
                    )
                )
            elif predicate in {
                "business_locations",
                "user_location_access",
                "staff_locations",
                "appointment_location",
            }:
                location = BusinessLocation(
                    business_id=business_id,
                    slug="main",
                    name="Main",
                    timezone="UTC",
                )
                db.session.add(location)
                db.session.flush()

                # The FK requires a location, so the earlier location check also matches.
                if predicate == "user_location_access":
                    user = User(
                        business_id=business_id,
                        first_name="Access",
                        last_name="Test",
                        email=f"access-{suffix}@example.test",
                        password_hash="test-hash",
                        role="staff",
                    )
                    db.session.add(user)
                    db.session.flush()
                    db.session.add(
                        UserLocationAccess(
                            business_id=business_id,
                            user_id=user.id,
                            location_id=location.id,
                        )
                    )
                elif predicate == "staff_locations":
                    staff = Staff(
                        business_id=business_id,
                        first_name="Staff",
                        last_name="Test",
                    )
                    db.session.add(staff)
                    db.session.flush()
                    db.session.add(
                        StaffLocation(
                            business_id=business_id,
                            staff_id=staff.id,
                            location_id=location.id,
                        )
                    )
                elif predicate == "appointment_location":
                    # The appointment also satisfies the earlier location predicate.
                    customer = Customer(
                        business_id=business_id,
                        first_name="Appointment",
                        last_name="Test",
                    )
                    service = Service(
                        business_id=business_id,
                        name="D5 Test Service",
                        slug=f"d5-service-{suffix}",
                        duration_minutes=30,
                        price=Decimal("10.00"),
                        currency="CAD",
                    )
                    staff = Staff(
                        business_id=business_id,
                        first_name="Appointment",
                        last_name="Staff",
                    )
                    staff.services.append(service)
                    db.session.add_all([customer, service, staff])
                    db.session.flush()
                    start_at = datetime.now(UTC).replace(microsecond=0) + timedelta(
                        days=2
                    )
                    appointment = Appointment(
                        business_id=business_id,
                        customer_id=customer.id,
                        service_id=service.id,
                        staff_id=staff.id,
                        location_id=location.id,
                        appointment_number=f"D5-{suffix}",
                        customer_name_snapshot="Appointment Test",
                        service_name_snapshot=service.name,
                        service_price_snapshot=service.price,
                        currency=service.currency,
                        duration_minutes_snapshot=service.duration_minutes,
                        requires_staff_snapshot=True,
                        staff_name_snapshot=staff.full_name,
                        start_at=start_at,
                        end_at=start_at + timedelta(minutes=30),
                        status="pending",
                        booking_source="dashboard",
                    )
                    db.session.add(appointment)

            db.session.flush()
            db.session.commit()
            db.session.remove()

        with postgres_app.app_context():
            with db.engine.connect() as connection:
                schema_before = _d5_schema_snapshot(connection)
                _assert_d5_case_rows(
                    connection,
                    predicate,
                    profile_field,
                    business_id,
                )

            with db.engine.connect() as connection:
                transaction = connection.begin()
                try:
                    with Operations.context(MigrationContext.configure(connection)):
                        with pytest.raises(
                            RuntimeError,
                            match=(
                                "Refusing downgrade because business capability "
                                "or location data would be removed"
                            ),
                        ):
                            migration.downgrade()
                finally:
                    try:
                        transaction.rollback()
                    except BaseException as error:
                        rollback_errors.append(error)

            with db.engine.connect() as connection:
                assert _d5_schema_snapshot(connection) == schema_before
                _assert_d5_case_rows(
                    connection,
                    predicate,
                    profile_field,
                    business_id,
                )
    except BaseException as error:
        test_error = error
    finally:
        try:
            with postgres_app.app_context():
                db.session.remove()
        except BaseException as error:
            cleanup_errors.append(error)

        if business_id is not None:
            try:
                with postgres_app.app_context():
                    with db.engine.begin() as connection:
                        _cleanup_d5_case(connection, business_id)
            except BaseException as error:
                cleanup_errors.append(error)
            finally:
                try:
                    with postgres_app.app_context():
                        with db.engine.connect() as connection:
                            _assert_d5_case_clean(connection, business_id)
                except BaseException as error:
                    verification_errors.append(error)

    failures = []
    if test_error is not None:
        test_error.add_note("Original D5 downgrade test failure.")
        failures.append(test_error)
    for error in rollback_errors:
        error.add_note("D5 downgrade test transaction rollback failure.")
        failures.append(error)
    for error in cleanup_errors:
        error.add_note("D5 downgrade test cleanup failure.")
        failures.append(error)
    for error in verification_errors:
        error.add_note("Fresh-connection residual-data verification failure.")
        failures.append(error)

    if len(failures) == 1:
        raise failures[0].with_traceback(failures[0].__traceback__)
    if failures:
        raise BaseExceptionGroup(
            "D5 downgrade test failures, ordered as original test, transaction "
            "rollback, cleanup, then residual verification.",
            failures,
        )


def test_concurrent_default_changes_keep_exactly_one_default(postgres_app):
    suffix = uuid.uuid4().hex
    with postgres_app.app_context():
        business = Business(name="Concurrent", slug=f"concurrent-{suffix}")
        locations = [
            BusinessLocation(
                business=business,
                slug=f"location-{index}",
                name=f"Location {index}",
                timezone="UTC",
                is_default=index == 0,
            )
            for index in range(3)
        ]
        db.session.add_all(locations)
        db.session.commit()
        business_id = business.id
        location_ids = [location.id for location in locations]
        db.session.remove()

    barrier = threading.Barrier(2)

    def select_default(location_id):
        with postgres_app.app_context():
            barrier.wait(timeout=10)
            set_default_business_location(
                business_id=business_id,
                location_id=location_id,
            )
            db.session.commit()

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(select_default, location_ids[1]),
                executor.submit(select_default, location_ids[2]),
            ]
            for future in futures:
                future.result(timeout=30)

        with postgres_app.app_context():
            defaults = db.session.scalars(
                select(BusinessLocation).where(
                    BusinessLocation.business_id == business_id,
                    BusinessLocation.status == "active",
                    BusinessLocation.is_default.is_(True),
                )
            ).all()
            assert len(defaults) == 1
    finally:
        with postgres_app.app_context():
            db.session.execute(delete(Business).where(Business.id == business_id))
            db.session.commit()


def test_stale_location_update_is_rejected_by_version_column(postgres_app):
    suffix = uuid.uuid4().hex
    with postgres_app.app_context():
        business = Business(name="Versioned", slug=f"versioned-{suffix}")
        location = BusinessLocation(
            business=business,
            slug="main",
            name="Main",
            timezone="UTC",
        )
        db.session.add(location)
        db.session.commit()
        location_id = location.id
        business_id = business.id

        first_session = Session(db.engine)
        second_session = Session(db.engine)
        try:
            first_copy = first_session.get(BusinessLocation, location_id)
            second_copy = second_session.get(BusinessLocation, location_id)
            first_copy.name = "Current value"
            first_session.commit()
            second_copy.name = "Stale value"
            with pytest.raises(StaleDataError):
                second_session.commit()
            second_session.rollback()
        finally:
            first_session.close()
            second_session.close()

        db.session.execute(delete(Business).where(Business.id == business_id))
        db.session.commit()


def _create_cross_business_location_context():
    suffix = uuid.uuid4().hex
    business_a = Business(name="Tenant A", slug=f"tenant-a-{suffix}")
    business_b = Business(name="Tenant B", slug=f"tenant-b-{suffix}")
    user_a = User(
        business=business_a,
        first_name="Tenant",
        last_name="User",
        email=f"tenant-{suffix}@example.test",
        password_hash="test-hash",
        role="staff",
    )
    staff_a = Staff(
        business=business_a,
        user=user_a,
        first_name="Tenant",
        last_name="Staff",
    )
    service_a = Service(
        business=business_a,
        name="Consultation",
        slug=f"consultation-{suffix}",
        duration_minutes=30,
        price=10,
        currency="CAD",
    )
    location_b = BusinessLocation(
        business=business_b,
        slug="main",
        name="Main",
        timezone="UTC",
        is_default=True,
    )
    staff_a.services.append(service_a)
    db.session.add_all([business_a, business_b, user_a, staff_a, service_a, location_b])
    db.session.flush()
    return business_a, user_a, staff_a, service_a, location_b


def test_postgresql_composite_location_foreign_keys_reject_cross_business_rows(
    postgres_app,
):
    with postgres_app.app_context():
        business_a, user_a, staff_a, _, location_b = (
            _create_cross_business_location_context()
        )
        try:
            with pytest.raises(IntegrityError), db.session.begin_nested():
                db.session.execute(
                    insert(UserLocationAccess.__table__).values(
                        business_id=business_a.id,
                        user_id=user_a.id,
                        location_id=location_b.id,
                        is_active=True,
                        created_at=datetime.now(UTC),
                        updated_at=datetime.now(UTC),
                    )
                )

            with pytest.raises(IntegrityError), db.session.begin_nested():
                db.session.execute(
                    insert(StaffLocation.__table__).values(
                        business_id=business_a.id,
                        staff_id=staff_a.id,
                        location_id=location_b.id,
                        is_active=True,
                        created_at=datetime.now(UTC),
                        updated_at=datetime.now(UTC),
                    )
                )
        finally:
            db.session.rollback()


def test_postgresql_appointment_location_foreign_key_rejects_cross_business(
    postgres_app,
):
    with postgres_app.app_context():
        business_a, _, staff_a, service_a, location_b = (
            _create_cross_business_location_context()
        )
        start = datetime(2026, 3, 1, 13, tzinfo=UTC)
        end = start.replace(minute=30)
        now = datetime.now(UTC)
        try:
            with pytest.raises(IntegrityError), db.session.begin_nested():
                db.session.execute(
                    insert(Appointment.__table__).values(
                        id=str(uuid.uuid4()),
                        business_id=business_a.id,
                        customer_id=None,
                        service_id=service_a.id,
                        staff_id=staff_a.id,
                        location_id=location_b.id,
                        conversation_id=None,
                        appointment_number=f"APT-{uuid.uuid4().hex}",
                        customer_name_snapshot="Guest",
                        customer_email_snapshot=None,
                        customer_phone_snapshot=None,
                        service_name_snapshot=service_a.name,
                        service_price_snapshot=service_a.price,
                        currency=service_a.currency,
                        duration_minutes_snapshot=service_a.duration_minutes,
                        buffer_before_minutes_snapshot=0,
                        buffer_after_minutes_snapshot=0,
                        requires_staff_snapshot=True,
                        staff_name_snapshot=staff_a.display_name,
                        start_at=start,
                        end_at=end,
                        buffered_start_at=start,
                        buffered_end_at=end,
                        status="pending",
                        booking_source="dashboard",
                        customer_notes=None,
                        internal_notes=None,
                        cancellation_reason=None,
                        cancelled_at=None,
                        confirmed_at=None,
                        completed_at=None,
                        created_at=now,
                        updated_at=now,
                    )
                )
        finally:
            db.session.rollback()


def test_postgresql_rejects_duplicate_active_default_location(postgres_app):
    with postgres_app.app_context():
        suffix = uuid.uuid4().hex
        business = Business(name="Default test", slug=f"default-{suffix}")
        first = BusinessLocation(
            business=business,
            slug="main",
            name="Main",
            timezone="UTC",
            is_default=True,
        )
        db.session.add(first)
        db.session.flush()
        now = datetime.now(UTC)

        try:
            with pytest.raises(IntegrityError), db.session.begin_nested():
                db.session.execute(
                    insert(BusinessLocation.__table__).values(
                        id=str(uuid.uuid4()),
                        business_id=business.id,
                        slug="second",
                        name="Second",
                        timezone="UTC",
                        status="active",
                        is_default=True,
                        version=1,
                        created_at=now,
                        updated_at=now,
                    )
                )
        finally:
            db.session.rollback()


def test_postgresql_slug_check_rejects_noncanonical_direct_insert(postgres_app):
    with postgres_app.app_context():
        suffix = uuid.uuid4().hex
        business = Business(name="Slug test", slug=f"slug-{suffix}")
        db.session.add(business)
        db.session.flush()
        now = datetime.now(UTC)

        try:
            with pytest.raises(IntegrityError), db.session.begin_nested():
                db.session.execute(
                    insert(BusinessLocation.__table__).values(
                        id=str(uuid.uuid4()),
                        business_id=business.id,
                        slug="bad--slug",
                        name="Invalid",
                        timezone="UTC",
                        status="active",
                        is_default=False,
                        version=1,
                        created_at=now,
                        updated_at=now,
                    )
                )
        finally:
            db.session.rollback()


@pytest.mark.parametrize("reference_type", ["user_access", "staff_location"])
def test_postgresql_location_integrity_downgrade_refuses_referenced_rows(
    postgres_app,
    reference_type,
):
    suffix = uuid.uuid4().hex
    with postgres_app.app_context():
        business = Business(name="Downgrade test", slug=f"downgrade-{suffix}")
        user = User(
            business=business,
            first_name="Test",
            last_name="User",
            email=f"downgrade-{suffix}@example.test",
            password_hash="test-hash",
            role="staff",
        )
        staff = Staff(
            business=business,
            user=user,
            first_name="Test",
            last_name="Staff",
        )
        location = BusinessLocation(
            business=business,
            slug="main",
            name="Main",
            timezone="UTC",
        )
        db.session.add_all([business, user, staff, location])
        db.session.flush()
        business_id = business.id
        location_id = location.id

        if reference_type == "user_access":
            db.session.add(
                UserLocationAccess(
                    business_id=business_id,
                    user_id=user.id,
                    location_id=location_id,
                )
            )
        else:
            db.session.add(
                StaffLocation(
                    business_id=business_id,
                    staff_id=staff.id,
                    location_id=location_id,
                )
            )
        db.session.commit()
        db.session.remove()

    try:
        with postgres_app.app_context():
            migrate = postgres_app.extensions["migrate"].migrate
            config = migrate.get_config()
            with pytest.raises(
                RuntimeError,
                match=(
                    "Refusing downgrade while location access or staff assignments exist"
                ),
            ):
                alembic_command.downgrade(config, "d5c7a19e4f32")

        with postgres_app.app_context():
            with db.engine.connect() as connection:
                revision = connection.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar_one()
                assert revision == "f4b3c9d2a617"

                if reference_type == "user_access":
                    assert (
                        connection.execute(
                            text(
                                """
                            SELECT count(*)
                            FROM user_location_access
                            WHERE business_id = :business_id
                            """
                            ),
                            {"business_id": business_id},
                        ).scalar_one()
                        == 1
                    )
                    assert (
                        connection.execute(
                            text(
                                """
                            SELECT count(*)
                            FROM staff_locations
                            WHERE business_id = :business_id
                            """
                            ),
                            {"business_id": business_id},
                        ).scalar_one()
                        == 0
                    )
                else:
                    assert (
                        connection.execute(
                            text(
                                """
                            SELECT count(*)
                            FROM staff_locations
                            WHERE business_id = :business_id
                            """
                            ),
                            {"business_id": business_id},
                        ).scalar_one()
                        == 1
                    )
                    assert (
                        connection.execute(
                            text(
                                """
                            SELECT count(*)
                            FROM user_location_access
                            WHERE business_id = :business_id
                            """
                            ),
                            {"business_id": business_id},
                        ).scalar_one()
                        == 0
                    )

                constraints = {
                    row.conname: row
                    for row in connection.execute(
                        text(
                            """
                            SELECT conname, contype, confdeltype
                            FROM pg_constraint
                            WHERE conname IN (
                                'fk_user_location_access_location',
                                'fk_staff_locations_location',
                                'ck_business_locations_slug_canonical',
                                'ck_business_locations_slug_lower_trimmed'
                            )
                            """
                        )
                    )
                }
                assert (
                    constraints["fk_user_location_access_location"].confdeltype == "r"
                )
                assert constraints["fk_staff_locations_location"].confdeltype == "r"
                assert (
                    constraints["ck_business_locations_slug_canonical"].contype == "c"
                )
                assert (
                    constraints["ck_business_locations_slug_lower_trimmed"].contype
                    == "c"
                )
    finally:
        with postgres_app.app_context():
            db.session.remove()
            with db.engine.begin() as connection:
                connection.execute(
                    delete(UserLocationAccess.__table__).where(
                        UserLocationAccess.business_id == business_id
                    )
                )
                connection.execute(
                    delete(StaffLocation.__table__).where(
                        StaffLocation.business_id == business_id
                    )
                )
                connection.execute(
                    delete(Business.__table__).where(Business.id == business_id)
                )

            with db.engine.connect() as connection:
                remaining = connection.execute(
                    text(
                        """
                        SELECT
                            EXISTS (
                                SELECT 1 FROM businesses WHERE id = :business_id
                            )
                            OR EXISTS (
                                SELECT 1 FROM user_location_access
                                WHERE business_id = :business_id
                            )
                            OR EXISTS (
                                SELECT 1 FROM staff_locations
                                WHERE business_id = :business_id
                            )
                            OR EXISTS (
                                SELECT 1 FROM business_locations
                                WHERE id = :location_id
                            )
                        """
                    ),
                    {
                        "business_id": business_id,
                        "location_id": location_id,
                    },
                ).scalar_one()
                assert not remaining


def test_postgresql_location_delete_is_restricted_by_assignments(postgres_app):
    with postgres_app.app_context():
        suffix = uuid.uuid4().hex
        business = Business(name="Delete test", slug=f"delete-{suffix}")
        user = User(
            business=business,
            first_name="Test",
            last_name="User",
            email=f"delete-{suffix}@example.test",
            password_hash="test-hash",
            role="staff",
        )
        staff = Staff(
            business=business,
            user=user,
            first_name="Test",
            last_name="Staff",
        )
        location = BusinessLocation(
            business=business,
            slug="main",
            name="Main",
            timezone="UTC",
        )
        db.session.add_all([business, user, staff, location])
        db.session.flush()
        db.session.add_all(
            [
                UserLocationAccess(
                    business_id=business.id,
                    user_id=user.id,
                    location_id=location.id,
                ),
                StaffLocation(
                    business_id=business.id,
                    staff_id=staff.id,
                    location_id=location.id,
                ),
            ]
        )
        db.session.flush()

        try:
            with pytest.raises(IntegrityError), db.session.begin_nested():
                db.session.execute(
                    delete(BusinessLocation.__table__).where(
                        BusinessLocation.id == location.id
                    )
                )
        finally:
            db.session.rollback()


def test_postgresql_location_access_audit_events_prevent_downgrade(postgres_app):
    with postgres_app.app_context():
        suffix = uuid.uuid4().hex
        business = Business(name="Audit test", slug=f"audit-{suffix}")
        actor = User(
            business=business,
            first_name="Audit",
            last_name="Actor",
            email=f"audit-actor-{suffix}@example.test",
            password_hash="test-hash",
            role="owner",
        )
        subject = User(
            business=business,
            first_name="Audit",
            last_name="Subject",
            email=f"audit-subject-{suffix}@example.test",
            password_hash="test-hash",
            role="staff",
        )
        location = BusinessLocation(
            business=business,
            slug="main",
            name="Main",
            timezone="UTC",
        )
        db.session.add_all([actor, subject, location])
        db.session.flush()
        db.session.add(
            LocationAccessEvent(
                business_id=business.id,
                location_id=location.id,
                subject_user_id=subject.id,
                actor_user_id=actor.id,
                action="granted",
            )
        )
        db.session.commit()
        business_id = business.id

    try:
        with postgres_app.app_context():
            db.session.remove()
            config = postgres_app.extensions["migrate"].migrate.get_config()
            with pytest.raises(
                RuntimeError,
                match="Refusing downgrade while location access audit events exist",
            ):
                alembic_command.downgrade(config, "e7f2c51a9b34")

            db.session.remove()
            with db.engine.connect() as connection:
                revision = connection.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar_one()
                event_count = connection.execute(
                    text(
                        """
                        SELECT count(*)
                        FROM location_access_events
                        WHERE business_id = :business_id
                        """
                    ),
                    {"business_id": business_id},
                ).scalar_one()
            assert revision == "f4b3c9d2a617"
            assert event_count == 1
    finally:
        with postgres_app.app_context():
            db.session.remove()
            with db.engine.begin() as connection:
                has_event_table = connection.execute(
                    text(
                        """
                        SELECT EXISTS (
                            SELECT 1
                            FROM information_schema.tables
                            WHERE table_schema = 'public'
                              AND table_name = 'location_access_events'
                        )
                        """
                    )
                ).scalar_one()
                if has_event_table:
                    _delete_test_audit_events(connection, business_id)
                connection.execute(
                    text("DELETE FROM businesses WHERE id = :business_id"),
                    {"business_id": business_id},
                )


def _create_location_access_concurrency_case(postgres_app):
    suffix = uuid.uuid4().hex
    with postgres_app.app_context():
        business = Business(
            name="Access concurrency",
            slug=f"access-concurrency-{suffix}",
        )
        owner = User(
            business=business,
            first_name="Access",
            last_name="Owner",
            email=f"access-owner-{suffix}@example.test",
            password_hash="test-hash",
            role="owner",
        )
        subject = User(
            business=business,
            first_name="Access",
            last_name="Subject",
            email=f"access-subject-{suffix}@example.test",
            password_hash="test-hash",
            role="staff",
        )
        location = BusinessLocation(
            business=business,
            slug="main",
            name="Main",
            timezone="UTC",
        )
        db.session.add_all([owner, subject, location])
        db.session.commit()
        return business.id, owner.id, subject.id, location.id


def _delete_test_audit_events(connection, business_id):
    url = connection.engine.url
    if url.host != "127.0.0.1" or url.port != 55432:
        raise RuntimeError("Refusing audit cleanup outside the isolated test server.")
    database, schema = connection.execute(
        text("SELECT current_database(), current_schema()")
    ).one()
    if database != "vendora_ci_test" or schema != "public":
        raise RuntimeError("Refusing audit cleanup outside the isolated test database.")
    uuid.UUID(business_id)
    slug = connection.execute(
        select(Business.slug).where(Business.id == business_id)
    ).scalar_one()
    if not slug.startswith(("audit-", "access-concurrency-")):
        raise RuntimeError("Refusing audit cleanup for a non-test business.")
    connection.execute(
        text("LOCK TABLE location_access_events IN ACCESS EXCLUSIVE MODE")
    )
    connection.execute(
        text(
            "ALTER TABLE location_access_events DISABLE TRIGGER location_access_events_immutable"
        )
    )
    connection.execute(
        delete(LocationAccessEvent.__table__).where(
            LocationAccessEvent.business_id == business_id
        )
    )
    connection.execute(
        text(
            "ALTER TABLE location_access_events ENABLE TRIGGER location_access_events_immutable"
        )
    )


def _cleanup_location_access_concurrency_case(postgres_app, business_id):
    with postgres_app.app_context():
        db.session.remove()
        with db.engine.begin() as connection:
            _delete_test_audit_events(connection, business_id)
            connection.execute(
                delete(UserLocationAccess.__table__).where(
                    UserLocationAccess.business_id == business_id
                )
            )
            connection.execute(delete(Business).where(Business.id == business_id))

        with db.engine.connect() as connection:
            assert (
                connection.execute(
                    select(Business.id).where(Business.id == business_id)
                ).first()
                is None
            )
            assert (
                connection.execute(
                    select(LocationAccessEvent.id).where(
                        LocationAccessEvent.business_id == business_id
                    )
                ).first()
                is None
            )
            assert (
                connection.execute(
                    select(UserLocationAccess.user_id).where(
                        UserLocationAccess.business_id == business_id
                    )
                ).first()
                is None
            )


@pytest.mark.parametrize(
    ("filename", "expected_error"),
    [
        (
            "d5c7a19e4f32_business_core_models.py",
            "Refusing downgrade because business capability or location data",
        ),
        (
            "e7f2c51a9b34_location_integrity.py",
            "Refusing downgrade while location access or staff assignments exist",
        ),
    ],
)
def test_foundation_downgrade_waits_for_inflight_writer(
    postgres_app, filename, expected_error
):
    migration_path = Path(__file__).parents[1] / "migrations" / "versions" / filename
    spec = importlib.util.spec_from_file_location(
        "foundation_downgrade_test", migration_path
    )
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    business_id = str(uuid.uuid4())
    suffix = uuid.uuid4().hex
    worker_pid = []
    started = threading.Event()

    try:
        with postgres_app.app_context():
            engine = db.engine
            with engine.connect() as connection:
                _assert_d5_guard_has_no_preexisting_data(connection)
            if filename.startswith("d5"):
                db.session.add(
                    Business(
                        id=business_id,
                        name="Downgrade concurrency",
                        slug=f"d5-concurrency-{suffix}",
                        description="Must not be discarded",
                    )
                )
            else:
                business = Business(
                    id=business_id,
                    name="Downgrade concurrency",
                    slug=f"integrity-concurrency-{suffix}",
                )
                user = User(
                    business=business,
                    first_name="Test",
                    last_name="User",
                    email=f"integrity-concurrency-{suffix}@example.test",
                    password_hash="test-hash",
                    role="staff",
                )
                location = BusinessLocation(
                    business=business, slug="main", name="Main", timezone="UTC"
                )
                db.session.add_all([user, location])
                db.session.commit()
                db.session.add(
                    UserLocationAccess(
                        business_id=business_id,
                        user_id=user.id,
                        location_id=location.id,
                    )
                )
            db.session.flush()
            writer_pid = db.session.scalar(text("SELECT pg_backend_pid()"))

            def downgrade():
                with engine.connect() as connection:
                    transaction = connection.begin()
                    try:
                        connection.execute(text("SET LOCAL lock_timeout = '15s'"))
                        worker_pid.append(
                            connection.scalar(text("SELECT pg_backend_pid()"))
                        )
                        started.set()
                        with Operations.context(MigrationContext.configure(connection)):
                            migration.downgrade()
                    except RuntimeError as error:
                        return str(error)
                    finally:
                        transaction.rollback()
                return "downgrade unexpectedly succeeded"

            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(downgrade)
                try:
                    assert started.wait(10)
                    deadline = time.monotonic() + 10
                    blocked = False
                    with engine.connect() as observer:
                        while time.monotonic() < deadline:
                            blockers = observer.scalar(
                                text("SELECT pg_blocking_pids(:pid)"),
                                {"pid": worker_pid[0]},
                            )
                            if writer_pid in blockers:
                                blocked = True
                                break
                            time.sleep(0.05)
                    assert blocked, "Downgrade did not wait for the in-flight writer."
                    db.session.commit()
                finally:
                    db.session.rollback()
                assert expected_error in future.result(timeout=30)

            with engine.connect() as connection:
                if filename.startswith("d5"):
                    assert (
                        connection.scalar(
                            select(Business.description).where(
                                Business.id == business_id
                            )
                        )
                        == "Must not be discarded"
                    )
                else:
                    assert connection.scalar(
                        select(UserLocationAccess.user_id).where(
                            UserLocationAccess.business_id == business_id
                        )
                    )
    finally:
        with postgres_app.app_context():
            db.session.remove()
            with db.engine.begin() as connection:
                connection.execute(
                    delete(UserLocationAccess.__table__).where(
                        UserLocationAccess.business_id == business_id
                    )
                )
                connection.execute(
                    delete(Business.__table__).where(Business.id == business_id)
                )
            with db.engine.connect() as connection:
                assert (
                    connection.scalar(
                        select(Business.id).where(Business.id == business_id)
                    )
                    is None
                )


@pytest.mark.parametrize(
    "filename",
    [
        "d5c7a19e4f32_business_core_models.py",
        "e7f2c51a9b34_location_integrity.py",
    ],
)
def test_foundation_downgrade_rejects_repeatable_read(postgres_app, filename):
    migration_path = Path(__file__).parents[1] / "migrations" / "versions" / filename
    spec = importlib.util.spec_from_file_location(
        "foundation_isolation_test", migration_path
    )
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with postgres_app.app_context(), db.engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
            with Operations.context(MigrationContext.configure(connection)):
                with pytest.raises(RuntimeError, match="requires READ COMMITTED"):
                    migration.downgrade()
        finally:
            transaction.rollback()


@pytest.mark.parametrize(
    "filename",
    [
        "f4b3c9d2a617_location_access_event_immutability.py",
        "c37ab8e1d602_location_access_events.py",
    ],
)
def test_audit_downgrade_waits_for_inflight_insert_and_refuses(postgres_app, filename):
    business_id, owner_id, subject_id, location_id = (
        _create_location_access_concurrency_case(postgres_app)
    )
    migration_path = Path(__file__).parents[1] / "migrations" / "versions" / filename
    spec = importlib.util.spec_from_file_location(
        "audit_downgrade_test", migration_path
    )
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    started = threading.Event()
    worker_pid = []

    try:
        with postgres_app.app_context():
            engine = db.engine
            context = load_business_context(owner_id)
            grant_user_location_access(context, subject_id, location_id)
            writer_pid = db.session.scalar(text("SELECT pg_backend_pid()"))

            def downgrade():
                with engine.connect() as connection:
                    transaction = connection.begin()
                    try:
                        connection.execute(text("SET LOCAL lock_timeout = '15s'"))
                        worker_pid.append(
                            connection.scalar(text("SELECT pg_backend_pid()"))
                        )
                        started.set()
                        with Operations.context(MigrationContext.configure(connection)):
                            migration.downgrade()
                    except RuntimeError as error:
                        return str(error)
                    finally:
                        transaction.rollback()
                return "downgrade unexpectedly succeeded"

            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(downgrade)
                commit_writer = False
                try:
                    assert started.wait(10)
                    deadline = time.monotonic() + 10
                    blocked = False
                    with engine.connect() as observer:
                        while time.monotonic() < deadline:
                            blockers = observer.scalar(
                                text("SELECT pg_blocking_pids(:pid)"),
                                {"pid": worker_pid[0]},
                            )
                            if writer_pid in blockers:
                                blocked = True
                                break
                            time.sleep(0.05)
                    assert blocked, "Downgrade did not wait for the in-flight writer."
                    commit_writer = True
                finally:
                    if commit_writer:
                        db.session.commit()
                    else:
                        db.session.rollback()
                assert (
                    "Refusing downgrade while location access audit events exist"
                    in (future.result(timeout=30))
                )

            assert (
                db.session.scalar(
                    select(LocationAccessEvent.action).where(
                        LocationAccessEvent.business_id == business_id
                    )
                )
                == "granted"
            )
            assert (
                db.session.scalar(
                    text(
                        "SELECT tgenabled FROM pg_trigger "
                        "WHERE tgrelid = 'public.location_access_events'::regclass "
                        "AND tgname = 'location_access_events_immutable'"
                    )
                )
                == "O"
            )
            db.session.rollback()
    finally:
        _cleanup_location_access_concurrency_case(postgres_app, business_id)


@pytest.mark.parametrize(
    "filename",
    [
        "f4b3c9d2a617_location_access_event_immutability.py",
        "c37ab8e1d602_location_access_events.py",
    ],
)
def test_audit_downgrade_rejects_repeatable_read(postgres_app, filename):
    migration_path = Path(__file__).parents[1] / "migrations" / "versions" / filename
    spec = importlib.util.spec_from_file_location(
        "audit_isolation_test", migration_path
    )
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with postgres_app.app_context(), db.engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
            with Operations.context(MigrationContext.configure(connection)):
                with pytest.raises(RuntimeError, match="requires READ COMMITTED"):
                    migration.downgrade()
        finally:
            transaction.rollback()


def _location_access_state_and_events(
    postgres_app,
    business_id,
    subject_user_id,
    location_id,
):
    with postgres_app.app_context():
        session = Session(db.engine)
        try:
            access_states = session.scalars(
                select(UserLocationAccess.is_active).where(
                    UserLocationAccess.business_id == business_id,
                    UserLocationAccess.user_id == subject_user_id,
                    UserLocationAccess.location_id == location_id,
                )
            ).all()
            actions = session.scalars(
                select(LocationAccessEvent.action).where(
                    LocationAccessEvent.business_id == business_id,
                    LocationAccessEvent.subject_user_id == subject_user_id,
                    LocationAccessEvent.location_id == location_id,
                )
            ).all()
        finally:
            session.close()
    return access_states, actions


def test_location_audit_events_reject_orm_and_direct_sql_mutations(postgres_app):
    business_id, owner_id, subject_id, location_id = (
        _create_location_access_concurrency_case(postgres_app)
    )
    try:
        with postgres_app.app_context():
            context = load_business_context(owner_id)
            grant_user_location_access(context, subject_id, location_id)
            db.session.commit()
            event = db.session.scalar(
                select(LocationAccessEvent).where(
                    LocationAccessEvent.business_id == business_id
                )
            )
            with pytest.raises(ValueError, match="append-only"):
                event.action = "revoked"
                db.session.flush()
            db.session.rollback()
            event = db.session.scalar(
                select(LocationAccessEvent).where(
                    LocationAccessEvent.business_id == business_id
                )
            )
            with pytest.raises(ValueError, match="append-only"):
                db.session.delete(event)
                db.session.flush()
            db.session.rollback()
            for statement in (
                "UPDATE location_access_events SET action = 'revoked' WHERE business_id = :business_id",
                "DELETE FROM location_access_events WHERE business_id = :business_id",
                "TRUNCATE location_access_events",
            ):
                with pytest.raises(DBAPIError, match="append-only"):
                    db.session.execute(text(statement), {"business_id": business_id})
                db.session.rollback()
            assert (
                db.session.scalar(
                    select(LocationAccessEvent.action).where(
                        LocationAccessEvent.business_id == business_id
                    )
                )
                == "granted"
            )
    finally:
        _cleanup_location_access_concurrency_case(postgres_app, business_id)


@pytest.mark.parametrize("first", ["grant", "deactivate"])
def test_location_grant_and_deactivation_are_serialized(postgres_app, first):
    business_id, owner_id, subject_id, location_id = (
        _create_location_access_concurrency_case(postgres_app)
    )
    locked = threading.Event()
    release = threading.Event()
    started = threading.Event()
    pids = {}

    def run(action, *, hold):
        with postgres_app.app_context():
            context = load_business_context(owner_id)
            pids[action] = db.session.scalar(text("SELECT pg_backend_pid()"))
            if not hold:
                started.set()
            try:
                if action == "grant":
                    grant_user_location_access(context, subject_id, location_id)
                else:
                    deactivate_location_for_context(context, location_id)
                if hold:
                    locked.set()
                    if not release.wait(15):
                        raise TimeoutError("Timed out waiting to release transaction.")
                db.session.commit()
                return "committed"
            except AuthorizationResourceNotFound:
                db.session.rollback()
                return "not-found"
            finally:
                db.session.remove()

    second = "deactivate" if first == "grant" else "grant"
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            leading = executor.submit(run, first, hold=True)
            try:
                assert locked.wait(15)
                trailing = executor.submit(run, second, hold=False)
                assert started.wait(15)
                deadline = time.monotonic() + 10
                blocked = False
                with postgres_app.app_context(), db.engine.connect() as connection:
                    while time.monotonic() < deadline:
                        blockers = connection.scalar(
                            text("SELECT pg_blocking_pids(:pid)"),
                            {"pid": pids[second]},
                        )
                        if pids[first] in blockers:
                            blocked = True
                            break
                        time.sleep(0.05)
                assert blocked, "The competing transaction did not wait for the lock."
            finally:
                release.set()
            assert leading.result(timeout=30) == "committed"
            assert trailing.result(timeout=30) == (
                "committed" if first == "grant" else "not-found"
            )
        with postgres_app.app_context():
            location = db.session.get(BusinessLocation, location_id)
            assert location.status == "inactive"
        states, actions = _location_access_state_and_events(
            postgres_app, business_id, subject_id, location_id
        )
        assert states == ([True] if first == "grant" else [])
        assert actions == (["granted"] if first == "grant" else [])
    finally:
        release.set()
        _cleanup_location_access_concurrency_case(postgres_app, business_id)


def _run_location_access_operation(
    postgres_app,
    barrier,
    owner_id,
    subject_user_id,
    location_id,
    action,
):
    with postgres_app.app_context():
        backend_pid = db.session.scalar(text("SELECT pg_backend_pid()"))
        barrier.wait(timeout=10)
        context = load_business_context(owner_id)
        operation = (
            grant_user_location_access
            if action == "grant"
            else revoke_user_location_access
        )
        changed = operation(context, subject_user_id, location_id)
        db.session.commit()
        return backend_pid, changed


def test_concurrent_location_access_first_grants_are_idempotent(postgres_app):
    business_id, owner_id, subject_user_id, location_id = (
        _create_location_access_concurrency_case(postgres_app)
    )
    barrier = threading.Barrier(2)
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(
                    _run_location_access_operation,
                    postgres_app,
                    barrier,
                    owner_id,
                    subject_user_id,
                    location_id,
                    "grant",
                )
                for _ in range(2)
            ]
            results = [future.result(timeout=30) for future in futures]

        assert len({backend_pid for backend_pid, _ in results}) == 2
        assert sorted(changed for _, changed in results) == [False, True]
        access_states, actions = _location_access_state_and_events(
            postgres_app,
            business_id,
            subject_user_id,
            location_id,
        )
        assert access_states == [True]
        assert actions == ["granted"]
    finally:
        _cleanup_location_access_concurrency_case(postgres_app, business_id)


def test_concurrent_location_access_grant_and_revoke_are_serialized(postgres_app):
    business_id, owner_id, subject_user_id, location_id = (
        _create_location_access_concurrency_case(postgres_app)
    )
    try:
        with postgres_app.app_context():
            owner_context = load_business_context(owner_id)
            assert grant_user_location_access(
                owner_context,
                subject_user_id,
                location_id,
            )
            db.session.commit()

        barrier = threading.Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = {
                action: executor.submit(
                    _run_location_access_operation,
                    postgres_app,
                    barrier,
                    owner_id,
                    subject_user_id,
                    location_id,
                    action,
                )
                for action in ("grant", "revoke")
            }
            results = {
                action: future.result(timeout=30) for action, future in futures.items()
            }

        assert len({result[0] for result in results.values()}) == 2
        assert results["revoke"][1] is True
        access_states, actions = _location_access_state_and_events(
            postgres_app,
            business_id,
            subject_user_id,
            location_id,
        )
        assert len(access_states) == 1
        assert actions.count("revoked") == 1
        if access_states[0]:
            assert results["grant"][1] is True
            assert actions.count("granted") == 2
        else:
            assert results["grant"][1] is False
            assert actions.count("granted") == 1
    finally:
        _cleanup_location_access_concurrency_case(postgres_app, business_id)


def test_stale_location_access_state_is_refreshed_before_grant(postgres_app):
    business_id, owner_id, subject_user_id, location_id = (
        _create_location_access_concurrency_case(postgres_app)
    )
    try:
        with postgres_app.app_context():
            owner_context = load_business_context(owner_id)
            assert grant_user_location_access(
                owner_context,
                subject_user_id,
                location_id,
            )
            db.session.commit()

        with postgres_app.app_context():
            owner_context = load_business_context(owner_id)
            first_backend_pid = db.session.scalar(text("SELECT pg_backend_pid()"))
            cached_access = db.session.scalar(
                select(UserLocationAccess).where(
                    UserLocationAccess.business_id == business_id,
                    UserLocationAccess.user_id == subject_user_id,
                    UserLocationAccess.location_id == location_id,
                )
            )
            assert cached_access is not None and cached_access.is_active

            with ThreadPoolExecutor(max_workers=1) as executor:
                revoke_result = executor.submit(
                    _run_location_access_operation,
                    postgres_app,
                    threading.Barrier(1),
                    owner_id,
                    subject_user_id,
                    location_id,
                    "revoke",
                ).result(timeout=30)

            assert revoke_result[0] != first_backend_pid
            assert revoke_result[1] is True
            assert cached_access.is_active
            assert grant_user_location_access(
                owner_context,
                subject_user_id,
                location_id,
            )
            db.session.commit()

        access_states, actions = _location_access_state_and_events(
            postgres_app,
            business_id,
            subject_user_id,
            location_id,
        )
        assert access_states == [True]
        assert actions.count("granted") == 2
        assert actions.count("revoked") == 1
    finally:
        _cleanup_location_access_concurrency_case(postgres_app, business_id)


def test_location_access_and_audit_event_roll_back_together(postgres_app):
    business_id, owner_id, subject_user_id, location_id = (
        _create_location_access_concurrency_case(postgres_app)
    )
    try:
        with postgres_app.app_context():
            owner_context = load_business_context(owner_id)
            assert grant_user_location_access(
                owner_context,
                subject_user_id,
                location_id,
            )
            db.session.rollback()
            db.session.remove()

        access_states, actions = _location_access_state_and_events(
            postgres_app,
            business_id,
            subject_user_id,
            location_id,
        )
        assert access_states == []
        assert actions == []
    finally:
        _cleanup_location_access_concurrency_case(postgres_app, business_id)
