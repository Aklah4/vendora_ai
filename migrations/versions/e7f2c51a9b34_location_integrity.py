"""Protect location references and enforce canonical location slugs.

Revision ID: e7f2c51a9b34
Revises: d5c7a19e4f32
Create Date: 2026-12-07
"""

from alembic import op
import sqlalchemy as sa


revision = "e7f2c51a9b34"
down_revision = "d5c7a19e4f32"
branch_labels = None
depends_on = None


_CANONICAL_SLUG_PATTERN = "^[a-z0-9]+(-[a-z0-9]+)*$"


def _preflight_location_slugs(connection):
    invalid_rows = (
        connection.execute(
            sa.text(
                """
            SELECT id, slug
            FROM business_locations
            WHERE slug !~ :pattern
            ORDER BY id
            LIMIT 20
            """
            ),
            {"pattern": _CANONICAL_SLUG_PATTERN},
        )
        .mappings()
        .all()
    )
    if invalid_rows:
        examples = ", ".join(f"{row['id']}={row['slug']!r}" for row in invalid_rows)
        raise RuntimeError(
            "Cannot enforce canonical location slugs: invalid existing records "
            f"were found (up to 20 shown): {examples}. Resolve each slug "
            "explicitly, then retry; this migration never renames locations."
        )


def upgrade():
    connection = op.get_bind()
    _preflight_location_slugs(connection)

    op.drop_constraint(
        "fk_user_location_access_location",
        "user_location_access",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_user_location_access_location",
        "user_location_access",
        "business_locations",
        ["business_id", "location_id"],
        ["business_id", "id"],
        ondelete="RESTRICT",
    )
    op.drop_constraint(
        "fk_staff_locations_location",
        "staff_locations",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_staff_locations_location",
        "staff_locations",
        "business_locations",
        ["business_id", "location_id"],
        ["business_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "ck_business_locations_slug_lower_trimmed",
        "business_locations",
        "slug <> '' AND slug = lower(trim(slug))",
    )
    op.create_check_constraint(
        "ck_business_locations_slug_canonical",
        "business_locations",
        f"slug ~ '{_CANONICAL_SLUG_PATTERN}'",
    )


def downgrade():
    connection = op.get_bind()
    if connection.dialect.name == "postgresql":
        if connection.execute(sa.text("SHOW transaction_isolation")).scalar_one() != (
            "read committed"
        ):
            raise RuntimeError(
                "Location integrity downgrade requires READ COMMITTED "
                "transaction isolation."
            )
        connection.execute(
            sa.text(
                "LOCK TABLE business_locations, user_location_access, "
                "staff_locations IN ACCESS EXCLUSIVE MODE"
            )
        )
    has_location_references = connection.execute(
        sa.text(
            """
            SELECT
                EXISTS (SELECT 1 FROM user_location_access)
                OR EXISTS (SELECT 1 FROM staff_locations)
            """
        )
    ).scalar()
    if has_location_references:
        raise RuntimeError(
            "Refusing downgrade while location access or staff assignments "
            "exist; removing the restrictive foreign keys would restore "
            "cascading location deletion."
        )

    op.drop_constraint(
        "ck_business_locations_slug_canonical",
        "business_locations",
        type_="check",
    )
    op.drop_constraint(
        "ck_business_locations_slug_lower_trimmed",
        "business_locations",
        type_="check",
    )
    op.drop_constraint(
        "fk_staff_locations_location",
        "staff_locations",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_staff_locations_location",
        "staff_locations",
        "business_locations",
        ["business_id", "location_id"],
        ["business_id", "id"],
        ondelete="CASCADE",
    )
    op.drop_constraint(
        "fk_user_location_access_location",
        "user_location_access",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_user_location_access_location",
        "user_location_access",
        "business_locations",
        ["business_id", "location_id"],
        ["business_id", "id"],
        ondelete="CASCADE",
    )
