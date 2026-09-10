"""Add API key usage metadata to control-plane installations created by create_all."""

import sqlalchemy as sa
from alembic import op

revision = "20260815_0002"
down_revision = "20260814_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Make the API key table compatible with the current repository contract."""
    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("api_keys")}
    if "last_used_at" not in columns:
        op.add_column(
            "api_keys",
            sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        )


def downgrade() -> None:
    """Remove the usage metadata column."""
    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("api_keys")}
    if "last_used_at" in columns:
        op.drop_column("api_keys", "last_used_at")
