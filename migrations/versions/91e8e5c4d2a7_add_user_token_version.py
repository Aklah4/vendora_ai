"""Add a durable authentication token version to users.

Revision ID: 91e8e5c4d2a7
Revises: 4a8f3d71c2e9
Create Date: 2026-12-06

"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "91e8e5c4d2a7"
down_revision = "4a8f3d71c2e9"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users",
        sa.Column(
            "token_version",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_users_token_version_nonnegative",
        "users",
        "token_version >= 0",
    )


def downgrade():
    op.drop_constraint(
        "ck_users_token_version_nonnegative",
        "users",
        type_="check",
    )
    op.drop_column("users", "token_version")
