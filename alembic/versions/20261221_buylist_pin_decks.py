"""Buylist : deck pour lequel une carte a ete ajoutee a la main

Revision ID: 20261221_buylist_pin_decks
Revises: 20261214_drop_commander_daily
Create Date: 2026-12-21

Une carte ajoutee a la buylist depuis la fenetre des Game Changers d'un deck
ne doit se ranger parmi les cartes « a acheter » que pour ce deck. La buylist
reste une seule liste par utilisateur ; cette table dit seulement pour quels
decks chaque carte y a ete mise.

Pas de cle etrangere vers user_moxfield_decks, qui appartient a un autre role.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261221_buylist_pin_decks"
down_revision = "20261214_drop_commander_daily"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_buylist_pinned_decks",
        sa.Column("user_id", sa.Integer(),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("card_key", sa.Text(), primary_key=True),
        sa.Column("deck_id", sa.Text(), primary_key=True),
        sa.Column("added_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("user_buylist_pinned_decks")
