"""export bundles

Record skill-package export bundles and the provenance of MCP servers that
are packaged with them.

Revision ID: 0004_export_bundles
Revises: 0003_pipeline_template_yaml
Create Date: 2026-10-26 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_export_bundles"
down_revision: str | Sequence[str] | None = "0003_pipeline_template_yaml"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "mcp_servers",
        sa.Column("source_type", sa.String(length=30), server_default="", nullable=False),
    )
    op.add_column(
        "mcp_servers",
        sa.Column("source_url", sa.String(length=500), server_default="", nullable=False),
    )
    op.add_column(
        "mcp_servers",
        sa.Column("version", sa.String(length=80), server_default="", nullable=False),
    )
    op.add_column(
        "mcp_servers",
        sa.Column("license", sa.String(length=120), server_default="", nullable=False),
    )
    op.add_column(
        "mcp_servers",
        sa.Column("health_check", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
    )
    op.create_table(
        "export_bundles",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("version", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("path", sa.String(length=500), server_default="", nullable=False),
        sa.Column("sha256", sa.String(length=64), server_default="", nullable=False),
        sa.Column("manifest", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("export_bundles_pkey")),
    )
    op.create_index(op.f("ix_export_bundles_name"), "export_bundles", ["name"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_export_bundles_name"), table_name="export_bundles")
    op.drop_table("export_bundles")
    op.drop_column("mcp_servers", "health_check")
    op.drop_column("mcp_servers", "license")
    op.drop_column("mcp_servers", "version")
    op.drop_column("mcp_servers", "source_url")
    op.drop_column("mcp_servers", "source_type")
