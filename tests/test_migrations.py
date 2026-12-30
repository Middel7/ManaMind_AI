"""Les migrations se vérifient sans base : leur SQL s'écrit hors ligne.

La CI n'a pas de PostgreSQL. Ce qu'elle peut garantir : une seule tête, un
retour arrière qui défait l'aller, et aucune table du catalogue touchée — le
serveur les remplace en entier à chaque tirage, et les possède en local.
"""

import io
import re
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

RACINE = Path(__file__).resolve().parents[1]

# Dernière révision d'avant ce contrôle : les plus anciennes ont touché au
# catalogue du temps où il n'était pas partagé.
DEPART = "20261222_recent_searches"

CATALOGUE = re.compile(
    r"^(scryfall_|cardmarket_|card_neighbors|card_tag_clusters|commander_cluster|deck_stat_)"
    r"|^(user_deck_cards|user_moxfield_decks|user_opened_sets|commanders)$")


def _config(sortie=None) -> Config:
    # Sans alembic.ini : env.py y lirait la configuration des journaux et la
    # poserait sur tout le processus de test.
    config = Config(output_buffer=sortie)
    config.set_main_option("script_location", str(RACINE / "alembic"))
    return config


def _nouvelles() -> list:
    script = ScriptDirectory.from_config(_config())
    return [r.revision for r in script.walk_revisions(DEPART, "heads") if r.revision != DEPART]


def _sql(monkeypatch, revision: str) -> tuple[str, str]:
    monkeypatch.setenv("DATABASE_URL", "postgresql://x:x@127.0.0.1:1/x")
    parent = ScriptDirectory.from_config(_config()).get_revision(revision).down_revision
    aller, retour = io.StringIO(), io.StringIO()
    command.upgrade(_config(aller), f"{parent}:{revision}", sql=True)
    command.downgrade(_config(retour), f"{revision}:{parent}", sql=True)
    return aller.getvalue(), retour.getvalue()


def test_une_seule_tete_et_identifiants_courts():
    script = ScriptDirectory.from_config(_config())
    assert len(script.get_heads()) == 1
    # alembic_version.version_num est un varchar(32).
    assert [r.revision for r in script.walk_revisions() if len(r.revision) > 32] == []


@pytest.mark.parametrize("revision", _nouvelles())
def test_le_retour_defait_l_aller(monkeypatch, revision):
    aller, retour = _sql(monkeypatch, revision)
    creees = set(re.findall(r"CREATE TABLE (\w+)", aller))
    assert creees == set(re.findall(r"DROP TABLE (\w+)", retour))
    ajoutees = set(re.findall(r"ALTER TABLE (\w+) ADD COLUMN (\w+)", aller))
    assert ajoutees == set(re.findall(r"ALTER TABLE (\w+) DROP COLUMN (\w+)", retour))
    assert creees or ajoutees


@pytest.mark.parametrize("revision", _nouvelles())
def test_aucune_table_du_catalogue(monkeypatch, revision):
    touchees = set()
    for sql in _sql(monkeypatch, revision):
        touchees |= set(re.findall(
            r"(?:CREATE TABLE|DROP TABLE|ALTER TABLE|REFERENCES|\bON) (\w+)(?= ?[ (;])", sql))
    assert {t for t in touchees if CATALOGUE.search(t)} == set()
