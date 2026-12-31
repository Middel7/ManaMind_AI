"""Bracket d'un deck : le plancher calculé, et qui peut le corriger.

Les règles sont celles du 14 décembre 2026. La base de test est un SQLite vide :
la lecture des cartes sensibles se vérifie contre la base locale. Restent ici
les seuils du calcul et le contrôle d'accès de la correction manuelle.
"""
from __future__ import annotations

from itertools import product

import pytest
from fastapi.testclient import TestClient

from manamind import deck_bracket
from manamind.deck_bracket import (
    BRACKET_NAMES, FAST_MANA, FLAG_KEYS, MASS_LAND_DENIAL, bracket_detail, bracket_from_names,
    bracket_summary, computed_bracket, deck_brackets,
)

DECK = "un-deck-quelconque"


def _combos(*natures: str) -> dict:
    """L'entrée d'un deck dans `deck_combos`, avec ces combos détectés."""
    return {"state": "ok", "detected": [{"nature": nature} for nature in natures],
            "potential": [{"nature": "loop"}]}


def test_les_brackets_portent_leur_nom_officiel():
    assert BRACKET_NAMES == {1: "Exhibition", 2: "Battlecruiser", 3: "Clash",
                             4: "High-Power", 5: "Unlimited"}


# Ordre des arguments : Game Changers, mana rapide permanent, destruction
# massive de terrains, tours supplémentaires, combos à deux cartes.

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


def test_un_combo_a_deux_cartes_donne_le_bracket_4():
    assert computed_bracket(0, 0, 0, 0, 1) == 4
    # Le bracket 4 les admet tous : le nombre n'y change rien.
    assert computed_bracket(3, 0, 0, 1, 12) == 4


def test_un_combo_ne_fait_pas_descendre_un_deck():
    assert computed_bracket(7, 0, 0, 0, 1) == 5
    assert computed_bracket(0, 0, 1, 0, 1) == 5


def test_un_combo_qui_detruit_les_terrains_donne_le_bracket_5():
    assert bracket_summary(None, None, combos=_combos("loop", "win", "lock"))["value"] == 4
    assert bracket_summary(None, None, combos=_combos("loop", "land_denial"))["value"] == 5


def test_un_combo_seulement_possible_ne_releve_rien():
    assert bracket_summary(None, None, combos=_combos())["value"] == 2


def test_le_plus_exigeant_des_criteres_fait_le_bracket():
    """La fiche montre le plancher de chaque critère : le plus haut doit être le calcul."""
    for changers, fast, lands, turns, combos in product(
            (0, 1, 3, 4, 7), (0, 1, 3, 4), (0, 1), (0, 1, 2), ((), ("win",), ("land_denial",))):
        counts = dict(zip(FLAG_KEYS, (max(changers, fast), fast, lands, turns), strict=True))
        summary = bracket_summary({key: ["Une carte"] * count for key, count in counts.items()},
                                  None, combos=_combos(*combos), detail=True)
        assert summary["computed"] == max(summary["floors"].values()), (counts, combos)


def test_les_cartes_nommees_a_la_main_s_ecrivent_comme_on_les_cherche():
    """Un nom écrit autrement que dans le catalogue ne serait jamais reconnu, sans erreur."""
    for name in FAST_MANA | MASS_LAND_DENIAL:
        assert name == name.strip().lower() and "’" not in name
    assert len(FAST_MANA) == 12


def test_le_choix_manuel_passe_avant_le_calcul():
    flags = {"game_changers": ["Rhystic Study"], "fast_mana": [],
             "mass_land_denial": [], "extra_turns": []}
    summary = bracket_summary(flags, 1)
    assert summary == {"value": 1, "name": "Exhibition", "computed": 3, "manual": True}


def test_sans_choix_manuel_le_calcul_fait_foi():
    assert bracket_summary(None, None) == {
        "value": 2, "name": "Battlecruiser", "computed": 2, "manual": False}


def test_la_liste_et_la_fiche_donnent_le_meme_bracket(monkeypatch):
    flags = {"d1": {"game_changers": ["Rhystic Study"], "fast_mana": [],
                    "mass_land_denial": [], "extra_turns": []}}
    combos = {"d1": _combos("loop"), "d2": _combos(), "d3": _combos()}
    monkeypatch.setattr(deck_bracket, "deck_flags", lambda *_: flags)
    monkeypatch.setattr(deck_bracket, "deck_combos", lambda *_: combos)
    monkeypatch.setattr(deck_bracket, "manual_brackets", lambda *_: {"d3": 5})

    listed = deck_brackets(None, 1, ["d1", "d2", "d3"])
    assert [listed[deck_id]["value"] for deck_id in ("d1", "d2", "d3")] == [4, 2, 5]
    for deck_id, summary in listed.items():
        detail = bracket_detail(None, 1, deck_id)
        assert {key: detail[key] for key in summary} == summary
        assert detail["combos"] == combos[deck_id]


def test_les_noms_d_une_liste_se_comptent_une_fois_et_sans_casse():
    sensibles = {
        "mox opal": frozenset({"game_changers", "fast_mana"}),
        "time warp": frozenset({"extra_turns"}),
        "rhystic study": frozenset({"game_changers"}),
    }
    assert bracket_from_names(["Rhystic Study", "rhystic study"], sensibles) == 3
    assert bracket_from_names(["Mox Opal", "Sol Ring"], sensibles) == 4
    assert bracket_from_names(["Time Warp", "Island"], sensibles) == 2


@pytest.mark.parametrize("chemin", ["/api/v2/decks", f"/api/v2/decks/{DECK}"])
def test_lire_un_bracket_exige_une_session(client: TestClient, chemin):
    assert client.get(chemin).status_code == 401


def test_corriger_le_bracket_exige_une_session(client: TestClient):
    r = client.post(f"/api/v2/decks/{DECK}/bracket", json={"bracket": 3})
    assert r.status_code == 401, f"Attendu 401, obtenu {r.status_code}: {r.text}"


def test_les_game_changers_compatibles_exigent_une_session(client: TestClient):
    r = client.get("/api/v2/game-changers?identity=WUB")
    assert r.status_code == 401, f"Attendu 401, obtenu {r.status_code}: {r.text}"
