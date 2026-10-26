"""pipeline template YAML

Convert existing Markdown pipeline templates to the canonical YAML document
stored by the form-based editor. The column type does not change; only rows
whose content still uses the legacy Markdown format are rewritten.

Revision ID: 0003_pipeline_template_yaml
Revises: 0002_skill_pipelines
Create Date: 2026-10-25 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

from aura.services.pipeline_templates import (
    TemplateError,
    convert_legacy_template,
    parse_template,
    render_legacy_markdown,
)

revision: str = "0003_pipeline_template_yaml"
down_revision: str | Sequence[str] | None = "0002_skill_pipelines"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SELECT = sa.text("SELECT id, content FROM pipeline_templates")
_UPDATE = sa.text("UPDATE pipeline_templates SET content = :content WHERE id = :id")


def upgrade() -> None:
    if context.is_offline_mode():
        return
    bind = op.get_bind()
    for row in bind.execute(_SELECT).fetchall():
        try:
            content = convert_legacy_template(row.content)
        except TemplateError:
            # Invalid rows stay untouched; the UI shows the validation error
            # and lets the owner rebuild the template in the form.
            continue
        if content != row.content:
            bind.execute(_UPDATE, {"content": content, "id": row.id})


def downgrade() -> None:
    if context.is_offline_mode():
        return
    bind = op.get_bind()
    for row in bind.execute(_SELECT).fetchall():
        try:
            content = render_legacy_markdown(parse_template(row.content))
        except TemplateError:
            continue
        if content != row.content:
            bind.execute(_UPDATE, {"content": content, "id": row.id})
