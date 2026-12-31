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
    """Lance le script sur une base qui note ce qu'on lui demande, sans rien exécuter.

    `lus` : les commandants que rend chaque lecture d'une table, la dernière valant
    pour les suivantes.
    """
    spec = importlib.util.spec_from_file_location("mox_to_stats", SCRIPT)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    journal: list[str] = []
    lus = {"deck_cards": [["Ezuri", "Talrand"]]}

    def execute(requete, valeurs=None):
        ordre = " ".join(str(requete).split())
        if not ordre.startswith("SELECT DISTINCT commander FROM "):
            journal.append(f"{ordre} {valeurs}" if valeurs else ordre)
            return None
        table = ordre.split()[4]
        journal.append(f"lit {table}")
        suite = lus.get(table, [[]])
        noms = suite.pop(0) if len(suite) > 1 else suite[0]
        return SimpleNamespace(fetchall=lambda: [(nom,) for nom in noms])

    monkeypatch.setattr(script, "_make_session", lambda _url: SimpleNamespace(
        execute=execute, commit=lambda: None, close=lambda: None))
    monkeypatch.setattr(script, "project_commander", lambda commandant, _session:
                        journal.append(f"calcule {commandant}") or {"decks": 1, "cards": 1})
    monkeypatch.setattr(script, "recompute_global_stats", lambda _session:
                        journal.append("fréquences globales") or 0)

    def lancer(*arguments, **lectures):
        lus.update(lectures)
        monkeypatch.setattr(sys, "argv", ["mox_to_stats.py", "--db", "sqlite://", *arguments])
        script.main()
        return journal

    lancer.journal = journal
    return lancer


TABLES = ("deck_stat_commander", "deck_stat_commander_curve")


def _retraits(*noms):
    condition = f"commander = ANY(CAST(:noms AS text[])) {{'noms': {[*noms]}}}"
    return [f"DELETE FROM {table} WHERE {condition}" for table in TABLES]


def test_les_commandants_disparus_ne_partent_qu_une_fois_les_autres_calcules(recalcul):
    """Tout vider d'abord laissait le site lire vingt minutes des tables à moitié remplies."""
    assert recalcul(deck_stat_commander=[["Ezuri", "Parti", "Talrand"]],
                    deck_stat_commander_curve=[["Ancien", "Ezuri"]]) == [
        "lit deck_cards", "calcule Ezuri", "calcule Talrand",
        "lit deck_stat_commander", "lit deck_stat_commander_curve", "lit deck_cards",
        *_retraits("Ancien", "Parti"), "fréquences globales"]


def test_un_commandant_collecte_pendant_le_calcul_garde_ses_statistiques(recalcul):
    """La liste des decks date alors du début : il passait pour disparu."""
    journal = recalcul(deck_cards=[["Ezuri"], ["Ezuri", "Nouveau"]],
                       deck_stat_commander=[["Ezuri", "Nouveau"]])
    assert [ordre for ordre in journal if ordre.startswith("DELETE")] == _retraits()


def test_sans_un_seul_deck_rien_n_est_efface(recalcul):
    """`deck_cards` n'est remplie que sur le poste de travail."""
    with pytest.raises(SystemExit, match="deck_cards est vide"):
        recalcul(deck_cards=[[]], deck_stat_commander=[["Ezuri"]])
    assert recalcul.journal == ["lit deck_cards"]


def test_calculer_un_commandant_ne_retire_pas_les_autres(recalcul):
    assert recalcul("--commander", "Ezuri") == ["calcule Ezuri"]
