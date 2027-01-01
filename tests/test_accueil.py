"""Accueil : ce qu'il annonce est vrai, et se retrouve là où ses liens mènent.

Les calculs sont purs et tournent sans base. La lecture d'un compte passe par
SQLite, avec les deux fonctions de PostgreSQL qu'elle emploie rejouées en
Python ; le catalogue et les statistiques sont remplacés par un jeu d'essai.
"""
from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from mtgdb.db.models.card import normalize_card_name
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from manamind import accueil, disponibilite
from manamind.nouveautes import compacte
from manamind.recommandations import Commandant, Referentiel, parties
from manamind.routers import dashboard

EZURI = {"deck_id": "ezuri", "name": "Elfes", "commander": "Ezuri, Renegade Leader"}
TALRAND = {"deck_id": "talrand", "name": "Drakes", "commander": "Talrand, Sky Summoner"}


def _cles(*noms):
    return {compacte(nom) for nom in noms}


def _carte(nom, couleurs="", legale=True):
    return SimpleNamespace(nom=nom, identite=frozenset(couleurs), legale=legale)


# ── Quelle carte irait à quel deck ───────────────────────────────────────────

def test_le_seuil_se_compare_au_taux_affiche():
    taux = {"ezuri": [("Bastion Protector", 20.0), ("Mikaeus, the Lunarch", 19.96),
                      ("Thalia's Lieutenant", 19.9)]}
    couples = accueil.rapprocher([EZURI], {}, taux, _cles(
        "Bastion Protector", "Mikaeus, the Lunarch", "Thalia's Lieutenant"), 20.0)
    # 19,96 % s'affiche « 20 % » : la carte ne peut pas manquer d'une liste qui y commence.
    assert [(cle, part) for _, cle, part in couples] == [
        ("bastionprotector", 20.0), ("mikaeusthelunarch", 20.0)]


def test_ni_carte_du_deck_ni_terrain_de_base():
    taux = {"ezuri": [("Plains", 98.0), ("Sol Ring", 90.0), ("Bastion Protector", 60.0)]}
    couples = accueil.rapprocher([EZURI], {"ezuri": _cles("Sol Ring")}, taux,
                                 _cles("Plains", "Sol Ring", "Bastion Protector"), 20.0)
    assert [cle for _, cle, _ in couples] == ["bastionprotector"]


def test_une_carte_se_reconnait_sous_toutes_ses_ecritures():
    taux = {"ezuri": [("Summon:Ixion", 40.0), ("Summon: Ixion", 30.0),
                      ("Bilbo, Luckwearer", 25.0), ("Esika, God of the Tree", 22.0)]}
    couples = accueil.rapprocher(
        [EZURI], {"ezuri": _cles("Esika, God of the Tree // The Prismatic Bridge")}, taux,
        _cles("Summon: Ixion", "Bilbo, Luckwearer // Burglar's Plot", "Esika, God of the Tree"),
        20.0)
    # Une ligne par carte, au taux de sa première citation ; Esika est déjà dans le deck.
    assert [(cle, part) for _, cle, part in couples] == [
        ("summonixion", 40.0), ("bilboluckwearer", 25.0)]


def test_un_deck_sans_repere_ne_propose_rien():
    assert accueil.rapprocher([EZURI], {}, {}, _cles("Sol Ring"), 0) == []


def test_un_seul_exemplaire_libre_n_ameliore_qu_un_deck():
    noms = {"solring": "Sol Ring", "arcanesignet": "Arcane Signet"}
    resultat = accueil.ameliorations(
        [(EZURI, "solring", 80.0), (TALRAND, "solring", 70.0), (TALRAND, "arcanesignet", 60.0)],
        {"solring": 1, "arcanesignet": 5}, noms)
    # Deux ajouts réalisables ensemble, pour trois possibles.
    assert (resultat["count"], resultat["cards"]) == (2, 2)
    # Chaque deck garde pourtant toutes ses cartes, celles que montre son lien.
    assert [(deck["name"], deck["count"]) for deck in resultat["decks"]] == [
        ("Drakes", 2), ("Elfes", 1)]
    assert resultat["decks"][0]["href"] == "/analyse?deck=talrand&own=free&min=20#ajouter"


def test_un_identifiant_de_deck_ne_casse_pas_son_lien():
    deck = {**EZURI, "deck_id": "a&b #1"}
    lien = accueil.ameliorations([(deck, "x", 50.0)], {"x": 1}, {"x": "X"})["decks"][0]["href"]
    assert lien == "/analyse?deck=a%26b%20%231&own=free&min=20#ajouter"


def test_une_carte_va_au_deck_ou_elle_est_la_plus_jouee():
    lignes = accueil.meilleurs_decks(
        [(EZURI, "a", 12.0), (TALRAND, "a", 35.0), (EZURI, "b", 40.0)], {"a": "A", "b": "B"},
        {deck["deck_id"]: accueil.Repere(deck["commander"], frozenset())
         for deck in (EZURI, TALRAND)})
    assert [(c["card_name"], c["deck_name"], c["inclusion_rate"]) for c in lignes] == [
        ("B", "Elfes", 40.0), ("A", "Drakes", 35.0)]


def test_une_carte_supposee_dans_deux_decks_compte_une_fois():
    nombre, decks = accueil.supposees_par_deck(
        [EZURI, TALRAND], {"ezuri": {"a", "b", "z"}, "talrand": {"b"}}, {"a", "b", "c"})
    assert nombre == 2
    assert [(deck["name"], deck["count"]) for deck in decks] == [("Elfes", 2), ("Drakes", 1)]


# ── Un compte entier ─────────────────────────────────────────────────────────

class Compte:
    """Un compte d'essai : sa collection, ses decks, et ce qu'en disent les decks publics."""

    def __init__(self, session):
        self.session = session
        self.taux: dict[str, list[tuple[str, float]]] = {}
        self.publics: dict[str, int] = {}   # decks publics d'un commandant, mille à défaut
        self.cartes: dict[str, SimpleNamespace] = {}
        self.recentes: dict[str, tuple[str, set[str]]] = {}
        self.ecartes: set[str] = set()

    def referentiel(self):
        return Referentiel(self.cartes, {
            parties(nom): Commandant(nom, self.publics.get(nom, 1000)) for nom in self.taux})

    def possede(self, *noms, quantite=1, edition=7):
        for nom in noms:
            self.cartes.setdefault(compacte(nom), _carte(nom))
            self.session.execute(text("INSERT INTO user_collection VALUES (1, :n, :q, :p)"),
                                 {"n": nom, "q": quantite, "p": edition})

    def deck(self, deck, *cartes):
        self.session.execute(text("INSERT INTO user_moxfield_decks VALUES (1, :d, :n, :c)"),
                             {"d": deck["deck_id"], "n": deck["name"], "c": deck["commander"]})
        for nom in cartes:
            self.session.execute(text("INSERT INTO user_deck_cards VALUES (1, :d, :n, 1)"),
                                 {"d": deck["deck_id"], "n": nom})

    def ouvre(self, code, *communes):
        self.session.execute(text("INSERT INTO user_opened_sets VALUES (1, :c)"), {"c": code})
        for numero, nom in enumerate(communes, start=1):
            self.cartes.setdefault(compacte(nom), _carte(nom))
            self.session.execute(text("INSERT INTO scryfall_cards VALUES (:i, :n, 'Creature')"),
                                 {"i": numero, "n": nom})
            self.session.execute(
                text("INSERT INTO scryfall_card_printings VALUES (:i, :c, 'common', 'en', 0)"),
                {"i": numero, "c": code})

    def actions(self):
        return accueil.actions(self.session, 1)


@pytest.fixture
def compte(monkeypatch):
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
            "CREATE TABLE user_collection (user_id INT, card_name TEXT, quantity INT,"
            " printing_id INT)",
            "CREATE TABLE user_deck_cards (user_id INT, deck_id TEXT, card_name TEXT,"
            " quantity INT)",
            "CREATE TABLE user_moxfield_decks (user_id INT, deck_id TEXT, name TEXT,"
            " commander TEXT)",
            "CREATE TABLE user_opened_sets (user_id INT, set_code TEXT)",
            "CREATE TABLE scryfall_cards (id INT, name TEXT, type_line TEXT)",
            "CREATE TABLE scryfall_card_printings (card_id INT, set_code TEXT, rarity TEXT,"
            " lang TEXT, digital INT)",
        ):
            conn.execute(text(ddl))

    with sessionmaker(bind=engine)() as session:
        essai = Compte(session)
        monkeypatch.setattr(accueil, "taux_par_commandant",
                            lambda _session, commandants, _seuil:
                            {c: essai.taux[c] for c in commandants if c in essai.taux})
        monkeypatch.setattr(accueil, "referentiel", lambda _session: essai.referentiel())
        monkeypatch.setattr(accueil, "_cartes_recentes", lambda _session: essai.recentes)
        monkeypatch.setattr(accueil, "_excluded", lambda _session, _user_id: essai.ecartes)
        yield essai


def _points(resultat):
    return {point["key"]: point for point in resultat["checks"]}


def test_seule_une_carte_possedee_et_libre_est_une_amelioration(compte):
    compte.possede("Sol Ring", "Bastion Protector", "Swords to Plowshares")
    compte.ouvre("lci", "Captivating Vampire")
    compte.deck(EZURI)
    compte.deck(TALRAND, "Swords to Plowshares")
    compte.taux = {EZURI["commander"]: [
        ("Swords to Plowshares", 90.0),     # possédée, mais prise par les Drakes
        ("Captivating Vampire", 80.0),      # supposée : à vérifier, pas disponible
        ("Path to Exile", 70.0),            # absente
        ("Sol Ring", 60.0), ("Bastion Protector", 15.0)]}
    resultat = compte.actions()
    assert resultat["upgrades"]["count"] == 1
    assert [c["card_name"] for c in resultat["upgrades"]["decks"][0]["cards"]] == ["Sol Ring"]


@pytest.mark.parametrize("commandant, cite", [
    ("Ezuri, Renegade Leader", "Ezuri, Renegade Leader"),
    ("Atraxa, Praetors' Voice", "Atraxa, Praetors'Voice"),
    ("Dark Leo & Shredder", "Dark Leo &Shredder"),      # une seule carte
])
def test_son_commandant_ne_s_ajoute_pas_a_un_deck(compte, commandant, cite):
    # Sa liste l'oublie, et les statistiques l'écrivent à leur façon.
    compte.possede(commandant, "Sol Ring")
    compte.deck({**EZURI, "commander": commandant})
    compte.recentes = {compacte(commandant): (commandant, set())}
    compte.taux = {commandant: [(cite, 100.0), ("Sol Ring", 60.0)]}
    resultat = compte.actions()
    assert [c["card_name"] for c in resultat["upgrades"]["decks"][0]["cards"]] == ["Sol Ring"]
    assert resultat["news"]["count"] == 0


def test_ni_carte_interdite_ni_hors_des_couleurs_du_deck(compte):
    compte.possede("Sol Ring", "Ancestral Recall", "Elvish Archdruid", "Mystery Card")
    compte.cartes |= {compacte(carte.nom): carte for carte in (
        _carte(TALRAND["commander"], "U"), _carte("Ancestral Recall", "U", legale=False),
        _carte("Elvish Archdruid", "G"))}
    del compte.cartes[compacte("Mystery Card")]     # le catalogue ne la connaît pas
    compte.deck(TALRAND)
    compte.taux = {TALRAND["commander"]: [
        ("Ancestral Recall", 90.0), ("Elvish Archdruid", 80.0), ("Mystery Card", 70.0),
        ("Sol Ring", 60.0)]}
    assert [c["card_name"] for c in compte.actions()["upgrades"]["decks"][0]["cards"]] == [
        "Sol Ring"]


def test_un_commandant_que_presque_personne_ne_joue_n_annonce_rien(compte):
    compte.possede("Sol Ring")
    compte.deck(EZURI)
    compte.recentes = {"alpha": ("Alpha", set())}
    compte.taux = {EZURI["commander"]: [("Sol Ring", 75.0), ("Alpha", 75.0)]}
    compte.publics = {EZURI["commander"]: 4}
    resultat = compte.actions()
    # « Trop peu pour comparer le vôtre », dit la page où mèneraient ces cartes.
    assert resultat["upgrades"]["count"] == resultat["unused"]["count"] == 0
    # Celle des achats compte la nouveauté : le nombre reste, sans le taux de quatre decks.
    assert (resultat["news"]["count"], resultat["news"]["cards"]) == (1, [])


def test_une_paire_rare_se_lit_sous_sa_moitie_la_plus_jouee(compte):
    paire = {"deck_id": "paire", "name": "Partenaires",
             "commander": "Tana, the Bloodsower & Tymna the Weaver"}
    compte.possede("Sol Ring")
    compte.deck(paire)
    compte.taux = {paire["commander"]: [("Sol Ring", 100.0)],
                   "Tymna the Weaver": [("Sol Ring", 15.0)]}
    compte.publics = {paire["commander"]: 2}
    carte, = compte.actions()["unused"]["cards"]
    # Le taux vient des decks de Tymna seule : la phrase la nomme, elle.
    assert (carte["deck_name"], carte["commander"], carte["inclusion_rate"]) == (
        "Partenaires", "Tymna the Weaver", 15.0)


def test_une_paire_se_reconnait_dans_la_liste_du_deck(compte):
    compte.possede("Sol Ring")
    compte.deck({"deck_id": "seule", "name": "Tana", "commander": "Tana, the Bloodsower"},
                "Tymna the Weaver")
    compte.taux = {"Tana, the Bloodsower & Tymna the Weaver": [("Sol Ring", 60.0)]}
    assert [deck["name"] for deck in compte.actions()["upgrades"]["decks"]] == ["Tana"]


def test_une_nouveaute_n_annonce_que_le_taux_des_decks_compares(compte):
    seule = {"deck_id": "seule", "name": "Tana", "commander": "Tana, the Bloodsower"}
    compte.deck(seule)
    compte.recentes = {"alpha": ("Alpha", set())}
    compte.taux = {seule["commander"]: [("Alpha", 50.0)]}
    compte.publics = {seule["commander"]: 2}
    # La page du deck ne le compare à rien : « 50 % » y tiendrait à deux decks.
    nouveautes = compte.actions()["news"]
    assert (nouveautes["count"], nouveautes["cards"]) == (1, [])


def test_les_nouveautes_d_un_partenaire_seul_sont_celles_de_la_paire(compte):
    seule = {"deck_id": "seule", "name": "Tana", "commander": "Tana, the Bloodsower"}
    paire = "Tana, the Bloodsower & Tymna the Weaver"
    compte.deck(seule, "Tymna the Weaver")
    compte.recentes = {"alpha": ("Alpha", set())}
    compte.taux = {seule["commander"]: [("Alpha", 50.0)], paire: [("Alpha", 8.0)]}
    compte.publics = {seule["commander"]: 2}
    nouveautes = compte.actions()["news"]
    assert nouveautes["count"] == 1
    assert [(c["commander"], c["inclusion_rate"]) for c in nouveautes["cards"]] == [(paire, 8.0)]


def test_une_carte_inutilisee_deja_proposee_ne_se_montre_pas_deux_fois(compte):
    compte.possede("Sol Ring", "Bastion Protector")
    compte.deck(EZURI)
    compte.taux = {EZURI["commander"]: [("Sol Ring", 60.0), ("Bastion Protector", 15.0)]}
    resultat = compte.actions()
    assert [c["card_name"] for c in resultat["unused"]["cards"]] == ["Bastion Protector"]
    # Le nombre, lui, est celui de la page des cartes inutilisées.
    assert resultat["unused"]["count"] == 2
    assert resultat["unused"]["count"] == len(accueil.cartes_utiles(compte.session, 1))


def test_une_carte_jouee_ailleurs_n_est_pas_inutilisee(compte):
    compte.possede("Sol Ring", quantite=2)
    compte.deck(EZURI)
    compte.deck(TALRAND, "Sol Ring")
    compte.taux = {EZURI["commander"]: [("Sol Ring", 60.0)]}
    resultat = compte.actions()
    assert resultat["upgrades"]["count"] == 1
    assert resultat["unused"]["count"] == 0


def test_les_vignettes_de_nouveautes_sont_les_plus_jouees(compte):
    compte.deck(EZURI)
    compte.deck(TALRAND)
    compte.recentes = {compacte(nom): (nom, set()) for nom in ("Alpha", "Beta")}
    compte.taux = {EZURI["commander"]: [("Alpha", 30.0), ("Beta", 20.0)],
                   TALRAND["commander"]: [("Alpha", 10.0)]}
    nouveautes = compte.actions()["news"]
    # Une ligne par deck, comme sur la page des achats ; une vignette par carte.
    assert nouveautes["count"] == 3
    assert [(c["card_name"], c["deck_name"]) for c in nouveautes["cards"]] == [
        ("Alpha", "Elfes"), ("Beta", "Elfes")]


def test_une_nouveaute_libre_dans_la_collection_n_est_pas_a_acheter(compte):
    compte.possede("Alpha", "Beta")
    compte.deck(EZURI)
    compte.deck(TALRAND, "Beta")
    compte.recentes = {compacte(nom): (nom, set()) for nom in ("Alpha", "Beta", "Gamma")}
    compte.taux = {EZURI["commander"]: [("Alpha", 19.0), ("Beta", 18.0), ("Gamma", 17.0)]}
    nouveautes = compte.actions()["news"]
    # Alpha attend dans la collection ; l'exemplaire de Beta est pris par les Drakes.
    assert [c["card_name"] for c in nouveautes["cards"]] == ["Beta", "Gamma"]
    # Le nombre, lui, est celui de la page des achats, qui montre aussi Alpha.
    assert nouveautes["count"] == 3


def test_un_deck_ecarte_des_achats_n_annonce_pas_de_nouveautes(compte):
    compte.deck(EZURI)
    compte.recentes = {"alpha": ("Alpha", set())}
    compte.taux = {EZURI["commander"]: [("Alpha", 30.0)]}
    compte.ecartes = {"ezuri"}
    assert compte.actions()["news"]["count"] == 0


def test_une_collection_vide_n_annonce_ni_manque_ni_disponibilite(compte):
    compte.deck(EZURI, "Sol Ring")
    compte.taux = {EZURI["commander"]: [("Bastion Protector", 60.0)]}
    resultat = compte.actions()
    assert resultat["collection_known"] is False
    assert resultat["upgrades"]["count"] == resultat["unused"]["count"] == 0
    assert resultat["checks"] == []


def test_un_compte_neuf_n_a_rien_a_faire(compte):
    resultat = compte.actions()
    assert [resultat[cle]["count"] for cle in ("upgrades", "news", "unused")] == [0, 0, 0]
    assert resultat["checks"] == []


def test_un_deck_sans_commandant_se_signale(compte):
    compte.possede("Sol Ring")
    compte.deck({"deck_id": "x", "name": "Vrac", "commander": "Unknown"}, "Sol Ring")
    compte.deck({"deck_id": "y", "name": "", "commander": None})
    point = _points(compte.actions())["no_commander"]
    assert [deck["name"] for deck in point["decks"]] == ["Deck sans nom", "Vrac"]


def test_les_editions_a_preciser_se_comptent_en_lignes_et_en_exemplaires(compte):
    compte.possede("Sol Ring", quantite=3, edition=None)
    compte.possede("Arcane Signet")
    point = _points(compte.actions())["editions"]
    assert (point["count"], point["copies"]) == (1, 3)
    assert point["href"] == "/collection?edition=unknown"


def test_une_carte_supposee_se_verifie_tant_qu_elle_n_est_pas_enregistree(compte):
    compte.possede("Sol Ring", "Guardian of Faith")
    compte.ouvre("afr", "Celestial Unicorn", "Guardian of Faith")
    compte.deck(EZURI, "Celestial Unicorn", "Guardian of Faith", "Path to Exile")
    point = _points(compte.actions())["assumed"]
    assert point["count"] == 1
    assert point["decks"] == [
        {"deck_id": "ezuri", "name": "Elfes", "count": 1, "href": "/decks/ezuri"}]


# ── Achats ───────────────────────────────────────────────────────────────────

def test_les_cartes_ajoutees_a_la_main_se_comptent_a_part(monkeypatch):
    cartes = [{"card_name": nom, "to_buy": 2, "pinned": nom == "Island"}
              for nom in ("Island", "Sol Ring", "Brainstorm")]
    monkeypatch.setattr(accueil, "compute_buylist",
                        lambda _user_id: {"total": 41, "cards": cartes})
    monkeypatch.setattr(accueil, "SessionLocal", nullcontext)
    monkeypatch.setattr(accueil, "_prix", lambda _session, _noms: {"Sol Ring": 1.5})
    resume = accueil.achats(1)
    # « Les 2 plus jouées des 40 cartes qui manquent à vos decks », dit « Ma liste ».
    assert (resume["total"], resume["capped"]) == (40, True)
    assert (resume["cards"], resume["copies"], resume["total_eur"], resume["unpriced"]) == (
        2, 4, 3.0, 1)
    assert resume["added"] == {"cards": 1, "href": "/collection/buylist?vue=ajoutees"}


# ── Installation ─────────────────────────────────────────────────────────────

def _progression(**valeurs):
    base = {"copies": 0, "decks": 0, "opened_sets": 0}
    return dashboard._progress({"display_name": None},
                               {"avatar_scryfall_id": None, "onboarding_dismissed": False},
                               **{**base, **valeurs})


def test_un_deck_et_une_collection_suffisent_a_finir_l_installation():
    assert _progression()["percent"] == 0
    assert _progression(decks=3)["percent"] == 50
    fini = _progression(decks=1, copies=1200)
    assert fini["complete"] and fini["percent"] == 100
    # Profil et extensions restent à faire, sans rien bloquer.
    assert [e["key"] for e in fini["steps"] if e["optional"] and not e["done"]] == [
        "identity", "sets"]


def test_les_etapes_facultatives_ne_font_pas_avancer_l_installation():
    assert _progression(opened_sets=4)["done"] == 0


def test_les_extensions_ouvertes_se_comptent_comme_sur_leur_page():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    with sessionmaker(bind=engine)() as session:
        for sql in (
            "CREATE TABLE user_opened_sets (user_id INT, set_code TEXT)",
            "CREATE TABLE scryfall_mtg_sets (code TEXT, set_type TEXT, card_count INT,"
            " released_at TEXT)",
            "INSERT INTO scryfall_mtg_sets VALUES ('khm', 'expansion', 405, '2021-02-05'),"
            " ('tkhm', 'token', 24, '2021-02-05'), ('abc', 'expansion', 0, '2027-01-01')",
            # KMH n'existe pas, un jeton ne s'ouvre pas, ABC n'a encore aucune carte.
            "INSERT INTO user_opened_sets VALUES (1, 'KHM'), (1, 'KMH'), (1, 'TKHM'),"
            " (1, 'ABC'), (2, 'KHM')",
        ):
            session.execute(text(sql))
        assert [dashboard._opened_sets(session, uid) for uid in (1, 2, 3)] == [1, 1, 0]


def test_chaque_etape_faite_dit_combien_au_bon_nombre():
    valeurs = {e["key"]: e["value"]
               for e in _progression(decks=1, copies=2, opened_sets=1)["steps"]}
    assert valeurs == {"deck": "1 deck", "collection": "2 exemplaires",
                       "sets": "1 extension", "identity": None}


# ── Routes ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("chemin", ["/api/dashboard", "/api/dashboard/actions",
                                    "/api/dashboard/shopping", "/api/profile"])
def test_l_accueil_exige_une_session(client: TestClient, chemin):
    assert client.get(chemin).status_code == 401


@pytest.fixture
def profil(client: TestClient, monkeypatch):
    """Le client, connecté à un compte dont seul le profil existe."""
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fonctions(connexion, _):
        connexion.create_function("NOW", 0, lambda: "2026-12-30 00:00:00")

    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE user_profiles (
                user_id INT PRIMARY KEY, avatar_scryfall_id TEXT, avatar_card_name TEXT,
                banner_scryfall_id TEXT, banner_card_name TEXT, favorite_commander TEXT,
                collection_checked_at TEXT, onboarding_dismissed BOOLEAN NOT NULL DEFAULT FALSE,
                updated_at TEXT)
        """))
    monkeypatch.setattr(dashboard, "SessionLocal", sessionmaker(bind=engine))
    monkeypatch.setattr(dashboard, "_user", lambda _request: {"id": 1})
    return client


@pytest.mark.parametrize("envoye, garde", [(True, True), (False, False), (None, False)])
def test_l_aide_au_depart_se_masque_et_se_reprend(profil: TestClient, envoye, garde):
    profil.put("/api/profile", json={"onboarding_dismissed": not garde})
    reponse = profil.put("/api/profile", json={"onboarding_dismissed": envoye})
    assert reponse.status_code == 200
    assert reponse.json()["profile"]["onboarding_dismissed"] is garde


def test_enregistrer_le_profil_ne_rouvre_pas_l_aide(profil: TestClient):
    profil.put("/api/profile", json={"onboarding_dismissed": True})
    reponse = profil.put("/api/profile", json={"favorite_commander": "Talrand, Sky Summoner"})
    assert reponse.json()["profile"]["onboarding_dismissed"] is True
    assert reponse.json()["profile"]["favorite_commander"] == "Talrand, Sky Summoner"


@pytest.mark.parametrize("corps", ["", "pas du json", "[1, 2]"])
def test_un_profil_illisible_est_refuse(profil: TestClient, corps):
    reponse = profil.put("/api/profile", content=corps)
    assert reponse.status_code == 400
    assert reponse.json()["error"] == "Corps de requête illisible."
