"""Add Stripe subscription identifiers and cancellation state."""

import sqlalchemy as sa
from alembic import op

revision = "20260816_0003"
down_revision = "20260815_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    # Some legacy environments are stamped at the initial revision before the
    # full application schema was created. Keep this additive migration safe
    # for those databases; the schema bootstrap/reconciliation migration owns
    # creation of the base table.
    if not inspector.has_table("billing_subscriptions"):
        return

    columns = {column["name"] for column in inspector.get_columns("billing_subscriptions")}
    if "external_subscription_id" not in columns:
        op.add_column(
            "billing_subscriptions",
            sa.Column("external_subscription_id", sa.String(length=256), nullable=True),
        )
    if "external_price_id" not in columns:
        op.add_column(
            "billing_subscriptions",
            sa.Column("external_price_id", sa.String(length=256), nullable=True),
        )
    if "cancel_at_period_end" not in columns:
        op.add_column(
            "billing_subscriptions",
            sa.Column("cancel_at_period_end", sa.Boolean(), nullable=False, server_default=sa.false()),
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("billing_subscriptions"):
        return

    columns = {column["name"] for column in inspector.get_columns("billing_subscriptions")}
    if "cancel_at_period_end" in columns:
        op.drop_column("billing_subscriptions", "cancel_at_period_end")
    if "external_price_id" in columns:
        op.drop_column("billing_subscriptions", "external_price_id")
    if "external_subscription_id" in columns:
        op.drop_column("billing_subscriptions", "external_subscription_id")
