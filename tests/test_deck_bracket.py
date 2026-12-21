"""Bracket d'un deck : le plancher calcule, et qui peut le corriger.

La base de test est un SQLite vide : la lecture des cartes sensibles se
verifie contre la base locale. Restent ici les seuils du calcul et le
controle d'acces de la correction manuelle.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from manamind.deck_bracket import bracket_from_names, bracket_summary, computed_bracket

DECK = "un-deck-quelconque"


# Ordre des arguments : Game Changers, mana rapide permanent, destruction
# massive de terrains, tours supplementaires.

def test_un_deck_sans_carte_sensible_est_en_bracket_2():
    assert computed_bracket(0, 0, 0, 0) == 2


def test_un_a_trois_game_changers_donnent_le_bracket_3():
    assert computed_bracket(1, 0, 0, 0) == 3
    assert computed_bracket(3, 0, 0, 0) == 3


def test_quatre_a_six_game_changers_donnent_le_bracket_4():
    assert computed_bracket(4, 0, 0, 0) == 4
    assert computed_bracket(6, 0, 0, 0) == 4


def test_un_septieme_game_changer_donne_le_bracket_5():
    assert computed_bracket(7, 0, 0, 0) == 5


def test_le_mana_rapide_permanent_est_interdit_en_bracket_3():
    assert computed_bracket(1, 1, 0, 0) == 4
    assert computed_bracket(3, 3, 0, 0) == 4
    assert computed_bracket(4, 4, 0, 0) == 5


def test_une_destruction_massive_de_terrains_donne_le_bracket_5():
    assert computed_bracket(0, 0, 1, 0) == 5


def test_plus_d_un_tour_supplementaire_donne_le_bracket_4():
    assert computed_bracket(0, 0, 0, 1) == 2
    assert computed_bracket(0, 0, 0, 2) == 4


def test_le_choix_manuel_passe_avant_le_calcul():
    flags = {"game_changers": ["Rhystic Study"], "fast_mana": [],
             "mass_land_denial": [], "extra_turns": []}
    summary = bracket_summary(flags, 1)
    assert summary == {"value": 1, "name": "Exhibition", "computed": 3, "manual": True}


def test_sans_choix_manuel_le_calcul_fait_foi():
    assert bracket_summary(None, None) == {
        "value": 2, "name": "Battlecruiser", "computed": 2, "manual": False}


def test_les_noms_d_une_liste_se_comptent_une_fois_et_sans_casse():
    sensibles = {
        "mox opal": frozenset({"game_changers", "fast_mana"}),
        "time warp": frozenset({"extra_turns"}),
        "rhystic study": frozenset({"game_changers"}),
    }
    assert bracket_from_names(["Rhystic Study", "rhystic study"], sensibles) == 3
    assert bracket_from_names(["Mox Opal", "Sol Ring"], sensibles) == 4
    assert bracket_from_names(["Time Warp", "Island"], sensibles) == 2


def test_corriger_le_bracket_exige_une_session(client: TestClient):
    r = client.post(f"/api/v2/decks/{DECK}/bracket", json={"bracket": 3})
    assert r.status_code == 401, f"Attendu 401, obtenu {r.status_code}: {r.text}"


def test_les_game_changers_compatibles_exigent_une_session(client: TestClient):
    r = client.get("/api/v2/game-changers?identity=WUB")
    assert r.status_code == 401, f"Attendu 401, obtenu {r.status_code}: {r.text}"
