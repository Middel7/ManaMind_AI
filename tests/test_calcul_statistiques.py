"""Le recalcul des statistiques, pendant lequel le site continue de les lire."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "mox_to_stats.py"


@pytest.fixture
def recalcul(monkeypatch):
    """Lance le script sur une base qui note ce qu'on lui demande, sans rien exécuter."""
    spec = importlib.util.spec_from_file_location("mox_to_stats", SCRIPT)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    journal: list[str] = []

    def execute(requete, valeurs=None):
        journal.append(" ".join(str(requete).split()))
        if valeurs:
            journal[-1] += f" {valeurs}"
        return SimpleNamespace(fetchall=lambda: [("Ezuri",), ("Talrand",)])

    monkeypatch.setattr(script, "_make_session", lambda _url: SimpleNamespace(
        execute=execute, commit=lambda: None, close=lambda: None))
    monkeypatch.setattr(script, "project_commander", lambda commandant, _session:
                        journal.append(f"calcule {commandant}") or {"decks": 1, "cards": 1})
    monkeypatch.setattr(script, "recompute_global_stats", lambda _session:
                        journal.append("fréquences globales") or 0)

    def lancer(*arguments):
        monkeypatch.setattr(sys, "argv", ["mox_to_stats.py", "--db", "sqlite://", *arguments])
        script.main()
        return journal

    return lancer


def test_les_commandants_disparus_ne_partent_qu_une_fois_les_autres_calcules(recalcul):
    """Tout vider d'abord laissait le site lire vingt minutes des tables à moitié remplies."""
    lus, *calculs, taux, courbes, fin = recalcul()
    assert lus.startswith("SELECT DISTINCT commander FROM deck_cards")
    assert calculs == ["calcule Ezuri", "calcule Talrand"]
    gardes = {"noms": ["Ezuri", "Talrand"]}
    for table, ordre in (("deck_stat_commander", taux), ("deck_stat_commander_curve", courbes)):
        assert ordre == (f"DELETE FROM {table} WHERE commander <> ALL(CAST(:noms AS text[]))"
                         f" {gardes}")
    assert fin == "fréquences globales"


def test_calculer_un_commandant_ne_retire_pas_les_autres(recalcul):
    assert recalcul("--commander", "Ezuri") == ["calcule Ezuri"]
