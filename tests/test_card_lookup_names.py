"""Une carte se retrouve sous toutes les écritures de son nom."""
from __future__ import annotations

import re
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from manamind.card_commander_matcher import card_lookup_names
from manamind.disponibilite import Inventaire
from manamind.routers import collection_v2
from manamind.routers.collection_v2 import _motif, _saisie


def test_recto_verso_cherche_aussi_sa_face_avant():
    # Les decks scrapés n'en gardent que la face avant : sans elle, la page
    # « Dans quel commandant jouer cette carte ? » ne trouvait rien.
    assert card_lookup_names("Wandering Archaic // Explore the Vastlands") == [
        "Wandering Archaic // Explore the Vastlands", "Wandering Archaic",
    ]


def test_carte_simple_un_seul_nom():
    assert card_lookup_names("  Sol Ring ") == ["Sol Ring"]


# ── Recherche d'un nom imprimé ───────────────────────────────────────────────

def _trouve(tape: str, imprime: str) -> bool:
    return re.search(_motif(_saisie(tape)), imprime, re.IGNORECASE) is not None


@pytest.mark.parametrize("tape, imprime", [
    ("cœur de kiran", "Cœur de Kiran"),
    ("coeur de kiran", "Cœur de Kiran"),
    ("cœur de kiran", "Coeur de Kiran"),
    ("oeil", "Œil d'Ugin"),
    ("l’ur-dragon", "L'Ur-Dragon"),
    ("fiole d’ether", "Fiole d'Éther"),
    ("æther vial", "Aether Vial"),
    ("foret", "Forêt"),
    ("Forêt", "Foret"),
    ("wohlrajh", "Wöhlrajh le déchu"),
    ("anduril", "Andúril, flamme de l'Ouest"),
    ("  sol   ring ", "Sol Ring"),
    ("invocation : titan", "Invocation\u00a0: Titan"),
    ("invocation\u00a0: titan", "Invocation : Titan"),
    ("e\u0301clair", "Éclair"),         # l'accent à part, tel que macOS l'écrit
    ("太陽", "太陽の指輪"),
])
def test_un_nom_se_retrouve_comme_on_le_tape(tape, imprime):
    assert _trouve(tape, imprime)


@pytest.mark.parametrize("tape, imprime", [
    ("100%", "100 Ways"), ("a_b", "Arbor"), (".*", "Sol Ring"), ("sol|ring", "Sol Ring"),
    ("(", "Sol Ring"), ("so[l", "Sol Ring"), ("\\w", "Sol Ring"),
])
def test_ce_qui_est_tape_n_agit_jamais_comme_une_expression(tape, imprime):
    assert not _trouve(tape, imprime)


@pytest.mark.parametrize("tape", ["oei", "aei", "l’e"])
def test_trois_lettres_restent_a_la_portee_de_l_index(tape):
    # Une ligature ou une apostrophe courbe ne laisserait à l'index que deux lettres.
    motif = _motif(_saisie(tape))
    assert "œ" not in motif and "æ" not in motif and "’" not in motif


def test_la_recherche_exige_une_session(client: TestClient):
    assert client.get("/api/v2/cards/suggest?q=sol").status_code == 401


def test_la_recherche_dit_quelles_cartes_sont_des_game_changers(client: TestClient, monkeypatch):
    """Ses résultats se dessinent tels quels : sans ce champ, aucun n'avait sa pastille."""
    colonnes = dict.fromkeys(("printed_name", "scryfall_id", "set_code", "collector_number",
                              "rarity", "image_small", "image_normal", "type_line", "mana_cost",
                              "mana_value", "color_identity"))
    lignes = [SimpleNamespace(**colonnes, name=nom, game_changer=marque)
              for nom, marque in (("Mystical Tutor", True), ("Idyllic Tutor", False))]
    lues = []

    class Base:
        def execute(self, requete, *_):
            lues.append(str(requete))
            return SimpleNamespace(fetchall=lambda: lignes)

    monkeypatch.setattr(collection_v2, "_user", lambda _: {"id": 1})
    monkeypatch.setattr(collection_v2, "SessionLocal", lambda: nullcontext(Base()))
    monkeypatch.setattr(collection_v2.Inventaire, "charger", lambda *_: Inventaire({}, {}))
    cartes = client.get("/api/v2/cards/suggest?q=tutor").json()["cards"]
    assert [(carte["name"], carte["game_changer"]) for carte in cartes] == [
        ("Mystical Tutor", True), ("Idyllic Tutor", False)]
    assert "c.game_changer" in lues[0]
