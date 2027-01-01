"""Retirer de la buylist une carte ajoutée sans deck, depuis un seul deck.

Une carte ajoutée sans deck vaut pour tous les decks. La retirer depuis la
vignette du deck A la faisait disparaître aussi pour le deck B : aucun lien
propre à A n'existait, et le retrait effaçait la carte entière.
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

CARTE = "Liliana the Faultless"


@pytest.fixture
def buylist(monkeypatch):
    """Le module buylist branché sur une base SQLite en mémoire."""
    from manamind import buylist as module

    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE user_buylist_pinned (
                user_id INTEGER, card_key TEXT, card_name TEXT,
                added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (user_id, card_key))
        """))
        conn.execute(text("""
            CREATE TABLE user_buylist_pinned_decks (
                user_id INTEGER, card_key TEXT, deck_id TEXT,
                added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (user_id, card_key, deck_id))
        """))
        conn.execute(text("""
            CREATE TABLE user_moxfield_decks (
                user_id INTEGER, deck_id TEXT, name TEXT, commander TEXT)
        """))
        conn.execute(text("""
            INSERT INTO user_moxfield_decks (user_id, deck_id, name)
            VALUES (1, 'deck-a', 'A'), (1, 'deck-b', 'B'), (1, 'deck-c', 'C'),
                   (2, 'deck-d', 'D')
        """))
        # Ajoutée sans deck : une ligne, aucun rattachement.
        conn.execute(text("""
            INSERT INTO user_buylist_pinned (user_id, card_key, card_name)
            VALUES (1, :key, :name)
        """), {"key": module._key(CARTE), "name": CARTE})
    monkeypatch.setattr(module, "SessionLocal", sessionmaker(bind=engine))
    return module, engine


def _etat(engine, module):
    with engine.connect() as conn:
        pinned = conn.execute(text(
            "SELECT count(*) FROM user_buylist_pinned WHERE card_key = :k"),
            {"k": module._key(CARTE)}).scalar()
        decks = {r[0] for r in conn.execute(text(
            "SELECT deck_id FROM user_buylist_pinned_decks WHERE card_key = :k"),
            {"k": module._key(CARTE)})}
    return pinned, decks


def test_retirer_du_deck_a_laisse_la_carte_au_deck_b(buylist):
    module, engine = buylist
    module.unpin_card(1, CARTE, "deck-a", keep_for=["deck-b"])
    assert _etat(engine, module) == (1, {"deck-b"})


def test_le_deck_retire_n_est_jamais_rattache(buylist):
    module, engine = buylist
    module.unpin_card(1, CARTE, "deck-a", keep_for=["deck-a", "deck-b", "deck-b"])
    assert _etat(engine, module) == (1, {"deck-b"})


def test_sans_autre_deck_la_carte_quitte_la_buylist(buylist):
    module, engine = buylist
    module.unpin_card(1, CARTE, "deck-a")
    assert _etat(engine, module) == (0, set())


def test_une_carte_deja_rattachee_garde_ses_decks(buylist):
    module, engine = buylist
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO user_buylist_pinned_decks (user_id, card_key, deck_id)
            VALUES (1, :k, 'deck-a'), (1, :k, 'deck-c')
        """), {"k": module._key(CARTE)})
    # Rattachée à A et C : B n'y est pas ajouté, seul A part.
    module.unpin_card(1, CARTE, "deck-a", keep_for=["deck-b"])
    assert _etat(engine, module) == (1, {"deck-c"})


@pytest.mark.parametrize("garde, reste", [
    (None, (0, set())), (["deck-b"], (1, {"deck-b", "deck-d"}))])
def test_un_deck_supprime_ne_retient_plus_la_carte(buylist, garde, reste):
    """Ajoutée pour un deck supprimé depuis, elle vaut pour tous : la retirer d'un autre ne
    la sortait jamais de la buylist. Le deck D n'existe que pour un autre compte."""
    module, engine = buylist
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO user_buylist_pinned_decks (user_id, card_key, deck_id)
            VALUES (1, :k, 'deck-d')
        """), {"k": module._key(CARTE)})
    assert module.pinned_decks(1, CARTE) == []
    module.unpin_card(1, CARTE, "deck-a", keep_for=garde)
    assert _etat(engine, module) == reste
