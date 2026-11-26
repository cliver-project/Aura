"""rename app_settings to aura_settings

Aura's per-key settings table collides with the composed playbook basic
package's own ``app_settings`` table (section/values runtime settings,
ADR-0021): same name, different shape and owner. This revision renames the
Aura table on databases created before the composition; a fresh replay of
the chain already creates ``aura_settings`` directly in 0001, so the rename
is conditional on the old table existing.

Revision ID: 0007_rename_aura_settings
Revises: 0006_remove_ragflow
Create Date: 2026-11-26 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_rename_aura_settings"
down_revision: str | Sequence[str] | None = "0006_remove_ragflow"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if op.get_context().as_sql:
        # Offline mode renders DDL for review; there is no live connection to
        # introspect, so emit both statements guarded for a real replay.
        op.execute("-- rename is conditional on the live database; run online")
        return
    inspector = sa.inspect(op.get_bind())
    if "app_settings" in inspector.get_table_names():
        op.rename_table("app_settings", "aura_settings")
    # The knowledge-defaults marker died with the RAGFlow integration (0006
    # removed its consumers); clean it up here, after the rename settled the
    # table name for both fresh replays and pre-existing databases.
    op.execute("delete from aura_settings where key = 'knowledge_defaults_applied'")


def downgrade() -> None:
    if op.get_context().as_sql:
        op.execute("-- rename is conditional on the live database; run online")
        return
    inspector = sa.inspect(op.get_bind())
    if "app_settings" not in inspector.get_table_names():
        op.rename_table("aura_settings", "app_settings")
