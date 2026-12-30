"""Combos à deux cartes, synchronisés depuis Commander Spellbook

Revision ID: 20261230_two_card_combos
Revises: 20261230_import_receipts
Create Date: 2026-12-30

Les combos à deux cartes comptent dans le bracket d'un deck : les règles du
14 décembre 2026 les excluent jusqu'au bracket 3. La liste est lue une fois
dans l'export public de Commander Spellbook et gardée ici : afficher un deck
n'appelle aucun service externe, et ne lui envoie aucune liste.

Les cartes sont désignées par leur identifiant oracle, commun aux deux
catalogues : un nom prêterait à confusion entre deux cartes ou deux langues.

Pas de clé étrangère vers scryfall_cards : le serveur remplace cette table
entière en rafraîchissant le catalogue, ce qu'une contrainte bloquerait.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261230_two_card_combos"
down_revision = "20261230_import_receipts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "two_card_combos",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("oracle_a", sa.Text(), nullable=False),
        sa.Column("oracle_b", sa.Text(), nullable=False),
        # La carte qui doit être le commandant pour que le combo existe.
        sa.Column("commander_oracle", sa.Text(), nullable=True),
        sa.Column("nature", sa.Text(), nullable=False),
        sa.Column("conditions", sa.Text(), nullable=False),
        sa.Column("prerequisites", postgresql.JSONB(), nullable=False),
        sa.Column("results", postgresql.JSONB(), nullable=False),
        sa.Column("mana_needed", sa.Text(), nullable=False, server_default=""),
        sa.CheckConstraint(
            "nature IN ('win', 'loop', 'lock', 'land_denial', 'other')",
            name="ck_two_card_combos_nature"),
        sa.CheckConstraint(
            "conditions IN ('none', 'self', 'common', 'external')",
            name="ck_two_card_combos_conditions"),
    )
    op.create_index("ix_two_card_combos_oracle_a", "two_card_combos", ["oracle_a"])
    op.create_index("ix_two_card_combos_oracle_b", "two_card_combos", ["oracle_b"])
    # Une seule ligne : l'état de la dernière synchronisation. Vide, la page
    # dit que l'information manque, et non qu'il n'y a aucun combo.
    op.create_table(
        "combo_sync",
        sa.Column("id", sa.SmallInteger(), primary_key=True),
        sa.Column("source_version", sa.Text(), nullable=True),
        sa.Column("exported_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("etag", sa.Text(), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("combo_count", sa.Integer(), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_combo_sync_single"),
    )


def downgrade() -> None:
    op.drop_table("combo_sync")
    op.drop_index("ix_two_card_combos_oracle_b", table_name="two_card_combos")
    op.drop_index("ix_two_card_combos_oracle_a", table_name="two_card_combos")
    op.drop_table("two_card_combos")
