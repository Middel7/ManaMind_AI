"""Modifier un exemplaire de sa collection : quantité, rangement, note."""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from manamind import collection_store
from manamind.routers import collection_v2

MOI = 1


@pytest.fixture
def exemplaire(monkeypatch):
    """Une ligne de collection annotée ; rend ce qu'elle contient après une modification."""
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fonctions(connexion, _):
        connexion.create_function("now", 0, lambda: "maintenant")

    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE user_collection (id INT, user_id INT, card_name TEXT,"
                          " quantity INT, location TEXT, note TEXT, updated_at TEXT)"))
        conn.execute(text("INSERT INTO user_collection VALUES"
                          " (1, 1, 'Counterspell', 3, 'Classeur rouge', 'Signée', '')"))
    monkeypatch.setattr(collection_store, "SessionLocal", sessionmaker(bind=engine))

    def modifier(**champs):
        collection_store.update_item(MOI, 1, **champs)
        with engine.connect() as conn:
            return tuple(conn.execute(text(
                "SELECT quantity, location, note FROM user_collection")).one())
    return modifier


def test_une_note_et_un_rangement_vides_s_effacent(exemplaire):
    assert exemplaire(quantity=3, location="", note="  ") == (3, None, None)


def test_un_champ_absent_ne_change_rien(exemplaire):
    assert exemplaire(quantity=2) == (2, "Classeur rouge", "Signée")
    assert exemplaire(quantity=2, location=None, note=" Rendue ") == (2, "Classeur rouge", "Rendue")


@pytest.mark.parametrize("notes, reunies", [
    (("Signée", None), "Signée"), ((None, "Pliée"), "Pliée"), (("", None), None),
    (("Signée", "Pliée"), "Signée ; Pliée"), (("Signée ; Pliée", "Pliée"), "Signée ; Pliée"),
])
def test_deux_lignes_reunies_gardent_leurs_deux_notes(notes, reunies):
    """Passer une carte dans l'état d'une autre effaçait sa note sans le dire."""
    assert collection_store._notes(*notes) == reunies


@pytest.mark.parametrize("quantite", ["", "beaucoup", -1, 10_000, 99_999_999_999, [2]])
def test_une_quantite_impossible_est_refusee_en_francais(client, monkeypatch, quantite):
    """Trop grande, elle répondait par une erreur du serveur, qui invitait à réessayer."""
    monkeypatch.setattr(collection_v2, "get_current_user", lambda mm_token: {"id": MOI})
    monkeypatch.setattr(collection_v2.store, "update_item",
                        lambda *_a, **_k: pytest.fail("rien ne devait s'écrire"))
    reponse = client.patch("/api/v2/collection/items/1", json={"quantity": quantite})
    assert (reponse.status_code, reponse.json()["error"]) == (
        400, "Indiquez une quantité entière, de 0 à 9 999.")
