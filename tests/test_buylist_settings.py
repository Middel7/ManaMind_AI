"""Réglages de la liste d'achats : decks analysés, cartes masquées ou ajoutées.

Le calcul se vérifie dans test_buylist_calcul.py. Restent ici le contrôle
d'accès de chaque réglage, et ce que répond une demande incomplète.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from manamind import buylist
from manamind.routers import decks_v2


def test_lire_les_decks_analyses_exige_une_session(client: TestClient):
    r = client.get("/api/v2/buylist/decks")
    assert r.status_code == 401, f"Attendu 401, obtenu {r.status_code}: {r.text}"


def test_choisir_les_decks_analyses_exige_une_session(client: TestClient):
    r = client.put("/api/v2/buylist/decks", json={"excluded": []})
    assert r.status_code == 401, f"Attendu 401, obtenu {r.status_code}: {r.text}"


def test_ajouter_une_carte_exige_une_session(client: TestClient):
    r = client.post("/api/v2/buylist/pinned", json={"card_name": "Sol Ring"})
    assert r.status_code == 401, f"Attendu 401, obtenu {r.status_code}: {r.text}"


def test_retirer_une_carte_exige_une_session(client: TestClient):
    r = client.delete("/api/v2/buylist/pinned", params={"card_name": "Sol Ring"})
    assert r.status_code == 401, f"Attendu 401, obtenu {r.status_code}: {r.text}"


def test_lire_les_cartes_ajoutees_exige_une_session(client):
    assert client.get("/api/v2/buylist/pinned").status_code == 401


@pytest.mark.parametrize("methode, chemin", [
    ("GET", ""), ("GET", "/hidden"), ("POST", "/hidden"), ("DELETE", "/hidden?card_name=Sol+Ring"),
])
def test_la_liste_et_les_cartes_masquees_exigent_une_session(client, methode, chemin):
    assert client.request(methode, f"/api/v2/buylist{chemin}").status_code == 401


# ── Demandes incomplètes ─────────────────────────────────────────────────────

@pytest.fixture
def connecte(client, monkeypatch):
    monkeypatch.setattr(decks_v2, "_user", lambda _request: {"id": 1})
    return client


@pytest.mark.parametrize("methode, chemin, corps, refus", [
    ("POST", "hidden", {"card_name": "Sol Ring"}, "Indiquez la carte à masquer et ses decks."),
    ("POST", "hidden", {"deck_ids": ["a"]}, "Indiquez la carte à masquer et ses decks."),
    ("PUT", "decks", {}, "Indiquez la liste des decks à écarter."),
    ("POST", "pinned", {"card_name": "  "}, "Indiquez le nom de la carte à ajouter."),
])
def test_une_demande_incomplete_dit_ce_qui_manque(connecte, methode, chemin, corps, refus):
    r = connecte.request(methode, f"/api/v2/buylist/{chemin}", json=corps)
    assert (r.status_code, r.json()) == (400, {"error": refus})


@pytest.mark.parametrize("methode, chemin", [
    ("POST", "hidden"), ("PUT", "decks"), ("POST", "pinned")])
def test_une_demande_illisible_se_refuse(connecte, methode, chemin):
    r = connecte.request(methode, f"/api/v2/buylist/{chemin}", content="{")
    assert (r.status_code, r.json()) == (400, {"error": "Corps de requête illisible."})


def test_une_carte_que_le_catalogue_ignore_ne_s_ajoute_pas(connecte, monkeypatch):
    monkeypatch.setattr(buylist, "pin_card", lambda *_: None)
    r = connecte.post("/api/v2/buylist/pinned", json={"card_name": "Carte inventée"})
    assert (r.status_code, r.json()) == (404, {"error": "Carte inconnue : Carte inventée"})
