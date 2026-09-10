"""Add persistent models and feedback for the generic match API."""

import sqlalchemy as sa
from alembic import op

revision = "20260820_0007"
down_revision = "20260818_0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("match_models"):
        op.create_table(
            "match_models",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("workspace_id", sa.String(length=128), nullable=False),
            sa.Column("model_name", sa.String(length=128), nullable=False),
            sa.Column("version", sa.String(length=128), nullable=False),
            sa.Column("algorithm", sa.String(length=64), nullable=False),
            sa.Column("feature_names", sa.JSON(), nullable=False),
            sa.Column("coefficients", sa.JSON(), nullable=False),
            sa.Column("intercept", sa.Float(), nullable=False),
            sa.Column("metrics", sa.JSON(), nullable=False),
            sa.Column("training_examples", sa.Integer(), nullable=False),
            sa.Column("trained_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("workspace_id", "model_name", name="uq_match_model_workspace_name"),
        )
        op.create_index("ix_match_models_workspace_id", "match_models", ["workspace_id"])
        op.create_index("ix_match_models_model_name", "match_models", ["model_name"])
        op.create_index("ix_match_models_trained_at", "match_models", ["trained_at"])

    if not inspector.has_table("match_requests"):
        op.create_table(
            "match_requests",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("workspace_id", sa.String(length=128), nullable=False),
            sa.Column("request_id", sa.String(length=128), nullable=False),
            sa.Column("model_name", sa.String(length=128), nullable=False),
            sa.Column("profile", sa.JSON(), nullable=False),
            sa.Column("candidates", sa.JSON(), nullable=False),
            sa.Column("rankings", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("workspace_id", "request_id", name="uq_match_request_workspace_id"),
        )
        op.create_index("ix_match_requests_workspace_id", "match_requests", ["workspace_id"])
        op.create_index("ix_match_requests_request_id", "match_requests", ["request_id"])
        op.create_index("ix_match_requests_model_name", "match_requests", ["model_name"])
        op.create_index("ix_match_requests_created_at", "match_requests", ["created_at"])

    if not inspector.has_table("match_feedback"):
        op.create_table(
            "match_feedback",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("workspace_id", sa.String(length=128), nullable=False),
            sa.Column("request_id", sa.String(length=128), nullable=False),
            sa.Column("candidate_id", sa.String(length=256), nullable=False),
            sa.Column("outcome", sa.Float(), nullable=False),
            sa.Column("value", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_match_feedback_workspace_id", "match_feedback", ["workspace_id"])
        op.create_index("ix_match_feedback_request_id", "match_feedback", ["request_id"])
        op.create_index("ix_match_feedback_candidate_id", "match_feedback", ["candidate_id"])
        op.create_index("ix_match_feedback_created_at", "match_feedback", ["created_at"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("match_feedback"):
        for index in (
            "ix_match_feedback_created_at",
            "ix_match_feedback_candidate_id",
            "ix_match_feedback_request_id",
            "ix_match_feedback_workspace_id",
        ):
            op.drop_index(index, table_name="match_feedback")
        op.drop_table("match_feedback")
    if inspector.has_table("match_requests"):
        for index in (
            "ix_match_requests_created_at",
            "ix_match_requests_model_name",
            "ix_match_requests_request_id",
            "ix_match_requests_workspace_id",
        ):
            op.drop_index(index, table_name="match_requests")
        op.drop_table("match_requests")
    if inspector.has_table("match_models"):
        for index in ("ix_match_models_trained_at", "ix_match_models_model_name", "ix_match_models_workspace_id"):
            op.drop_index(index, table_name="match_models")
        op.drop_table("match_models")
