"""remove the RAGFlow integration

Drop the per-project RAGFlow dataset binding, delete the seeded `ragflow`
MCP server row, and strip the `knowledge-base` skill from agent profiles.
The knowledge base is now the composed cliver-playbook rag package.

Revision ID: 0006_remove_ragflow
Revises: 0005_project_kind_pipeline
Create Date: 2026-11-25 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_remove_ragflow"
down_revision: str | Sequence[str] | None = "0005_project_kind_pipeline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("projects", "ragflow_dataset_ids")
    op.execute("delete from mcp_servers where name = 'ragflow'")
    # skill_names is a JSON column; the containment operator needs jsonb.
    op.execute(
        "update agent_profiles "
        "set skill_names = ("
        "  select coalesce(jsonb_agg(element), '[]'::jsonb) "
        "  from jsonb_array_elements_text(skill_names::jsonb) as element "
        "  where element <> 'knowledge-base'"
        ") where skill_names::jsonb ? 'knowledge-base'"
    )

def downgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("ragflow_dataset_ids", sa.JSON(), nullable=False, server_default="[]"),
    )
