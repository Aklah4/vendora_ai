"""Make user email globally unique.

Revision ID: 4a8f3d71c2e9
Revises: 6c6cb8359cb6
Create Date: 2026-11-29 00:11:31

"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "4a8f3d71c2e9"
down_revision = "6c6cb8359cb6"
branch_labels = None
depends_on = None


def _check_duplicate_emails(grouping, direction):
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM users
                GROUP BY {grouping}
                HAVING COUNT(*) > 1
            ) THEN
                RAISE EXCEPTION
                    'Cannot {direction} user email uniqueness: duplicate normalized email addresses exist. Resolve them manually and retry.';
            END IF;
        END
        $$;
        """
    )


def upgrade():
    _check_duplicate_emails(
        "lower(trim(email))",
        "enforce global",
    )
    op.drop_constraint("uq_users_business_email", "users", type_="unique")
    op.create_unique_constraint("uq_users_email", "users", ["email"])


def downgrade():
    _check_duplicate_emails(
        "business_id, lower(trim(email))",
        "restore business-scoped",
    )
    op.drop_constraint("uq_users_email", "users", type_="unique")
    op.create_unique_constraint(
        "uq_users_business_email",
        "users",
        ["business_id", "email"],
    )
