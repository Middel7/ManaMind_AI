"""Disponibilité : une seule règle pour dire ce qu'on possède, engage et suppose.

Le SQL du module tourne ici sur SQLite, avec les deux fonctions de PostgreSQL
qu'il emploie (mm_normalize_name et split_part) rejouées en Python.
"""
from __future__ import annotations

import pytest
from mtgdb.db.models.card import normalize_card_name
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from manamind import disponibilite
from manamind.disponibilite import Faits, Inventaire, cle, cle_sql, nom_sql


@pytest.fixture
def session(monkeypatch):
    monkeypatch.setattr(disponibilite, "_extensions", {})
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fonctions(connexion, _):
        connexion.create_function("mm_normalize_name", 1, normalize_card_name)
        connexion.create_function(
            "split_part", 3, lambda valeur, sep, n: (valeur.split(sep) + [""] * n)[n - 1])

    with engine.begin() as conn:
        for ddl in (
            "CREATE TABLE user_collection (user_id INT, card_name TEXT, quantity INT, printing_id INT)",
            "CREATE TABLE user_deck_cards (user_id INT, deck_id TEXT, card_name TEXT, quantity INT)",
            "CREATE TABLE user_moxfield_decks (user_id INT, deck_id TEXT)",
            "CREATE TABLE user_opened_sets (user_id INT, set_code TEXT)",
            "CREATE TABLE scryfall_cards (id INT, name TEXT, type_line TEXT)",
            "CREATE TABLE scryfall_card_printings (card_id INT, set_code TEXT, rarity TEXT,"
            " lang TEXT, digital INT)",
        ):
            conn.execute(text(ddl))
    with sessionmaker(bind=engine)() as s:
        yield s


def _collection(session, *lignes, uid=1):
    for nom, quantite, impression in lignes:
        session.execute(text("INSERT INTO user_collection VALUES (:u, :n, :q, :p)"),
                        {"u": uid, "n": nom, "q": quantite, "p": impression})


def _deck(session, deck_id, *cartes, uid=1, existe=True):
    if existe:
        session.execute(text("INSERT INTO user_moxfield_decks VALUES (:u, :d)"),
                        {"u": uid, "d": deck_id})
    for nom, quantite in cartes:
        session.execute(text("INSERT INTO user_deck_cards VALUES (:u, :d, :n, :q)"),
                        {"u": uid, "d": deck_id, "n": nom, "q": quantite})


def _extension(session, code, *cartes, uid=1):
    session.execute(text("INSERT INTO user_opened_sets VALUES (:u, :c)"), {"u": uid, "c": code})
    for i, (nom, rarete, type_line) in enumerate(cartes, start=1):
        numero = hash((code, i)) % 10_000
        session.execute(text("INSERT INTO scryfall_cards VALUES (:i, :n, :t)"),
                        {"i": numero, "n": nom, "t": type_line})
        session.execute(text("INSERT INTO scryfall_card_printings VALUES (:i, :c, :r, 'en', 0)"),
                        {"i": numero, "c": code.lower(), "r": rarete})


# ── Le statut ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("faits, statut, utilisable", [
    (Faits(possedees=3, utilisees=2), "free", True),
    (Faits(possedees=1, utilisees=1), "taken", False),
    # Plus de decks que d'exemplaires : engagée, jamais « moins une libre ».
    (Faits(possedees=1, utilisees=4), "taken", False),
    (Faits(supposee=True), "assumed", True),
    # Supposée mais déjà jouée ailleurs : reste à vérifier, plus à proposer.
    (Faits(supposee=True, utilisees=1), "assumed", False),
    (Faits(), "missing", False),
    # Collection vide : ne rien savoir n'est pas affirmer l'absence.
    (Faits(collection_renseignee=False), "unknown", False),
    (Faits(supposee=True, collection_renseignee=False), "assumed", True),
])
def test_un_seul_statut_par_carte(faits, statut, utilisable):
    assert faits.statut == statut
    assert faits.utilisable is utilisable
    assert faits.libres >= 0


def test_une_carte_supposee_n_est_jamais_comptee_comme_possedee():
    champs = Faits(supposee=True).champs()
    assert champs["owned"] == 0 and champs["free"] == 0
    assert champs["opened"] is True and champs["status"] == "assumed"


def test_un_exemplaire_confirme_prime_sur_la_supposition():
    assert Faits(possedees=1, supposee=True).statut == "free"
    assert Faits(possedees=1, utilisees=1, supposee=True).statut == "taken"


# ── La clé d'une carte ───────────────────────────────────────────────────────

def test_la_cle_se_replie_sur_la_face_avant_sans_accents():
    assert cle("Lim-Dûl's Vault") == "lim-dul's vault"
    assert cle("Sink into Stupor // Soporific Springs") == cle("sink into stupor ")
    assert cle(None) == ""


@pytest.mark.parametrize("ecriture", [
    "Heliod, the Radiant Dawn",
    "Heliod, the Radiant Dawn // Heliod, the Warped Eclipse",
    "Heliod, the Radiant Dawn / Heliod, the Warped Eclipse",
])
def test_la_base_lit_un_nom_comme_l_application(session, ecriture):
    """Une fiche, un retrait et un compte qui ne liraient pas « A / B » de la même
    façon annonceraient une carte possédée, puis la diraient absente."""
    cle_lue, nom_lu = session.execute(
        text(f"SELECT {cle_sql(':n')}, {nom_sql(':n')}"), {"n": ecriture}).one()
    assert cle_lue == cle(ecriture) == "heliod, the radiant dawn"
    # Le nom entier s'écrit comme dans le catalogue, seule forme que son index connaît.
    assert " / " not in nom_lu


# ── L'inventaire ─────────────────────────────────────────────────────────────

def test_trois_possedees_deux_utilisees_une_disponible(session):
    _collection(session, ("Sol Ring", 1, 10), ("Sol Ring", 2, 11))
    _deck(session, "a", ("Sol Ring", 1))
    _deck(session, "b", ("Sol Ring", 1))
    champs = Inventaire.charger(session, 1).champs("Sol Ring")
    assert (champs["owned"], champs["used"], champs["free"]) == (3, 2, 1)
    assert champs["status"] == "free"


def test_un_deck_engage_autant_de_terrains_que_sa_liste_en_cite(session):
    _collection(session, ("Forest", 12, None))
    _deck(session, "a", ("Forest", 8))
    _deck(session, "b", ("Forest", 9))
    inventaire = Inventaire.charger(session, 1)
    assert inventaire.faits("Forest").utilisees == 17
    assert inventaire.faits("Forest").statut == "taken"
    assert inventaire.decks("Forest") == {"a": 8, "b": 9}


def test_une_carte_double_face_se_reconnait_sous_ses_deux_ecritures(session):
    _collection(session, ("Sink into Stupor // Soporific Springs", 1, 5))
    _deck(session, "a", ("Sink into Stupor", 1))
    inventaire = Inventaire.charger(session, 1)
    for ecriture in ("Sink into Stupor", "Sink into Stupor // Soporific Springs"):
        assert inventaire.faits(ecriture).statut == "taken"


def test_un_deck_supprime_ne_retient_plus_ses_exemplaires(session):
    _collection(session, ("Rhystic Study", 1, 5))
    _deck(session, "parti", ("Rhystic Study", 1), existe=False)
    assert Inventaire.charger(session, 1).faits("Rhystic Study").statut == "free"


def test_les_exemplaires_sans_edition_se_comptent_a_part(session):
    _collection(session, ("Arcane Signet", 2, None), ("Arcane Signet", 1, 7))
    champs = Inventaire.charger(session, 1).champs("Arcane Signet")
    assert champs["owned"] == 3 and champs["unknown_printing"] == 2


def test_les_extensions_ouvertes_ne_supposent_que_communes_et_peu_communes(session):
    _collection(session, ("Sol Ring", 1, 1))
    _extension(session, "BLB",
               ("Carrot Cake", "common", "Artifact — Food"),
               ("Dazzling Denial", "uncommon", "Instant"),
               ("Season of Weaving", "mythic", "Sorcery"),
               ("Carrot Cake // Carrot Cake", "common", "Card // Card"))
    inventaire = Inventaire.charger(session, 1)
    assert inventaire.faits("Carrot Cake").statut == "assumed"
    assert inventaire.faits("Dazzling Denial").statut == "assumed"
    assert inventaire.faits("Season of Weaving").statut == "missing"


def test_sans_extension_ouverte_rien_n_est_suppose(session):
    _collection(session, ("Sol Ring", 1, 1))
    assert Inventaire.charger(session, 1).supposees() == {}


def test_une_collection_vide_ne_dit_pas_absente(session):
    _deck(session, "a", ("Sol Ring", 1))
    inventaire = Inventaire.charger(session, 1)
    assert inventaire.renseignee is False
    assert inventaire.faits("Sol Ring").statut == "unknown"


def test_les_comptes_ne_se_melangent_pas(session):
    _collection(session, ("Sol Ring", 1, 1), uid=2)
    _collection(session, ("Mana Crypt", 1, 1))
    assert Inventaire.charger(session, 1).faits("Sol Ring").statut == "missing"


def test_les_cartes_utilisables_melent_libres_et_supposees_sans_les_engagees(session):
    _collection(session, ("Sol Ring", 1, 1), ("Mana Crypt", 1, 2))
    _deck(session, "a", ("Mana Crypt", 1), ("Dazzling Denial", 1))
    _extension(session, "BLB",
               ("Carrot Cake", "common", "Artifact — Food"),
               ("Dazzling Denial", "uncommon", "Instant"))
    assert set(Inventaire.charger(session, 1).utilisables()) == {"sol ring", "carrot cake"}


def test_completer_ajoute_les_champs_a_chaque_carte(session):
    _collection(session, ("Sol Ring", 2, 1))
    cartes = Inventaire.charger(session, 1).completer(
        [{"card_name": "Sol Ring"}, {"card_name": "Mana Crypt"}])
    assert [c["status"] for c in cartes] == ["free", "missing"]


def test_le_contenu_des_extensions_n_est_relu_qu_une_fois(session):
    _extension(session, "BLB", ("Carrot Cake", "common", "Artifact — Food"))
    premier = disponibilite.cartes_des_extensions(session, ["BLB"])
    session.execute(text("DELETE FROM scryfall_card_printings"))
    # Même jeu d'extensions, casse et ordre indifférents : servi de mémoire.
    assert disponibilite.cartes_des_extensions(session, ["blb", " BLB "]) is premier
    assert disponibilite.cartes_des_extensions(session, []) == {}


def test_les_deux_ecritures_d_une_carte_dans_un_deck_n_engagent_qu_un_exemplaire(session):
    _collection(session, ("Invasion of New Phyrexia", 2, 5))
    _deck(session, "a", ("Invasion of New Phyrexia", 1),
          ("Invasion of New Phyrexia // Teferi Akosa of Zhalfir", 1))
    faits = Inventaire.charger(session, 1).faits("Invasion of New Phyrexia")
    assert (faits.utilisees, faits.libres, faits.nb_decks) == (1, 1, 1)


def test_la_barre_simple_de_certains_exports_designe_la_meme_carte(session):
    _collection(session, ("Heliod, the Radiant Dawn / Heliod, the Warped Eclipse", 1, 5))
    assert Inventaire.charger(session, 1).faits("Heliod, the Radiant Dawn").statut == "free"
    # Collée aux mots, la barre fait partie du nom.
    assert cle("Fire/Ice") == "fire/ice"


def test_deck_count_ne_se_confond_pas_avec_les_exemplaires_engages(session):
    _collection(session, ("Forest", 30, 1))
    _deck(session, "a", ("Forest", 8))
    _deck(session, "b", ("Forest", 9))
    champs = Inventaire.charger(session, 1).champs("Forest", "a")
    assert (champs["used"], champs["deck_count"], champs["deck_quantity"]) == (17, 2, 8)
    # Sans deck consulté, le champ est absent : zéro voudrait dire « pas dans ce deck ».
    assert "deck_quantity" not in Inventaire.charger(session, 1).champs("Forest")


def test_une_carte_numerique_n_est_jamais_supposee(session):
    _collection(session, ("Sol Ring", 1, 1))
    _extension(session, "BLB", ("A-Carrot Cake", "common", "Artifact — Food"))
    session.execute(text("UPDATE scryfall_card_printings SET digital = 1"))
    assert Inventaire.charger(session, 1).supposees() == {}


def test_les_cartes_se_rangent_par_statut_et_par_usage(session):
    _collection(session, ("Sol Ring", 3, 1), ("Mana Crypt", 1, 2), ("Rhystic Study", 1, None))
    _deck(session, "a", ("Sol Ring", 1), ("Mana Crypt", 1))
    _extension(session, "BLB", ("Carrot Cake", "common", "Artifact — Food"),
               ("Sol Ring", "uncommon", "Artifact"))
    inventaire = Inventaire.charger(session, 1)
    assert set(inventaire.cles_de_statut("free")) == {"sol ring", "rhystic study"}
    assert inventaire.cles_de_statut("taken") == ["mana crypt"]
    # Sol Ring est libre et jouée à la fois : les deux filtres la retiennent.
    assert set(inventaire.cles_en_deck(True)) == {"sol ring", "mana crypt"}
    assert inventaire.cles_en_deck(False) == ["rhystic study"]
    assert inventaire.bilan() == {"cards": 3, "free": 2, "taken": 1, "idle": 1,
                                  "assumed": 1, "unknown_printing": 1}
