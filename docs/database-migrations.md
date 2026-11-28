# Database migrations

Vendora uses Flask-Migrate and Alembic with the existing Flask application
factory. The migration environment imports the application, which loads
`app.core.models` into the existing SQLAlchemy metadata before autogeneration.
Database connection settings come from the application's configuration; do not
put credentials in migration files or commit them to source control.

## Create and review a migration

With the project's virtual environment active, generate a migration after
changing the models:

```powershell
python -m flask --app run.py db migrate --message "Describe the schema change"
```

Review the generated revision before applying it. Compare each operation with
the model changes, including table and column ordering, composite foreign keys,
`ON DELETE` actions, unique and check constraints, indexes and predicates,
numeric precision, JSON types, and PostgreSQL-specific constraints. Alembic
autogeneration may omit or misrepresent PostgreSQL constructs, so add or
correct those operations explicitly. Confirm both `upgrade()` and
`downgrade()` are safe and that the migration contains no credentials or
unrelated schema changes.

The initial migration creates `btree_gist` before creating appointment
exclusion constraints. The migration role must be permitted to install that
extension; this generally requires the appropriate extension-install privilege
and `CREATE` privilege on the database. Managed PostgreSQL services may restrict
extension installation, in which case a database administrator must provision
`btree_gist` before the migration runs. The migration uses
`CREATE EXTENSION IF NOT EXISTS`, so it is safe when the extension is already
installed. Its downgrade deliberately does not drop the shared extension.
`pgcrypto` continues to be initialized by the existing Docker database
initialization script.

## SQLAlchemy client-side defaults

The ORM's non-nullable column defaults use SQLAlchemy's `default=` or
`onupdate=` behavior; they are not PostgreSQL `server_default` expressions.
No non-nullable columns in the current model metadata define server defaults.
These values are supplied when SQLAlchemy issues ORM/Core statements; direct
SQL writers must provide required values themselves.

Mapped model `id` columns use Python UUID generation where present
(`staff_services` uses its composite primary key). The models' declared
`created_at` and `updated_at` values are generated as UTC timestamps in Python;
`updated_at` changes through SQLAlchemy's `onupdate` behavior. `started_at` on
conversations is also generated in Python.

Other non-nullable defaults, grouped by table:

- `businesses`: `timezone="UTC"`, `currency="CAD"`, `status="active"`.
- `agents`: `personality="helpful"`,
  `greeting_message="Hello! How can I help you?"`,
  `fallback_message="I could not find an answer to that. Let me connect you with someone."`,
  `is_active=True`, and empty `configuration`.
- `business_hours`: `is_closed=False`.
- `customers`: empty `metadata`.
- `knowledge`: `source_type="faq"`, empty `metadata`, `is_active=True`.
- `products`: `is_active=True`.
- `services`: zero buffers and price, active/booking/staff flags, zero minimum
  notice, 365 maximum advance days, and 24 cancellation-notice hours.
- `subscriptions`: `status="incomplete"`.
- `usage`: `quantity=0` and empty `metadata`.
- `users`: `role="staff"`, `status="active"`, `email_verified=False`.
- `conversations`: `status="active"` and `human_handoff=False`.
- `product_variants`: `stock_quantity=0`, empty `attributes`, `is_active=True`.
- `staff`: `active=True`.
- `availability_exceptions`: `exception_type="other"`, `is_available=False`.
- `messages`: `content_type="text"` and empty `metadata`.
- `orders`: `status="pending"` and zero subtotal, tax, discount, shipping,
  additional charges, and total.
- `staff_availability`: `is_available=True`.
- `appointments`: zero before/after buffers, `requires_staff_snapshot=True`,
  `status="pending"`, and `booking_source="other"`.

These are application/ORM defaults, not database guarantees. Do not add
`server_default` clauses to a migration unless the model behavior and the
intended direct-SQL behavior are deliberately changed together.

## Apply locally and roll back

After review, apply pending migrations to the database selected by the
application configuration:

```powershell
python -m flask --app run.py db upgrade
```

To roll back the latest revision:

```powershell
python -m flask --app run.py db downgrade -1
```

Downgrades can remove schema and data. Inspect the revision's downgrade code
and make an appropriate backup before rolling back; do not assume a downgrade
can restore data removed by an upgrade.

## Production review

Review migration source and generated PostgreSQL SQL before production
deployment. Validate the upgrade and downgrade against a disposable database
with the same PostgreSQL major version and required extensions, assess locks and
table-rewrite costs, and take a verified backup. Deploy with a role that has
only the required privileges. Do not apply a migration to production solely
because autogeneration completed successfully.
