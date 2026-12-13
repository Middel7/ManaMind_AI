"""Decks publics par commandant et par jour de modification

Revision ID: 20261213_commander_daily
Revises: 20261105_theme_by_illustration
Create Date: 2026-12-13

Une carte sortie il y a deux mois ne peut figurer que dans les decks touchés
depuis : rapporter ses apparitions à tous les decks d'un commandant, y compris
ceux de l'an passé, l'écrase. Les « nouveautés » ont besoin du nombre de decks
modifiés depuis une date, par commandant. deck_cards le dit, mais elle reste
sur le poste ; cette table en retient le décompte quotidien (treize mois au
plus), assez petit pour être publié avec les autres statistiques.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261213_commander_daily"
down_revision = "20261105_theme_by_illustration"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "deck_stat_commander_daily",
        sa.Column("commander", sa.Text(), primary_key=True),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("decks", sa.Integer(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("deck_stat_commander_daily")
