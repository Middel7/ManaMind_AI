"""Retrait du décompte quotidien des decks par commandant

Revision ID: 20261214_drop_commander_daily
Revises: 20261213_commander_daily
Create Date: 2026-12-14

Le lift des nouveautés se lit désormais dans deck_stat_commander seule : il
ne dépend plus du calcul des statistiques ni de leur publication, et la table
qui l'alimentait n'a plus d'usage.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261214_drop_commander_daily"
down_revision = "20261213_commander_daily"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS deck_stat_commander_daily")


def downgrade() -> None:
    op.create_table(
        "deck_stat_commander_daily",
        sa.Column("commander", sa.Text(), primary_key=True),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("decks", sa.Integer(), nullable=False),
    )
