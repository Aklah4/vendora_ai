import threading
import time as clock
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import time

import pytest
from sqlalchemy import delete, event, select, text

from app import create_app
from sqlalchemy.orm import Session

from app.core.models import (
    Business,
    BusinessCapability,
    BusinessHours,
    BusinessLocation,
    User,
)
from app.core.services.business_locations import (
    BusinessLocationVersionConflictError,
    update_location_for_context,
)
from app.core.services.tenant_queries import BusinessContext
from app.core.services.business_management import (
    BusinessCapabilityUnavailable,
    get_business_settings,
    require_enabled_capability,
    update_business_settings,
)
from app.extensions import db

pytestmark = pytest.mark.postgresql


class PostgreSQLBusinessManagementConfig:
    APP_ENV = "testing"
    TESTING = True
    SECRET_KEY = "postgres-business-management-test-secret"
    JWT_SECRET_KEY = "postgres-business-management-test-jwt-secret"
    REDIS_URL = None
    RATELIMIT_STORAGE_URI = "memory://"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    CORS_ORIGINS = ()


@pytest.fixture
def postgres_app(postgresql_test_url):
    PostgreSQLBusinessManagementConfig.SQLALCHEMY_DATABASE_URI = postgresql_test_url
    app = create_app(PostgreSQLBusinessManagementConfig)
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
        yield app
        db.session.remove()


@pytest.fixture
def location_context(postgres_app):
    business_id = str(uuid.uuid4())
    user_id = str(uuid.uuid4())
    location_id = str(uuid.uuid4())
    suffix = uuid.uuid4().hex[:12]

    with postgres_app.app_context():
        business = Business(
            id=business_id,
            name="Concurrency test business",
            slug=f"mgmt-test-{suffix}",
        )
        user = User(
            id=user_id,
            business_id=business_id,
            first_name="Concurrency",
            last_name="Owner",
            email=f"mgmt-test-{suffix}@example.test",
            password_hash="test-hash",
            role="owner",
            status="active",
        )
        location = BusinessLocation(
            id=location_id,
            business_id=business_id,
            slug="primary",
            name="Primary",
            timezone="UTC",
        )
        db.session.add_all([business, user, location])
        db.session.commit()

    yield (
        BusinessContext(
            user_id=user_id,
            business_id=business_id,
            role="owner",
        ),
        location_id,
    )

    with postgres_app.app_context():
        db.session.rollback()
        db.session.execute(delete(Business).where(Business.id == business_id))
        db.session.commit()


def test_concurrent_location_updates_atomically_reject_stale_if_match(
    postgres_app,
    location_context,
):
    context, location_id = location_context
    barrier = threading.Barrier(2)
    connection_lock = threading.Lock()
    worker_connections = []

    def update_candidate(name):
        with postgres_app.app_context():
            session = db.session()
            connection = session.connection()
            with connection_lock:
                worker_connections.append(connection)
            barrier.wait(timeout=15)
            try:
                location = update_location_for_context(
                    context,
                    location_id,
                    {"name": name},
                    expected_version=1,
                )
                session.commit()
                return "updated", location.version
            except BusinessLocationVersionConflictError:
                session.rollback()
                return "stale", None
            except Exception:
                session.rollback()
                raise

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(update_candidate, "Candidate one"),
            executor.submit(update_candidate, "Candidate two"),
        ]
        results = [future.result(timeout=30) for future in futures]

    assert len(worker_connections) == 2
    assert worker_connections[0] is not worker_connections[1]
    assert sorted(result[0] for result in results) == ["stale", "updated"]
    assert next(version for result, version in results if result == "updated") == 2

    with postgres_app.app_context():
        persisted = db.session.scalar(
            select(BusinessLocation).where(BusinessLocation.id == location_id)
        )
        assert persisted.version == 2
        assert persisted.name in {"Candidate one", "Candidate two"}


def test_capability_guard_refreshes_state_changed_by_another_session(
    postgres_app, location_context
):
    context, _ = location_context
    with postgres_app.app_context():
        capability = BusinessCapability(
            business_id=context.business_id,
            capability_key="products",
            state="enabled",
        )
        db.session.add(capability)
        db.session.commit()
        cached = db.session.scalar(
            select(BusinessCapability).where(
                BusinessCapability.business_id == context.business_id,
                BusinessCapability.capability_key == "products",
            )
        )
        assert cached.state == "enabled"
        with Session(db.engine) as other:
            row = other.get(BusinessCapability, (context.business_id, "products"))
            row.state = "disabled"
            other.commit()
        with pytest.raises(BusinessCapabilityUnavailable) as error:
            require_enabled_capability(context, "products")
        assert error.value.state == "disabled"


def test_settings_read_and_concurrent_update_return_consistent_snapshot(
    postgres_app, location_context
):
    context, _ = location_context
    reading = threading.Event()
    release = threading.Event()
    writer_started = threading.Event()
    pids = {}
    reader_thread = []
    new_hours = [
        {
            "day_of_week": 0,
            "is_closed": False,
            "intervals": [{"opens": "10:00", "closes": "11:00"}],
        },
        *[
            {"day_of_week": day, "is_closed": True, "intervals": []}
            for day in range(1, 7)
        ],
    ]

    with postgres_app.app_context():
        db.session.add(
            BusinessHours(
                business_id=context.business_id,
                day_of_week=0,
                is_closed=False,
                opening_time=time(9),
                closing_time=time(10),
            )
        )
        db.session.commit()
        engine = db.engine

    def pause_hours_query(_conn, _cursor, statement, _params, _context, _many):
        if (
            reader_thread
            and threading.get_ident() == reader_thread[0]
            and "FROM business_hours" in statement
        ):
            reading.set()
            if not release.wait(15):
                raise TimeoutError("Timed out waiting to read business hours.")

    def read_settings():
        with postgres_app.app_context():
            reader_thread.append(threading.get_ident())
            pids["reader"] = db.session.scalar(text("SELECT pg_backend_pid()"))
            try:
                business, hours = get_business_settings(context)
                return business.timezone, hours[0].opening_time
            finally:
                db.session.rollback()
                db.session.remove()

    def write_settings():
        with postgres_app.app_context():
            pids["writer"] = db.session.scalar(text("SELECT pg_backend_pid()"))
            writer_started.set()
            try:
                update_business_settings(
                    context,
                    {"timezone": "America/Toronto", "business_hours": new_hours},
                )
                db.session.commit()
            finally:
                db.session.remove()

    event.listen(engine, "before_cursor_execute", pause_hours_query)
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            reader = executor.submit(read_settings)
            try:
                assert reading.wait(10)
                writer = executor.submit(write_settings)
                assert writer_started.wait(10)
                deadline = clock.monotonic() + 10
                blocked = False
                with engine.connect() as observer:
                    while clock.monotonic() < deadline:
                        blockers = observer.scalar(
                            text("SELECT pg_blocking_pids(:pid)"),
                            {"pid": pids["writer"]},
                        )
                        if pids["reader"] in blockers:
                            blocked = True
                            break
                        clock.sleep(0.05)
                assert blocked, "Settings writer did not wait for the reader."
            finally:
                release.set()
            assert reader.result(timeout=30) == ("UTC", time(9))
            writer.result(timeout=30)
    finally:
        release.set()
        event.remove(engine, "before_cursor_execute", pause_hours_query)

    with postgres_app.app_context():
        business, hours = get_business_settings(context)
        assert business.timezone == "America/Toronto"
        assert hours[0].opening_time == time(10)
