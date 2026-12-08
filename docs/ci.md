# Continuous integration

GitHub Actions runs CI for pull requests targeting `dev` or `main`, pushes to
those branches, and manual dispatches. CI is independent of Railway and does
not deploy the application.

The workflow has four jobs:

- **Quality:** Ruff linting, Ruff formatting, and whitespace validation for the
  change range.
- **SQLite:** Non-integration tests on Python 3.12, 3.13, and 3.14.
- **PostgreSQL:** A disposable PostgreSQL 16 service, migration upgrade →
  downgrade to base → re-upgrade validation, then the marked PostgreSQL tests.
- **Redis:** A disposable Redis 7 service running the actual JWT revocation Lua
  script, including retry after a simulated lost acknowledgement.

## Python support

The supported Python versions are 3.12, 3.13, and 3.14. The pinned
`Deprecated` dependency requires Python 3.12 or newer, and the pinned
SQLAlchemy release requires Python 3.11 or newer, making 3.12 the dependency
floor. CI tests each supported minor version. Add a newer Python version to
the support list only after validating the pinned dependencies and adding it
to the test matrix. Ruff's target is set to Python 3.12.

## Integration-test safeguards

PostgreSQL integration tests use only `VENDORA_TEST_POSTGRESQL_URL`. They
require a local service on `127.0.0.1:55432` and the database
`vendora_ci_test`; the fixture also checks the connected database name, schema,
PostgreSQL major version, and Alembic head. It rejects all other hosts, ports,
database names, and URL query overrides before creating an application or
opening a database connection. It never uses `DATABASE_URL`.

Redis integration tests use only `VENDORA_TEST_REDIS_URL`. They require the
dedicated local service at `redis://127.0.0.1:56379/0`, and reject the default
developer Redis port and non-local URLs. They do not flush the Redis database;
tests create unique keys and delete only those keys.

When `VENDORA_REQUIRE_POSTGRESQL=1` or `VENDORA_REQUIRE_REDIS=1`, a missing
service URL fails the test instead of skipping it. GitHub Actions sets these
flags and runs each marker explicitly. Its PostgreSQL job sets `DATABASE_URL`
to the same disposable CI service URL for Alembic, then checks the actual
connected database name before each migration command.

## Running checks locally

Install the pinned dependencies with `python -m pip install -r requirements.txt`.
Run quality and SQLite checks with:

```powershell
ruff check app tests
ruff format --check app tests
$env:DATABASE_URL = "sqlite://"
$env:REDIS_URL = ""
python -m pytest -m "not postgresql and not redis"
```

To run integration tests locally, start dedicated disposable services on the
ports and database name above, set the corresponding `VENDORA_TEST_*_URL`
variable, and set its `VENDORA_REQUIRE_*` flag to `1`. The PostgreSQL migration
round-trip is destructive by design and must be run only against the dedicated
`vendora_ci_test` database. Never point these variables at a developer,
migration-test, staging, or production service; do not use production or
Railway credentials.

## Repository settings

Protect `main` and `dev`, require pull requests, and require the **Quality
checks**, **SQLite tests**, **PostgreSQL 16 integration and migration
round-trip**, and **Redis Lua integration** checks before merge. Restrict
direct pushes as appropriate for the team. The workflow grants only
`contents: read` and uses no deployment credentials.
