"""Add encrypted credential storage for external integrations."""

import sqlalchemy as sa
from alembic import op

revision = "20260818_0006"
down_revision = "20260818_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("integrations"):
        return
    columns = {column["name"] for column in inspector.get_columns("integrations")}
    if "secret_ciphertext" not in columns:
        op.add_column("integrations", sa.Column("secret_ciphertext", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("integrations", "secret_ciphertext")
