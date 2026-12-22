"""Dernières recherches de l'utilisateur, proposées dans les champs de recherche

Revision ID: 20261222_recent_searches
Revises: 20261221_card_zoom
Create Date: 2026-12-22

Les cinq dernières recherches, communes à tous les champs du site, la plus
récente en tête. Elles vivent dans user_profiles pour suivre leur auteur d'un
appareil à l'autre. NULL vaut une liste vide.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261222_recent_searches"
down_revision = "20261221_card_zoom"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_profiles",
                  sa.Column("recent_searches", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("user_profiles", "recent_searches")
