"""Decks préconstruits : lecture des fichiers MTGJSON, ajout et routes protégées."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from manamind import collection_store, precons
from manamind.precons import card_key, deck_weights, parse_deck, precon_weight
from manamind.routers import precons as routes


def _card(name: str, *, count: int = 1, foil: bool = False, subtypes: list | None = None,
          sid: str = "00000000-0000-0000-0000-000000000000") -> dict:
    return {"name": name, "count": count, "isFoil": foil, "setCode": "dsc",
            "number": "7", "subtypes": subtypes or [],
            "identifiers": {"scryfallId": sid}}


def test_un_deck_mtgjson_garde_commandant_cartes_et_jetons():
    deck = parse_deck({
        "name": "Death Toll", "code": "DSC", "releaseDate": "2024-09-27",
        "commander": [_card("Winter, Cynical Opportunist", foil=True)],
        "mainBoard": [_card("Sol Ring"), _card("Swamp", count=10)],
        "tokens": [_card("Insect", count=2)],
    })

    assert deck["set_code"] == "DSC"
    assert [c["name"] for c in deck["commanders"]] == ["Winter, Cynical Opportunist"]
    assert deck["commanders"][0]["is_foil"] is True
    assert sum(c["quantity"] for c in deck["main"]) == 11
    assert deck["tokens"][0]["zone"] == "token"


def test_carte_reversible_ramenee_a_son_nom():
    # Les Secret Lair réversibles s'écrivent « Sol Ring // Sol Ring » chez
    # MTGJSON : aucun écran ne reconnaîtrait ce nom.
    deck = parse_deck({
        "name": "Raining Cats and Dogs", "code": "SLD",
        "commander": [_card("Rin and Seri, Inseparable // Rin and Seri, Inseparable")],
        "mainBoard": [_card("Sol Ring // Sol Ring"), _card("Fire // Ice")],
    })

    assert deck["commanders"][0]["name"] == "Rin and Seri, Inseparable"
    assert [c["name"] for c in deck["main"]] == ["Sol Ring", "Fire // Ice"]


def test_trop_de_commandants_la_boite_decide():
    # Une boîte qui propose trois commandants au choix : celui mis en avant
    # reste commandant, les autres rejoignent le deck.
    deck = parse_deck({
        "name": "Trio", "code": "XXX",
        "commander": [_card("A"), _card("B"), _card("C")],
        "displayCommander": [_card("B")],
        "mainBoard": [_card("Sol Ring")],
    })

    assert [c["name"] for c in deck["commanders"]] == ["B"]
    assert {c["name"] for c in deck["main"]} == {"Sol Ring", "A", "C"}


def test_paire_de_commandants_conservee():
    deck = parse_deck({
        "name": "Paire", "code": "XXX",
        "commander": [_card("Rose Tyler"), _card("The Tenth Doctor")],
        "mainBoard": [],
    })
    assert len(deck["commanders"]) == 2


def test_liste_des_precons_exige_une_session(client: TestClient):
    assert client.get("/api/precons").status_code == 401


def test_ajout_d_un_precon_exige_une_session(client: TestClient):
    r = client.post("/api/precons/DeathToll_DSC/add", json={"add_to_collection": True})
    assert r.status_code == 401


def test_la_page_des_precons_est_servie(client: TestClient):
    r = client.get("/decks/precons")
    assert r.status_code == 200
    assert "EDHREC" not in r.text


@pytest.fixture
def boite(client, monkeypatch):
    """Une boîte de treize cartes et deux jetons, prête à être ajoutée par le compte 1."""
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    with engine.begin() as conn:
        for table in (
            "precon_decks (id TEXT, name TEXT, commander TEXT)",
            "precon_deck_cards (id INTEGER PRIMARY KEY, precon_id TEXT, zone TEXT, card_name TEXT,"
            " scryfall_id TEXT, set_code TEXT, collector_number TEXT, quantity INT, is_foil INT)",
            "user_moxfield_decks (user_id INT, deck_id TEXT, moxfield_url TEXT, commander TEXT,"
            " name TEXT, UNIQUE (user_id, deck_id))",
            "user_deck_cards (user_id INT, deck_id TEXT, commander TEXT, card_name TEXT,"
            " quantity INT, UNIQUE (user_id, deck_id, card_name))",
        ):
            conn.execute(text(f"CREATE TABLE {table}"))
        conn.execute(text("INSERT INTO precon_decks VALUES ('Marais_XXX', 'Le marais', 'Winter')"))
        for zone, nom, impression, quantite, foil in (
            ("commander", "Winter", "w1", 1, 1), ("main", "Sol Ring", "s1", 1, 0),
            ("main", "Swamp", "m1", 6, 0), ("main", "Swamp", "m2", 5, 0),
            ("token", "Insect", "j1", 2, 0),
        ):
            conn.execute(text("INSERT INTO precon_deck_cards"
                              " VALUES (NULL, 'Marais_XXX', :z, :n, :s, 'XXX', '1', :q, :f)"),
                         {"z": zone, "n": nom, "s": impression, "q": quantite, "f": foil})

    recues: list[dict] = []

    def bulk_add(user_id, entries, *, session):
        recues.extend(entries)
        return {"copies": sum(e["quantity"] for e in entries), "unknown": ["Sol Ring"]}

    # `::text` et l'écriture groupée de la collection sont propres à PostgreSQL.
    monkeypatch.setattr(precons, "_set_aside_tokens",
                        lambda session, user_id, deck_id, lines: recues.extend(
                            {"jeton": ln.card_name, "quantity": ln.quantity} for ln in lines))
    monkeypatch.setattr(precons, "SessionLocal", sessionmaker(bind=engine))
    monkeypatch.setattr(collection_store, "bulk_add", bulk_add)
    monkeypatch.setattr(collection_store, "_STATS_CACHE", {1: (0, {})})
    monkeypatch.setattr(routes, "get_current_user", lambda mm_token: {"id": 1})

    def ajouter(**corps):
        return client.post("/api/precons/Marais_XXX/add", json=corps)

    def lire(sql):
        with engine.connect() as conn:
            return [tuple(ligne) for ligne in conn.execute(text(sql))]

    return SimpleNamespace(ajouter=ajouter, lire=lire, recues=recues)


def test_un_precon_ajoute_devient_un_deck_sans_toucher_a_la_collection(boite):
    reponse = boite.ajouter().json()
    assert (reponse["name"], reponse["cards"], reponse["collection_copies"]) == ("Le marais", 13, 0)
    assert boite.lire("SELECT deck_id, commander, name FROM user_moxfield_decks") == [
        (reponse["deck_id"], "Winter", "Le marais")]
    # Une ligne par nom, commandant compris ; les jetons ne sont pas des cartes du deck.
    assert boite.lire("SELECT card_name, quantity FROM user_deck_cards ORDER BY card_name") == [
        ("Sol Ring", 1), ("Swamp", 11), ("Winter", 1)]
    assert boite.recues == []
    assert collection_store._STATS_CACHE == {}


def test_la_boite_entre_en_collection_avec_ses_impressions_et_ses_foils(boite):
    reponse = boite.ajouter(add_to_collection=True).json()
    assert (reponse["collection_copies"], reponse["unknown_edition"]) == (13, 1)
    assert [(e["name"], e["quantity"], e["scryfall_id"], e["finish"])
            for e in boite.recues if "name" in e] == [
        ("Winter", 1, "w1", "foil"), ("Sol Ring", 1, "s1", "nonfoil"),
        ("Swamp", 6, "m1", "nonfoil"), ("Swamp", 5, "m2", "nonfoil")]
    assert [e for e in boite.recues if "jeton" in e] == [{"jeton": "Insect", "quantity": 2}]


def test_un_precon_inconnu_n_ajoute_rien(client, boite):
    reponse = client.post("/api/precons/Inconnu_XXX/add", json={"add_to_collection": True})
    assert (reponse.status_code, reponse.json()["error"]) == (404, "Deck préconstruit introuvable")
    assert boite.lire("SELECT * FROM user_moxfield_decks") == []


def test_import_texte_vise_le_deck_cree_et_regroupe_les_doublons(monkeypatch):
    """Un deck importé ne doit plus écraser un ancien deck du même commandant."""
    import manamind.user_decks as user_decks
    from manamind.routers.import_deck import _save_to_deck

    calls: dict = {}
    monkeypatch.setattr(user_decks, "save_deck_for_user", lambda **kw: calls.update(save=kw))
    monkeypatch.setattr(user_decks, "set_deck_cards", lambda **kw: calls.update(cards=kw))

    entries = [
        SimpleNamespace(canonical_name="Forest", raw_name="Forest", quantity=10),
        SimpleNamespace(canonical_name="Forest", raw_name="Forest", quantity=5),
        SimpleNamespace(canonical_name="Sol Ring", raw_name="Sol Ring", quantity=1),
    ]
    imported, skipped, errors = _save_to_deck(1, "Omnath", "Mon deck", entries)

    assert errors == []
    assert calls["cards"]["deck_id"] == calls["save"]["deck_id"]
    assert dict(calls["cards"]["cards"]) == {"Forest": 15, "Sol Ring": 1}


def test_un_deck_retravaille_compte_plein_une_copie_du_precon_presque_plus():
    assert precon_weight(0.10) == 1.0
    assert precon_weight(0.30) == 1.0
    assert precon_weight(0.50) == pytest.approx(0.55)
    assert precon_weight(0.70) == 0.10
    assert precon_weight(1.00) == 0.10


def test_un_deck_se_mesure_au_precon_dont_il_est_le_plus_proche():
    boite = {card_key(n) for n in ("Sol Ring", "Isolated Chapel", "Dusk // Dawn", "Skullclamp")}
    reimpression = {"sol ring", "nomad outpost"}
    decks = {
        "copie": {"sol ring", "isolated chapel", "dusk", "skullclamp"},
        "perso": {"swords to plowshares", "smothering tithe"},
        "reimp": {"sol ring", "nomad outpost"},
    }

    weights = deck_weights(decks, [boite, reimpression])

    assert weights == {"copie": 0.10, "perso": 1.0, "reimp": 0.10}
    assert deck_weights(decks, []) == {"copie": 1.0, "perso": 1.0, "reimp": 1.0}
