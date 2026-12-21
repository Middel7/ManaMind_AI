"""Zoom des vignettes de cartes, retenu par utilisateur

Revision ID: 20261221_card_zoom
Revises: 20261221_buylist_pin_decks
Create Date: 2026-12-21

Le zoom regle la taille des cartes dans toutes les grilles. Il vit dans
user_profiles, avec les autres preferences de compte : il suit son auteur
d'un appareil a l'autre. NULL vaut 100 %.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261221_card_zoom"
down_revision = "20261221_buylist_pin_decks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_profiles", sa.Column("card_zoom", sa.SmallInteger(), nullable=True))


def downgrade() -> None:
    op.drop_column("user_profiles", "card_zoom")
