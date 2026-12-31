"""Decks : créer, renommer, supprimer, et compter ce qui manque.

La base est un SQLite en mémoire, avec la fonction de PostgreSQL que ces routes
emploient. L'illustration et le bracket de la liste, écrits pour PostgreSQL seul, ne
se vérifient que sur la base locale.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from mtgdb.db.models.card import normalize_card_name
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from manamind import auth, collection_store, user_decks
from manamind.db import engine as base
from manamind.disponibilite import Inventaire
from manamind.routers import decks_v2

MOI, VOISIN = 1, 2


class Compte:
    """Le compte connecté, et sa base."""

    def __init__(self, client, engine) -> None:
        self.client, self.engine = client, engine
        self.id = MOI

    def ecrire(self, sql: str, **valeurs) -> None:
        with self.engine.begin() as conn:
            conn.execute(text(sql), valeurs)

    def lire(self, sql: str) -> list[tuple]:
        with self.engine.connect() as conn:
            return [tuple(ligne) for ligne in conn.execute(text(sql))]

    def deck(self, deck_id: str, nom: str, proprietaire: int = MOI, **cartes: int) -> None:
        self.ecrire("INSERT INTO user_moxfield_decks (user_id, deck_id, commander, name)"
                    " VALUES (:u, :d, 'Talrand', :n)", u=proprietaire, d=deck_id, n=nom)
        for carte, quantite in cartes.items():
            self.ecrire("INSERT INTO user_deck_cards (user_id, deck_id, commander, card_name,"
                        " quantity) VALUES (:u, :d, 'Talrand', :c, :q)",
                        u=proprietaire, d=deck_id, c=carte, q=quantite)

    def creer(self, **corps):
        return self.client.post("/api/v2/decks", json=corps)

    def cartes(self, deck_id: str) -> list[tuple]:
        return self.lire("SELECT card_name, quantity FROM user_deck_cards "
                         f"WHERE deck_id = '{deck_id}' ORDER BY card_name")


@pytest.fixture
def compte(client, monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fonctions(connexion, _):
        connexion.create_function("mm_normalize_name", 1, normalize_card_name)
        connexion.create_function("now", 0, lambda: "maintenant")
        connexion.create_function(
            "split_part", 3, lambda valeur, sep, n: (valeur.split(sep) + [""] * n)[n - 1])

    with engine.begin() as conn:
        for table in (
            "user_moxfield_decks (user_id INT, deck_id TEXT, moxfield_url TEXT, commander TEXT,"
            " name TEXT, locally_modified INT, UNIQUE (user_id, deck_id))",
            "user_deck_cards (id INTEGER PRIMARY KEY, user_id INT, deck_id TEXT, commander TEXT,"
            " card_name TEXT, quantity INT, UNIQUE (user_id, deck_id, card_name))",
            "user_collection (user_id INT, card_name TEXT, quantity INT, printing_id INT)",
            "user_opened_sets (user_id INT, set_code TEXT)",
            "scryfall_cards (id INT, name TEXT, normalized_name TEXT, color_identity TEXT,"
            " type_line TEXT)",
            "card_min_price (card_id INT, price REAL)",
            "user_deck_lead (user_id INT, deck_id TEXT, card_name TEXT, updated_at TEXT,"
            " UNIQUE (user_id, deck_id))",
        ):
            conn.execute(text(f"CREATE TABLE {table}"))
        for numero, (nom, couleurs) in enumerate({
            "Talrand, Sky Summoner": "U",
            "Okaun, Eye of Chaos": "R",
            "Zndrsplt, Eye of Wisdom": "U",
            "Esika, God of the Tree // The Prismatic Bridge": "GW",
            "Minsc & Boo, Timeless Heroes": "GR",
        }.items()):
            conn.execute(text("INSERT INTO scryfall_cards VALUES (:i, :n, :nn, :c, 'Creature')"),
                         {"i": numero, "n": nom, "nn": normalize_card_name(nom), "c": couleurs})

    sessions = sessionmaker(bind=engine)
    for module in (base, decks_v2, user_decks):
        monkeypatch.setattr(module, "SessionLocal", sessions)
    essai = Compte(client, engine)
    for module in (auth, decks_v2):
        monkeypatch.setattr(module, "get_current_user", lambda mm_token: {"id": essai.id})
    monkeypatch.setattr(collection_store, "_STATS_CACHE", {MOI: (0, {}), VOISIN: (0, {})})
    return essai


# ── Créer ────────────────────────────────────────────────────────────────────

def test_le_deck_cree_contient_son_commandant_sous_le_nom_du_catalogue(compte):
    reponse = compte.creer(commander="  talrand, sky summoner ")
    assert reponse.status_code == 200
    deck = reponse.json()
    assert deck["commander"] == deck["name"] == "Talrand, Sky Summoner"
    assert deck["color_identity"] == ["U"]
    assert compte.cartes(deck["deck_id"]) == [("Talrand, Sky Summoner", 1)]


def test_une_paire_de_commandants_reunit_leurs_couleurs(compte):
    deck = compte.creer(commander="Zndrsplt, Eye of Wisdom & Okaun, Eye of Chaos",
                        name="Pile ou face").json()
    # L'ordre alphabétique : celui sous lequel les decks publics sont rangés.
    assert deck["commander"] == "Okaun, Eye of Chaos & Zndrsplt, Eye of Wisdom"
    assert deck["name"] == "Pile ou face"
    assert deck["color_identity"] == ["U", "R"]
    assert compte.cartes(deck["deck_id"]) == [
        ("Okaun, Eye of Chaos", 1), ("Zndrsplt, Eye of Wisdom", 1)]


def test_une_esperluette_dans_un_nom_ne_fait_pas_deux_commandants(compte):
    deck = compte.creer(commander="Minsc & Boo, Timeless Heroes").json()
    assert compte.cartes(deck["deck_id"]) == [("Minsc & Boo, Timeless Heroes", 1)]
    assert deck["color_identity"] == ["R", "G"]


# ── Ses commandants ──────────────────────────────────────────────────────────

def _designer(compte, carte, mode, deck_id="a"):
    return compte.client.post(f"/api/v2/decks/{deck_id}/commander",
                              json={"card_name": carte, "mode": mode})


def test_un_commandant_ajoute_en_second_ne_devient_pas_le_principal(compte):
    compte.deck("a", "Pile ou face", **{"Zndrsplt, Eye of Wisdom": 1, "Okaun, Eye of Chaos": 1})
    _designer(compte, "Zndrsplt, Eye of Wisdom", "replace")
    reponse = _designer(compte, "Okaun, Eye of Chaos", "add").json()
    assert reponse["commander"] == "Okaun, Eye of Chaos & Zndrsplt, Eye of Wisdom"
    assert compte.lire("SELECT card_name FROM user_deck_lead") == [("Zndrsplt, Eye of Wisdom",)]


def test_un_nom_a_esperluette_ne_compte_que_pour_un_commandant(compte):
    duo = "Minsc & Boo, Timeless Heroes"
    compte.deck("a", "Héros", **{duo: 1, "Talrand, Sky Summoner": 1})
    assert _designer(compte, duo, "replace").json()["commanders"] == [duo]
    # Compté pour deux, il refusait tout second commandant.
    assert _designer(compte, "Talrand, Sky Summoner", "add").json()["commanders"] == [
        duo, "Talrand, Sky Summoner"]


def test_un_recto_verso_reste_principal_sous_l_ecriture_du_deck(compte):
    compte.deck("a", "Dieux", **{"Esika, God of the Tree": 1, "Okaun, Eye of Chaos": 1})
    _designer(compte, "Okaun, Eye of Chaos", "replace")
    _designer(compte, "Esika, God of the Tree", "add")
    choix = compte.client.post("/api/v2/decks/a/lead", json={"card_name": "Esika, God of the Tree"})
    assert choix.status_code == 200
    assert compte.lire("SELECT card_name FROM user_deck_lead") == [("Esika, God of the Tree",)]


@pytest.mark.parametrize("entier", [False, True])
def test_le_commandant_ne_se_retire_pas_de_sa_liste(compte, entier):
    """Il restait celui du deck, compté nulle part."""
    compte.deck("a", "Drakes", Talrand=1, Brainstorm=1)
    reponse = compte.client.post("/api/deck-card/remove",
                                 json={"deck_id": "a", "card_name": "Talrand", "all": entier})
    assert (reponse.status_code, reponse.json()["error"]) == (
        400, "« Talrand » commande ce deck. Changez d’abord de commandant, depuis la fiche du deck.")
    assert compte.cartes("a") == [("Brainstorm", 1), ("Talrand", 1)]


def test_la_liste_exportee_cite_chaque_carte_une_fois(compte):
    duo = "Minsc & Boo, Timeless Heroes"
    compte.deck("a", "Héros", **{duo: 1, "Brainstorm": 1})
    assert user_decks.get_deck_txt_content(MOI, duo, "a") == f"1 Brainstorm\n\n1 {duo}"
    # Un commandant que la liste oublie s'y ajoute.
    assert user_decks.get_deck_txt_content(MOI, "Talrand", "a") == (
        f"1 Brainstorm\n1 {duo}\n\n1 Talrand")


def test_un_commandant_que_le_catalogue_ignore_garde_son_nom(compte):
    deck = compte.creer(commander="Carte de la semaine prochaine").json()
    assert deck["commander"] == "Carte de la semaine prochaine"
    assert deck["color_identity"] == []


@pytest.mark.parametrize("corps", [{}, {"commander": "   "}, {"commander": " & "}])
def test_sans_commandant_rien_n_est_cree(compte, corps):
    reponse = compte.creer(**corps)
    assert (reponse.status_code, reponse.json()["error"]) == (
        400, "Choisissez d’abord un commandant.")
    assert compte.lire("SELECT * FROM user_moxfield_decks") == []


def test_deux_decks_peuvent_partager_un_commandant(compte):
    premier, second = (compte.creer(commander="Talrand, Sky Summoner").json() for _ in range(2))
    assert premier["deck_id"] != second["deck_id"]
    assert len(compte.lire("SELECT * FROM user_deck_cards")) == 2


# ── Renommer ─────────────────────────────────────────────────────────────────

def test_renommer_un_deck(compte):
    compte.deck("drakes", "Drakes")
    assert compte.client.post("/api/deck-rename/drakes",
                              json={"name": "  Drakes d’été "}).json() == {"ok": True}
    assert compte.lire("SELECT name FROM user_moxfield_decks") == [("Drakes d’été",)]


@pytest.mark.parametrize(("nom", "message"), [
    ("   ", "Donnez un nom à ce deck."),
    ("x" * 121, "Un nom de deck compte 120 caractères au plus."),
])
def test_un_nom_refuse_dit_pourquoi_et_ne_change_rien(compte, nom, message):
    compte.deck("drakes", "Drakes")
    reponse = compte.client.post("/api/deck-rename/drakes", json={"name": nom})
    assert (reponse.status_code, reponse.json()["error"]) == (400, message)
    assert compte.lire("SELECT name FROM user_moxfield_decks") == [("Drakes",)]


# ── Supprimer ────────────────────────────────────────────────────────────────

def test_supprimer_un_deck_ne_touche_pas_a_la_collection(compte):
    compte.deck("drakes", "Drakes", Opt=1)
    compte.deck("elfes", "Elfes", Forest=30)
    compte.ecrire("INSERT INTO user_collection VALUES (1, 'Opt', 2, NULL)")
    assert compte.client.delete("/api/moxfield-decks/drakes").json() == {"ok": True}
    assert compte.lire("SELECT deck_id FROM user_moxfield_decks") == [("elfes",)]
    assert compte.lire("SELECT card_name FROM user_deck_cards") == [("Forest",)]
    assert compte.lire("SELECT card_name, quantity FROM user_collection") == [("Opt", 2)]


def test_supprimer_deux_fois_le_dit(compte):
    compte.deck("drakes", "Drakes")
    compte.client.delete("/api/moxfield-decks/drakes")
    reponse = compte.client.delete("/api/moxfield-decks/drakes")
    assert (reponse.status_code, reponse.json()["error"]) == (404, "Deck introuvable")


# ── Cloisonnement et statistiques ────────────────────────────────────────────

def test_le_deck_d_un_autre_compte_n_existe_pas(compte):
    compte.deck("elfes", "Elfes", proprietaire=VOISIN, Forest=30)
    for reponse in (
        compte.client.post("/api/deck-rename/elfes", json={"name": "Pris"}),
        compte.client.delete("/api/moxfield-decks/elfes"),
        compte.client.get("/api/v2/decks/elfes/missing"),
        compte.client.post("/api/v2/decks/last", json={"deck_id": "elfes"}),
    ):
        assert (reponse.status_code, reponse.json()["error"]) == (404, "Deck introuvable")
    assert compte.lire("SELECT name FROM user_moxfield_decks") == [("Elfes",)]
    assert compte.cartes("elfes") == [("Forest", 30)]


@pytest.mark.parametrize("geste", [
    lambda c: c.creer(commander="Talrand, Sky Summoner"),
    lambda c: c.client.post("/api/deck-rename/drakes", json={"name": "Autre nom"}),
    lambda c: c.client.delete("/api/moxfield-decks/drakes"),
    lambda c: c.client.post("/api/deck-card/add", json={"deck_id": "drakes", "card_name": "Opt"}),
    lambda c: c.client.post("/api/deck-card/remove",
                            json={"deck_id": "drakes", "card_name": "Forest"}),
], ids=["creer", "renommer", "supprimer", "ajouter", "retirer"])
def test_le_tableau_de_bord_recompte_apres_chaque_geste(compte, geste):
    """Gardées une minute, ses statistiques comptaient encore le deck supprimé."""
    compte.deck("drakes", "Drakes", Forest=1)
    assert geste(compte).status_code == 200
    assert list(collection_store._STATS_CACHE) == [VOISIN]


@pytest.mark.parametrize(("methode", "chemin"), [
    ("get", "/api/v2/decks/cards-index"),
    ("get", "/api/v2/decks/drakes/missing"),
    ("post", "/api/v2/decks"),
    ("post", "/api/v2/decks/last"),
    ("post", "/api/deck-rename/drakes"),
    ("delete", "/api/moxfield-decks/drakes"),
])
def test_ces_routes_exigent_une_session(client, methode, chemin):
    assert getattr(client, methode)(chemin).status_code == 401


# ── Ce qui manque ────────────────────────────────────────────────────────────

def _ligne(nom: str, quantite: int = 1, prix: float | None = None) -> SimpleNamespace:
    return SimpleNamespace(card_name=nom, quantity=quantite, unit_price=prix)


def test_ce_qui_manque_se_compte_en_exemplaires():
    lignes = [_ligne("Sol Ring", 1, 1.5), _ligne("Forest", 30, 0.1),
              _ligne("Esika, God of the Tree // The Prismatic Bridge"), _ligne("Opt", 1, 0.2)]
    # Une Forêt pour trente, plus de Sol Ring qu'il n'en faut, et une carte recto
    # verso que la collection ne nomme que par sa face avant.
    inventaire = Inventaire({"sol ring": 3, "forest": 1, "esika, god of the tree": 1}, {})
    manquantes = decks_v2._missing(lignes, inventaire)
    assert manquantes == [{"card_name": "Forest", "quantity": 29, "unit_price": 0.1},
                          {"card_name": "Opt", "quantity": 1, "unit_price": 0.2}]


def test_ce_que_la_liste_compte_et_ce_qui_manque_font_le_deck_entier(compte):
    compte.deck("elfes", "Elfes", **{"Forest": 30, "Opt": 1, "Talrand, Sky Summoner": 1,
                                     "Esika, God of the Tree // The Prismatic Bridge": 1})
    compte.deck("drakes", "Drakes", Forest=2)
    compte.deck("ailleurs", "Ailleurs", proprietaire=VOISIN, Forest=9)
    compte.ecrire("INSERT INTO card_min_price VALUES (0, 2.5)")  # Talrand
    inventaire = Inventaire({"forest": 1, "talrand, sky summoner": 3,
                             "esika, god of the tree": 1}, {})
    with decks_v2.SessionLocal() as session:
        totaux = decks_v2._totals(session, MOI, inventaire)
    assert totaux == {"elfes": {"cards": 33, "owned": 3, "value": 2.5},
                      "drakes": {"cards": 2, "owned": 1, "value": 0}}
    lignes = [_ligne(nom, quantite) for nom, quantite in compte.cartes("elfes")]
    assert sum(m["quantity"] for m in decks_v2._missing(lignes, inventaire)) == 30


def test_un_compte_sans_deck_a_une_liste_vide(compte):
    # PostgreSQL refuse une liste de noms vide, que SQLite accepte : sans carte,
    # les prix ne doivent pas être demandés du tout.
    compte.ecrire("DROP TABLE card_min_price")
    with decks_v2.SessionLocal() as session:
        assert decks_v2._totals(session, MOI, Inventaire({}, {})) == {}


def test_rien_ne_manque_a_un_deck_complet():
    assert decks_v2._missing([_ligne("Opt")], Inventaire({"opt": 1}, {})) == []
