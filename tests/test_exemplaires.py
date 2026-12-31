"""Modifier un exemplaire de sa collection : quantité, état, rangement, note."""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from manamind import collection_store
from manamind.routers import collection_v2

MOI = 1


@pytest.fixture
def exemplaires(monkeypatch):
    """Trois Counterspell annotés, et un quatrième en bon état (ligne 2), sans rien.

    Rend la fonction qui modifie une ligne et relit toute la collection.
    """
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fonctions(connexion, _):
        connexion.create_function("now", 0, lambda: "maintenant")

    @event.listens_for(engine, "before_cursor_execute", retval=True)
    def _sans_verrou(_conn, _cursor, statement, parameters, _context, _many):
        return statement.replace("FOR UPDATE", ""), parameters

    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE user_collection (id INTEGER PRIMARY KEY, user_id INT, card_name TEXT,"
            " quantity INT, condition TEXT, location TEXT, note TEXT, set_code TEXT,"
            " collector_number TEXT, finish TEXT DEFAULT 'nonfoil', language TEXT DEFAULT 'en',"
            " scryfall_id TEXT, card_id INT, printing_id INT, updated_at TEXT)"))
        conn.execute(text(
            "INSERT INTO user_collection (user_id, card_name, quantity, condition, location, note)"
            " VALUES (1, 'Counterspell', 3, NULL, 'Classeur rouge', 'Signée'),"
            "        (1, 'Counterspell', 1, 'NM', NULL, NULL)"))
    monkeypatch.setattr(collection_store, "SessionLocal", sessionmaker(bind=engine))

    def modifier(ligne, **champs):
        collection_store.update_item(MOI, ligne, **champs)
        with engine.connect() as conn:
            return [tuple(row) for row in conn.execute(text(
                "SELECT quantity, condition, location, note FROM user_collection ORDER BY id"))]
    return modifier


@pytest.fixture
def exemplaire(exemplaires):
    """La seule ligne annotée ; rend ce qu'elle contient après une modification."""
    def modifier(**champs):
        quantite, _, rangement, note = exemplaires(1, **champs)[0]
        return quantite, rangement, note
    return modifier


def test_une_note_et_un_rangement_vides_s_effacent(exemplaire):
    assert exemplaire(quantity=3, location="", note="  ") == (3, None, None)


def test_un_champ_absent_ne_change_rien(exemplaire):
    assert exemplaire(quantity=2) == (2, "Classeur rouge", "Signée")
    assert exemplaire(quantity=2, location=None, note=" Rendue ") == (2, "Classeur rouge", "Rendue")


def test_changer_l_etat_change_aussi_la_note_et_le_rangement(exemplaires):
    assert exemplaires(1, condition="LP", note="", location=" Boîte ") == [
        (3, "LP", "Boîte", None), (1, "NM", None, None)]


@pytest.mark.parametrize("champs, attendu", [
    ({}, (4, None, "Classeur rouge", "Signée")),
    # La fenêtre envoie tous ses champs : vides, ils effaçaient ceux de l'autre ligne.
    ({"location": "", "note": ""}, (4, None, "Classeur rouge", "Signée")),
    ({"location": "Boîte", "note": "Pliée"},
     (4, None, "Classeur rouge ; Boîte", "Signée ; Pliée")),
    ({"location": "Classeur rouge", "note": "Signée", "quantity": 2},
     (5, None, "Classeur rouge", "Signée")),
])
def test_rejoindre_une_ligne_annotee_n_efface_rien(exemplaires, champs, attendu):
    """Passée dans le même état, la seconde ligne rejoint la première."""
    assert exemplaires(2, condition="", **champs) == [attendu]


def test_les_exemplaires_deplaces_perdent_la_note_qu_on_leur_retire(exemplaires):
    assert exemplaires(1, condition="NM", location="", note="") == [(4, "NM", None, None)]


@pytest.mark.parametrize("textes, reunis", [
    (("Signée ; Pliée", "Pliée"), "Signée ; Pliée"),
    (("Signée", "Signée ; Pliée"), "Signée ; Pliée"),
    # Cherchés l'un dans l'autre, le second disparaissait.
    (("Boîte 10", "Boîte 1"), "Boîte 10 ; Boîte 1"),
    (("Non signée", "signée"), "Non signée ; signée"),
])
def test_deux_textes_reunis_ne_se_perdent_ni_ne_se_repetent(textes, reunis):
    assert collection_store._together(*textes) == reunis


@pytest.mark.parametrize("quantite", ["", "beaucoup", -1, 10_000, 99_999_999_999, [2]])
def test_une_quantite_impossible_est_refusee_en_francais(client, monkeypatch, quantite):
    """Trop grande, elle répondait par une erreur du serveur, qui invitait à réessayer."""
    monkeypatch.setattr(collection_v2, "get_current_user", lambda mm_token: {"id": MOI})
    monkeypatch.setattr(collection_v2.store, "update_item",
                        lambda *_a, **_k: pytest.fail("rien ne devait s'écrire"))
    reponse = client.patch("/api/v2/collection/items/1", json={"quantity": quantite})
    assert (reponse.status_code, reponse.json()["error"]) == (
        400, "Indiquez une quantité entière, de 0 à 9 999.")
