import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import delete, select, text

from app import create_app
from app.core.models import Business, User
from app.core.services.authentication import increment_user_token_version
from app.extensions import db

pytestmark = pytest.mark.postgresql


class PostgreSQLTestConfig:
    APP_ENV = "testing"
    TESTING = True
    SECRET_KEY = "postgres-auth-test-secret"
    JWT_SECRET_KEY = "postgres-auth-test-jwt-secret"
    REDIS_URL = None
    RATELIMIT_STORAGE_URI = "memory://"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    CORS_ORIGINS = ()


@pytest.fixture
def postgres_app_and_user(postgresql_test_url):
    database_url = postgresql_test_url
    PostgreSQLTestConfig.SQLALCHEMY_DATABASE_URI = database_url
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
            if revision != "91e8e5c4d2a7":
                pytest.fail(
                    "Apply the current Vendora migrations before integration tests."
                )

        suffix = uuid.uuid4().hex
        business = Business(
            name="PostgreSQL Auth Test",
            slug=f"pg-auth-test-{suffix}",
        )
        user = User(
            business=business,
            first_name="Test",
            last_name="User",
            email=f"pg-auth-{suffix}@example.test",
            password_hash="not-used-by-session-increment-test",
            role="owner",
        )
        db.session.add(user)
        db.session.commit()
        user_id = user.id

        try:
            yield app, user_id
        finally:
            db.session.execute(delete(User).where(User.id == user_id))
            db.session.execute(delete(Business).where(Business.id == business.id))
            db.session.commit()
            db.session.remove()


def test_concurrent_token_version_increments_use_independent_connections(
    postgres_app_and_user,
):
    app, user_id = postgres_app_and_user
    barrier = threading.Barrier(2)
    connection_ids = []

    def increment_in_own_session():
        with app.app_context():
            connection = db.session.connection()
            connection_ids.append(id(connection.connection.driver_connection))
            barrier.wait(timeout=10)
            return increment_user_token_version(user_id)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(increment_in_own_session) for _ in range(2)]
        versions = [future.result(timeout=30) for future in futures]

    assert len(set(connection_ids)) == 2
    assert sorted(versions) == [1, 2]
    with app.app_context():
        final_version = db.session.scalar(
            select(User.token_version).where(User.id == user_id)
        )
    assert final_version == 2
