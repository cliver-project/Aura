"""project kind and pipeline

Give every project a category and the project-level pipeline that owns its
workflow. Existing rows are code projects.

Revision ID: 0005_project_kind_pipeline
Revises: 0004_export_bundles
Create Date: 2026-10-28 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_project_kind_pipeline"
down_revision: str | Sequence[str] | None = "0004_export_bundles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("kind", sa.String(length=20), server_default="code", nullable=False),
    )
    op.add_column(
        "projects",
        sa.Column(
            "pipeline_template",
            sa.String(length=64),
            server_default="code-default",
            nullable=False,
        ),
    )
    op.create_index(op.f("ix_projects_kind"), "projects", ["kind"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_projects_kind"), table_name="projects")
    op.drop_column("projects", "pipeline_template")
    op.drop_column("projects", "kind")
