"""skill pipelines

Revision ID: 0002_skill_pipelines
Revises: 0001_initial
Create Date: 2026-10-25 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_skill_pipelines"
down_revision: str | Sequence[str] | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "pipeline_runs",
        sa.Column("kind", sa.String(length=20), server_default="code", nullable=False),
    )
    op.add_column("pipeline_runs", sa.Column("template", sa.String(length=64), nullable=True))
    op.add_column("pipeline_runs", sa.Column("commit_sha", sa.String(length=64), nullable=True))
    op.add_column(
        "stage_runs",
        sa.Column("title", sa.String(length=300), server_default="", nullable=False),
    )
    op.add_column(
        "stage_runs",
        sa.Column("position", sa.Integer(), server_default="0", nullable=False),
    )
    op.create_table(
        "pipeline_templates",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pipeline_templates_pkey")),
        sa.UniqueConstraint("name", name=op.f("pipeline_templates_name_key")),
    )
    op.create_index(op.f("ix_pipeline_templates_name"), "pipeline_templates", ["name"], unique=True)


def downgrade() -> None:
    op.drop_index(op.f("ix_pipeline_templates_name"), table_name="pipeline_templates")
    op.drop_table("pipeline_templates")
    op.drop_column("stage_runs", "position")
    op.drop_column("stage_runs", "title")
    op.drop_column("pipeline_runs", "commit_sha")
    op.drop_column("pipeline_runs", "template")
    op.drop_column("pipeline_runs", "kind")
