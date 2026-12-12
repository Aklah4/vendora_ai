"""Protect location access audit records from mutation.

Revision ID: f4b3c9d2a617
Revises: c37ab8e1d602
"""

from alembic import op
import sqlalchemy as sa

revision = "f4b3c9d2a617"
down_revision = "c37ab8e1d602"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(
        """
        CREATE FUNCTION reject_location_access_event_mutation()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Location access audit events are append-only';
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER location_access_events_immutable
        BEFORE UPDATE OR DELETE OR TRUNCATE ON location_access_events
        FOR EACH STATEMENT EXECUTE FUNCTION reject_location_access_event_mutation()
        """
    )


def downgrade():
    connection = op.get_bind()
    if connection.dialect.name != "postgresql":
        return
    if connection.execute(sa.text("SHOW transaction_isolation")).scalar_one() != (
        "read committed"
    ):
        raise RuntimeError(
            "Audit downgrade requires READ COMMITTED transaction isolation."
        )
    connection.execute(
        sa.text("LOCK TABLE location_access_events IN ACCESS EXCLUSIVE MODE")
    )
    if connection.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM location_access_events)")
    ).scalar_one():
        raise RuntimeError(
            "Refusing downgrade while location access audit events exist."
        )
    op.execute(
        "DROP TRIGGER location_access_events_immutable ON location_access_events"
    )
    op.execute("DROP FUNCTION reject_location_access_event_mutation()")
