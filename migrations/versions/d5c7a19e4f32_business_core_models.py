"""Add business capabilities and location foundations.

Revision ID: d5c7a19e4f32
Revises: 91e8e5c4d2a7
Create Date: 2026-12-07
"""

from alembic import op
import sqlalchemy as sa


revision = "d5c7a19e4f32"
down_revision = "91e8e5c4d2a7"
branch_labels = None
depends_on = None


def _backfill_business_capabilities(connection):
    connection.execute(
        sa.text(
            """
            INSERT INTO business_capabilities
                (business_id, capability_key, state, updated_by_user_id,
                 created_at, updated_at)
            SELECT
                businesses.id,
                capabilities.capability_key,
                CASE
                    WHEN capabilities.capability_key = 'products'
                         AND EXISTS (
                             SELECT 1
                             FROM products
                             WHERE products.business_id = businesses.id
                         )
                        THEN 'enabled'
                    WHEN capabilities.capability_key = 'services'
                         AND EXISTS (
                             SELECT 1
                             FROM services
                             WHERE services.business_id = businesses.id
                         )
                        THEN 'enabled'
                    ELSE 'pending'
                END,
                NULL,
                CURRENT_TIMESTAMP,
                CURRENT_TIMESTAMP
            FROM businesses
            CROSS JOIN (
                VALUES ('products'), ('services')
            ) AS capabilities(capability_key)
            ON CONFLICT (business_id, capability_key) DO NOTHING
            """
        )
    )


def upgrade():
    op.add_column(
        "businesses",
        sa.Column("description", sa.Text(), nullable=True),
    )
    op.add_column(
        "businesses",
        sa.Column("mailing_address_line1", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "businesses",
        sa.Column("mailing_address_line2", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "businesses",
        sa.Column("mailing_city", sa.String(length=100), nullable=True),
    )
    op.add_column(
        "businesses",
        sa.Column("mailing_region", sa.String(length=100), nullable=True),
    )
    op.add_column(
        "businesses",
        sa.Column("mailing_postal_code", sa.String(length=30), nullable=True),
    )
    op.add_column(
        "businesses",
        sa.Column("mailing_country_code", sa.String(length=2), nullable=True),
    )
    op.add_column(
        "businesses",
        sa.Column(
            "capabilities_configured_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )

    op.create_table(
        "business_locations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("business_id", sa.String(length=36), nullable=False),
        sa.Column("slug", sa.String(length=180), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("contact_name", sa.String(length=150), nullable=True),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("phone", sa.String(length=30), nullable=True),
        sa.Column("address_line1", sa.String(length=255), nullable=True),
        sa.Column("address_line2", sa.String(length=255), nullable=True),
        sa.Column("city", sa.String(length=100), nullable=True),
        sa.Column("region", sa.String(length=100), nullable=True),
        sa.Column("postal_code", sa.String(length=30), nullable=True),
        sa.Column("country_code", sa.String(length=2), nullable=True),
        sa.Column("timezone", sa.String(length=50), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('active', 'inactive')",
            name="ck_business_locations_status",
        ),
        sa.CheckConstraint(
            "NOT is_default OR status = 'active'",
            name="ck_business_locations_default_active",
        ),
        sa.CheckConstraint(
            "version >= 1",
            name="ck_business_locations_version_positive",
        ),
        sa.ForeignKeyConstraint(
            ["business_id"],
            ["businesses.id"],
            ondelete="CASCADE",
            name="fk_business_locations_business",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_business_locations"),
        sa.UniqueConstraint(
            "business_id",
            "id",
            name="uq_business_locations_business_id",
        ),
        sa.UniqueConstraint(
            "business_id",
            "slug",
            name="uq_business_locations_business_slug",
        ),
    )
    op.create_index(
        "ix_business_locations_business_status",
        "business_locations",
        ["business_id", "status"],
        unique=False,
    )
    op.create_index(
        "uq_business_locations_one_active_default",
        "business_locations",
        ["business_id"],
        unique=True,
        postgresql_where=sa.text("is_default AND status = 'active'"),
    )

    op.create_table(
        "business_capabilities",
        sa.Column("business_id", sa.String(length=36), nullable=False),
        sa.Column("capability_key", sa.String(length=30), nullable=False),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("updated_by_user_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "capability_key IN ('products', 'services')",
            name="ck_business_capabilities_key",
        ),
        sa.CheckConstraint(
            "state IN ('pending', 'enabled', 'disabled')",
            name="ck_business_capabilities_state",
        ),
        sa.ForeignKeyConstraint(
            ["business_id"],
            ["businesses.id"],
            ondelete="CASCADE",
            name="fk_business_capabilities_business",
        ),
        sa.ForeignKeyConstraint(
            ["business_id", "updated_by_user_id"],
            ["users.business_id", "users.id"],
            ondelete="RESTRICT",
            name="fk_business_capabilities_updated_by_user",
        ),
        sa.PrimaryKeyConstraint(
            "business_id",
            "capability_key",
            name="pk_business_capabilities",
        ),
    )
    op.create_index(
        "ix_business_capabilities_business_state",
        "business_capabilities",
        ["business_id", "state"],
        unique=False,
    )

    op.create_table(
        "user_location_access",
        sa.Column("business_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("location_id", sa.String(length=36), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["business_id", "location_id"],
            ["business_locations.business_id", "business_locations.id"],
            ondelete="CASCADE",
            name="fk_user_location_access_location",
        ),
        sa.ForeignKeyConstraint(
            ["business_id", "user_id"],
            ["users.business_id", "users.id"],
            ondelete="CASCADE",
            name="fk_user_location_access_user",
        ),
        sa.PrimaryKeyConstraint(
            "business_id",
            "user_id",
            "location_id",
            name="pk_user_location_access",
        ),
    )
    op.create_index(
        "ix_user_location_access_business_location_active",
        "user_location_access",
        ["business_id", "location_id", "is_active"],
        unique=False,
    )

    op.create_table(
        "staff_locations",
        sa.Column("business_id", sa.String(length=36), nullable=False),
        sa.Column("staff_id", sa.String(length=36), nullable=False),
        sa.Column("location_id", sa.String(length=36), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["business_id", "location_id"],
            ["business_locations.business_id", "business_locations.id"],
            ondelete="CASCADE",
            name="fk_staff_locations_location",
        ),
        sa.ForeignKeyConstraint(
            ["business_id", "staff_id"],
            ["staff.business_id", "staff.id"],
            ondelete="CASCADE",
            name="fk_staff_locations_staff",
        ),
        sa.PrimaryKeyConstraint(
            "business_id",
            "staff_id",
            "location_id",
            name="pk_staff_locations",
        ),
    )
    op.create_index(
        "ix_staff_locations_business_location_active",
        "staff_locations",
        ["business_id", "location_id", "is_active"],
        unique=False,
    )

    op.add_column(
        "appointments",
        sa.Column("location_id", sa.String(length=36), nullable=True),
    )
    op.create_foreign_key(
        "fk_appointments_business_location",
        "appointments",
        "business_locations",
        ["business_id", "location_id"],
        ["business_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_appointments_business_location",
        "appointments",
        ["business_id", "location_id"],
        unique=False,
    )

    _backfill_business_capabilities(op.get_bind())


def _refuse_destructive_downgrade(connection):
    populated_checks = (
        "SELECT EXISTS (SELECT 1 FROM business_capabilities)",
        "SELECT EXISTS (SELECT 1 FROM business_locations)",
        "SELECT EXISTS (SELECT 1 FROM user_location_access)",
        "SELECT EXISTS (SELECT 1 FROM staff_locations)",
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
    if any(connection.execute(sa.text(query)).scalar() for query in populated_checks):
        raise RuntimeError(
            "Refusing downgrade because business capability or location data "
            "would be removed."
        )


def downgrade():
    connection = op.get_bind()
    if connection.dialect.name == "postgresql":
        if connection.execute(sa.text("SHOW transaction_isolation")).scalar_one() != (
            "read committed"
        ):
            raise RuntimeError(
                "Business foundation downgrade requires READ COMMITTED "
                "transaction isolation."
            )
        connection.execute(
            sa.text(
                "LOCK TABLE businesses, appointments, business_capabilities, "
                "business_locations, user_location_access, staff_locations "
                "IN ACCESS EXCLUSIVE MODE"
            )
        )
    _refuse_destructive_downgrade(connection)

    op.drop_index(
        "ix_appointments_business_location",
        table_name="appointments",
    )
    op.drop_constraint(
        "fk_appointments_business_location",
        "appointments",
        type_="foreignkey",
    )
    op.drop_column("appointments", "location_id")

    op.drop_index(
        "ix_staff_locations_business_location_active",
        table_name="staff_locations",
    )
    op.drop_table("staff_locations")

    op.drop_index(
        "ix_user_location_access_business_location_active",
        table_name="user_location_access",
    )
    op.drop_table("user_location_access")

    op.drop_index(
        "ix_business_capabilities_business_state",
        table_name="business_capabilities",
    )
    op.drop_table("business_capabilities")

    op.drop_index(
        "uq_business_locations_one_active_default",
        table_name="business_locations",
    )
    op.drop_index(
        "ix_business_locations_business_status",
        table_name="business_locations",
    )
    op.drop_table("business_locations")

    op.drop_column("businesses", "capabilities_configured_at")
    op.drop_column("businesses", "mailing_country_code")
    op.drop_column("businesses", "mailing_postal_code")
    op.drop_column("businesses", "mailing_region")
    op.drop_column("businesses", "mailing_city")
    op.drop_column("businesses", "mailing_address_line2")
    op.drop_column("businesses", "mailing_address_line1")
    op.drop_column("businesses", "description")
