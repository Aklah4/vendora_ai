"""Record location access grants and revocations.

Revision ID: c37ab8e1d602
Revises: e7f2c51a9b34
Create Date: 2026-12-10
"""

from alembic import op
import sqlalchemy as sa


revision = "c37ab8e1d602"
down_revision = "e7f2c51a9b34"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "location_access_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("business_id", sa.String(length=36), nullable=False),
        sa.Column("location_id", sa.String(length=36), nullable=False),
        sa.Column("subject_user_id", sa.String(length=36), nullable=False),
        sa.Column("actor_user_id", sa.String(length=36), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "action IN ('granted', 'revoked')",
            name="ck_location_access_events_action",
        ),
        sa.ForeignKeyConstraint(
            ["business_id", "location_id"],
            ["business_locations.business_id", "business_locations.id"],
            name="fk_location_access_events_location",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["business_id", "subject_user_id"],
            ["users.business_id", "users.id"],
            name="fk_location_access_events_subject_user",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["business_id", "actor_user_id"],
            ["users.business_id", "users.id"],
            name="fk_location_access_events_actor_user",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_location_access_events_business_location_created",
        "location_access_events",
        ["business_id", "location_id", "created_at"],
        unique=False,
    )


def downgrade():
    connection = op.get_bind()
    if connection.dialect.name == "postgresql":
        if connection.execute(sa.text("SHOW transaction_isolation")).scalar_one() != (
            "read committed"
        ):
            raise RuntimeError(
                "Audit downgrade requires READ COMMITTED transaction isolation."
            )
        connection.execute(
            sa.text("LOCK TABLE location_access_events IN ACCESS EXCLUSIVE MODE")
        )
    has_events = connection.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM location_access_events)")
    ).scalar_one()
    if has_events:
        raise RuntimeError(
            "Refusing downgrade while location access audit events exist."
        )

    op.drop_index(
        "ix_location_access_events_business_location_created",
        table_name="location_access_events",
    )
    op.drop_table("location_access_events")
