"""Reçus d'import : une liste confirmée deux fois n'est écrite qu'une fois

Revision ID: 20261230_import_receipts
Revises: 20261222_recent_searches
Create Date: 2026-12-30

Une coupure réseau pendant la confirmation laissait croire à un échec : la
liste était renvoyée, et la collection doublée. La page tire une clé par liste
analysée ; la première confirmation la dépose ici dans la même transaction que
les cartes, et un nouvel essai retrouve le résultat au lieu de recommencer.

`fingerprint` reconnaît la même liste redéposée sous une autre clé, pour
demander confirmation. Ce n'est pas un historique : rien ne se consulte, et
les reçus anciens sont purgés à l'écriture suivante.

`result` est du JSON en texte, et non JSONB : les tests tournent sur SQLite.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261230_import_receipts"
down_revision = "20261222_recent_searches"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_import_receipts",
        sa.Column("user_id", sa.Integer(),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("import_key", sa.String(64), primary_key=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("result", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("user_import_receipts")
