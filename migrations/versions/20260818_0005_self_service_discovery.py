"""Persist self-service modules, read-only code discovery and activation data."""

import sqlalchemy as sa
from alembic import op

revision = "20260818_0005"
down_revision = "20260816_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("workspace_modules"):
        op.create_table(
            "workspace_modules",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("workspace_id", sa.String(length=128), nullable=False),
            sa.Column("module_key", sa.String(length=64), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("config", sa.JSON(), nullable=False),
            sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("workspace_id", "module_key", name="uq_workspace_module"),
        )
        op.create_index("ix_workspace_modules_workspace_id", "workspace_modules", ["workspace_id"])
        op.create_index("ix_workspace_modules_module_key", "workspace_modules", ["module_key"])

    if not inspector.has_table("code_connections"):
        op.create_table(
            "code_connections",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("workspace_id", sa.String(length=128), nullable=False),
            sa.Column("provider", sa.String(length=32), nullable=False, server_default="github"),
            sa.Column("repository_url", sa.Text(), nullable=False),
            sa.Column("ref", sa.String(length=256), nullable=False, server_default="main"),
            sa.Column("include_paths", sa.JSON(), nullable=False),
            sa.Column("consent_status", sa.String(length=32), nullable=False, server_default="active"),
            sa.Column("consent_expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("read_only_confirmed", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("token_configured", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("workspace_id", "repository_url", name="uq_code_connection_workspace_repo"),
        )
        op.create_index("ix_code_connections_workspace_id", "code_connections", ["workspace_id"])
        op.create_index("ix_code_connections_consent_status", "code_connections", ["consent_status"])

    if not inspector.has_table("code_scans"):
        op.create_table(
            "code_scans",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("workspace_id", sa.String(length=128), nullable=False),
            sa.Column("connection_id", sa.String(length=36), nullable=False),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="running"),
            sa.Column("ref", sa.String(length=256), nullable=False),
            sa.Column("files_scanned", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("findings_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_code_scans_workspace_id", "code_scans", ["workspace_id"])
        op.create_index("ix_code_scans_connection_id", "code_scans", ["connection_id"])
        op.create_index("ix_code_scans_status", "code_scans", ["status"])

    if not inspector.has_table("code_findings"):
        op.create_table(
            "code_findings",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("workspace_id", sa.String(length=128), nullable=False),
            sa.Column("scan_id", sa.String(length=36), nullable=False),
            sa.Column("event_name", sa.String(length=256), nullable=False),
            sa.Column("category", sa.String(length=64), nullable=False),
            sa.Column("file_path", sa.Text(), nullable=False),
            sa.Column("line_number", sa.Integer(), nullable=False),
            sa.Column("language", sa.String(length=32), nullable=False),
            sa.Column("confidence", sa.Float(), nullable=False),
            sa.Column("evidence", sa.String(length=256), nullable=False),
            sa.Column("suggested_modules", sa.JSON(), nullable=False),
            sa.Column("approved_module", sa.String(length=64), nullable=True),
            sa.Column("approved", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_code_findings_workspace_id", "code_findings", ["workspace_id"])
        op.create_index("ix_code_findings_scan_id", "code_findings", ["scan_id"])
        op.create_index("ix_code_findings_event_name", "code_findings", ["event_name"])
        op.create_index("ix_code_findings_category", "code_findings", ["category"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("code_findings"):
        op.drop_index("ix_code_findings_category", table_name="code_findings")
        op.drop_index("ix_code_findings_event_name", table_name="code_findings")
        op.drop_index("ix_code_findings_scan_id", table_name="code_findings")
        op.drop_index("ix_code_findings_workspace_id", table_name="code_findings")
        op.drop_table("code_findings")
    if inspector.has_table("code_scans"):
        op.drop_index("ix_code_scans_status", table_name="code_scans")
        op.drop_index("ix_code_scans_connection_id", table_name="code_scans")
        op.drop_index("ix_code_scans_workspace_id", table_name="code_scans")
        op.drop_table("code_scans")
    if inspector.has_table("code_connections"):
        op.drop_index("ix_code_connections_consent_status", table_name="code_connections")
        op.drop_index("ix_code_connections_workspace_id", table_name="code_connections")
        op.drop_table("code_connections")
    if inspector.has_table("workspace_modules"):
        op.drop_index("ix_workspace_modules_module_key", table_name="workspace_modules")
        op.drop_index("ix_workspace_modules_workspace_id", table_name="workspace_modules")
        op.drop_table("workspace_modules")
