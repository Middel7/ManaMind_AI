"""Buylist : quelles cartes, en combien d'exemplaires, dans quel ordre.

La base est un SQLite en mémoire, avec les deux fonctions de PostgreSQL que ce
module emploie. Les statistiques des commandants, les terrains et les cartes
récentes, lus dans le catalogue, sont un jeu d'essai.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from mtgdb.db.models.card import normalize_card_name
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from manamind import buylist, collection_advisor
from manamind.nouveautes import compacte
from manamind.recommandations import Commandant, parties
from manamind.routers import decks_v2

MOI = 1
EZURI = "Ezuri, Renegade Leader"
TALRAND = "Talrand, Sky Summoner"
RECTO_VERSO = "Bilbo, Luckwearer // Burglar's Plot"


class Compte:
    """Un compte, ses decks et ce qu'il a réglé, avec les statistiques du jeu d'essai."""

    def __init__(self, engine) -> None:
        self.engine = engine
        self.taux: dict[str, dict[str, float]] = {}   # {commandant: {carte: % de ses decks}}
        self.terrains: set[str] = set()
        self.lus: list[str] = []                      # commandants dont on a lu les taux
        self.corrections: dict[str, str] = {}         # {nom mal écrit: nom au catalogue}
        self.connus: dict = {}                        # commandants des decks publics
        self.jour = 0

    def ecrire(self, sql: str, **valeurs) -> None:
        with self.engine.begin() as conn:
            conn.execute(text(sql), {"u": MOI, **valeurs})

    def deck(self, deck_id: str, commandant: str, *cartes: str) -> None:
        self.ecrire("INSERT INTO user_moxfield_decks VALUES (:u, :d, :n, :c)",
                    d=deck_id, n=f"Deck {deck_id}", c=commandant)
        for carte in cartes:
            self.ecrire("INSERT INTO user_deck_cards VALUES (:u, :d, :c, 1)", d=deck_id, c=carte)

    def possede(self, carte: str, quantite: int = 1) -> None:
        self.ecrire("INSERT INTO user_collection VALUES (:u, :c, :q)", c=carte, q=quantite)

    def masque(self, carte: str, *decks: str) -> None:
        self.jour += 1
        for deck_id in decks:
            self.ecrire("INSERT INTO user_buylist_hidden VALUES (:u, :d, :k, :c, :j)",
                        d=deck_id, k=buylist._key(carte), c=carte, j=self.jour)

    def ecarte(self, deck_id: str) -> None:
        self.ecrire("INSERT INTO user_buylist_excluded_decks VALUES (:u, :d)", d=deck_id)

    def ajoute(self, carte: str, *decks: str) -> None:
        self.jour += 1
        self.ecrire("INSERT INTO user_buylist_pinned VALUES (:u, :k, :c, :j)",
                    k=buylist._key(carte), c=carte, j=self.jour)
        for deck_id in decks:
            self.ecrire("INSERT INTO user_buylist_pinned_decks VALUES (:u, :k, :d, :j)",
                        k=buylist._key(carte), d=deck_id, j=self.jour)

    def frequences(self, commandant: str) -> dict[str, dict]:
        self.lus.append(commandant)
        return {buylist._normalize(nom): {"card_name": nom, "inclusion_rate": part}
                for nom, part in self.taux.get(commandant, {}).items()}

    def liste(self, top: int = 100) -> dict:
        return buylist.compute_buylist(MOI, top)

    def cartes(self, top: int = 100) -> dict[str, dict]:
        return {carte["card_name"]: carte for carte in self.liste(top)["cards"]}

    def nouveautes(self) -> list[dict]:
        return buylist.compute_new_cards(MOI)["cards"]


@pytest.fixture
def compte(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fonctions(connexion, _):
        connexion.create_function("mm_normalize_name", 1, normalize_card_name)
        connexion.create_function(
            "split_part", 3, lambda valeur, sep, n: (valeur.split(sep) + [""] * n)[n - 1])

    with engine.begin() as conn:
        for table in (
            "user_moxfield_decks (user_id INT, deck_id TEXT, name TEXT, commander TEXT)",
            "user_deck_cards (user_id INT, deck_id TEXT, card_name TEXT, quantity INT)",
            "user_collection (user_id INT, card_name TEXT, quantity INT)",
            "user_buylist_hidden (user_id INT, deck_id TEXT, card_key TEXT, card_name TEXT,"
            " hidden_at INT)",
            "user_buylist_excluded_decks (user_id INT, deck_id TEXT)",
            "user_buylist_pinned (user_id INT, card_key TEXT, card_name TEXT,"
            " added_at INT, PRIMARY KEY (user_id, card_key))",
            "user_buylist_pinned_decks (user_id INT, card_key TEXT, deck_id TEXT, added_at INT)",
            "scryfall_cards (id INT, name TEXT, normalized_name TEXT)",
        ):
            conn.execute(text(f"CREATE TABLE {table}"))
        conn.execute(text("INSERT INTO scryfall_cards VALUES (1, :n, :k)"),
                     {"n": RECTO_VERSO, "k": normalize_card_name(RECTO_VERSO)})

    essai = Compte(engine)
    monkeypatch.setattr(buylist, "SessionLocal", sessionmaker(bind=engine))
    monkeypatch.setattr(buylist, "_cmd_freq_db", essai.frequences)
    monkeypatch.setattr(buylist, "referentiel",
                        lambda: SimpleNamespace(corrections=essai.corrections))
    monkeypatch.setattr(buylist, "catalogue",
                        lambda _session: SimpleNamespace(commandants=essai.connus))
    # Une collecte réécrit les taux d'un commandant et leur date : ici, l'une vaut l'autre.
    monkeypatch.setattr(buylist, "_dates", lambda _session, commandants:
                        {c: (str(essai.taux.get(c)),) for c in commandants})
    buylist._classement.cache_clear()
    monkeypatch.setattr(buylist, "_lands", lambda _session, noms:
                        {buylist._key(nom) for nom in noms if nom in essai.terrains})
    monkeypatch.setattr(buylist, "taux_par_commandant", lambda _session, commandants, _seuil:
                        {c: list(essai.taux[c].items()) for c in commandants if c in essai.taux})
    monkeypatch.setattr(buylist, "_cartes_recentes", lambda _session:
                        {compacte(nom): (nom, set()) for nom in (RECTO_VERSO, "Seluma")})
    return essai


# ── Combien en acheter ───────────────────────────────────────────────────────

def test_un_exemplaire_par_deck_moins_ceux_restes_libres(compte):
    compte.taux = {EZURI: {"Sol Ring": 90.0}, TALRAND: {"Sol Ring": 80.0}}
    compte.deck("a", EZURI)
    compte.deck("b", EZURI)
    compte.deck("c", TALRAND)
    compte.possede("Sol Ring")
    carte = compte.cartes()["Sol Ring"]
    assert (carte["to_buy"], carte["owned"], carte["pinned"]) == (2, 1, False)
    # Assez d'exemplaires libres pour les trois : il n'y a rien à acheter.
    compte.possede("Sol Ring", 2)
    assert compte.liste()["cards"] == []


def test_un_exemplaire_pris_par_un_deck_n_est_pas_libre(compte):
    compte.taux = {EZURI: {"Sol Ring": 90.0}}
    compte.deck("a", EZURI)
    compte.deck("b", TALRAND, "Sol Ring")
    compte.possede("Sol Ring")
    carte = compte.cartes()["Sol Ring"]
    assert (carte["to_buy"], carte["owned"]) == (1, 1)
    assert [deck["deck_id"] for deck in carte["decks"]] == ["a"]


def test_un_exemplaire_pris_par_un_deck_sans_commandant_n_est_pas_libre(compte):
    """Partout ailleurs, il est dit « déjà utilisé » : la liste le croyait disponible."""
    compte.taux = {EZURI: {"Sol Ring": 90.0}}
    compte.deck("a", EZURI)
    compte.deck("b", "Unknown", "Sol Ring")
    compte.possede("Sol Ring")
    carte = compte.cartes()["Sol Ring"]
    assert (carte["to_buy"], carte["owned"]) == (1, 1)


def test_le_commandant_ne_se_propose_pas_a_son_propre_deck(compte):
    """Même absent de la liste du deck, et même si les statistiques le comptent."""
    duo = "Minsc & Boo, Timeless Heroes"
    compte.taux = {duo: {duo: 100.0, "Sol Ring": 90.0}}
    compte.deck("a", duo)
    assert list(compte.cartes()) == ["Sol Ring"]


def test_les_terrains_ne_se_proposent_pas(compte):
    compte.taux = {EZURI: {"Command Tower": 95.0, "Sol Ring": 90.0}}
    compte.terrains = {"Command Tower"}
    compte.deck("a", EZURI)
    assert list(compte.cartes()) == ["Sol Ring"]


# ── Dans quel ordre, et jusqu'où ─────────────────────────────────────────────

def test_la_liste_se_classe_par_le_plus_haut_taux(compte):
    compte.taux = {EZURI: {"Swords to Plowshares": 40.0, "Arcane Signet": 60.0, "Brainstorm": 60.0},
                   TALRAND: {"Swords to Plowshares": 70.0}}
    compte.deck("a", EZURI)
    compte.deck("b", TALRAND)
    cartes = compte.liste()["cards"]
    assert [(c["card_name"], c["popularity"]) for c in cartes] == [
        ("Swords to Plowshares", 70.0), ("Arcane Signet", 60.0), ("Brainstorm", 60.0)]
    # Sous la carte, le commandant qui la joue le plus passe devant.
    assert [(d["commander"], d["inclusion_rate"]) for d in cartes[0]["decks"]] == [
        (TALRAND, 70.0), (EZURI, 40.0)]


def test_le_total_compte_aussi_les_cartes_au_dela_du_plafond(compte):
    compte.taux = {EZURI: {f"Carte {n:02}": 90.0 - n for n in range(6)}}
    compte.deck("a", EZURI)
    liste = compte.liste(top=2)
    assert [carte["card_name"] for carte in liste["cards"]] == ["Carte 00", "Carte 01"]
    assert (liste["total"], liste["decks_analyzed"], liste["decks_total"]) == (6, 1, 1)


# ── Masquer une carte, écarter un deck ───────────────────────────────────────

def test_une_carte_masquee_cede_sa_place_a_la_suivante(compte):
    noms = [f"Carte {n:02}" for n in range(42)]
    compte.taux = {EZURI: {nom: 90.0 - n for n, nom in enumerate(noms)}}
    compte.deck("a", EZURI)
    # Un deck propose ses quarante cartes les plus jouées.
    assert list(compte.cartes()) == noms[:40]
    compte.masque(noms[3], "a")
    assert list(compte.cartes()) == [nom for nom in noms[:41] if nom != noms[3]]


def test_un_deck_garde_quarante_propositions_quand_il_en_masque_des_centaines(compte):
    noms = [f"Carte {n:03}" for n in range(500)]
    compte.taux = {EZURI: {nom: 99.0 - n / 10 for n, nom in enumerate(noms)}}
    compte.deck("a", EZURI, *noms[:100])
    for nom in noms[100:350]:
        compte.masque(nom, "a")
    assert list(compte.cartes()) == noms[350:390]


def test_masquer_ne_vaut_que_pour_les_decks_choisis(compte):
    compte.taux = {EZURI: {"Sol Ring": 90.0}, TALRAND: {"Sol Ring": 80.0}}
    compte.deck("a", EZURI)
    compte.deck("b", TALRAND)
    compte.masque("Sol Ring", "a")
    carte = compte.cartes()["Sol Ring"]
    assert (carte["to_buy"], [deck["deck_id"] for deck in carte["decks"]]) == (1, ["b"])


def test_un_deck_ecarte_ne_propose_rien_mais_garde_ses_cartes(compte):
    compte.taux = {EZURI: {"Sol Ring": 90.0}, TALRAND: {"Brainstorm": 80.0}}
    compte.deck("a", EZURI)
    compte.deck("b", TALRAND, "Sol Ring")
    compte.possede("Sol Ring")
    compte.ecarte("b")
    liste = compte.liste()
    assert [(c["card_name"], c["to_buy"]) for c in liste["cards"]] == [("Sol Ring", 1)]
    assert (liste["decks_analyzed"], liste["decks_total"]) == (1, 2)
    assert [(d["deck_id"], d["included"]) for d in buylist.list_decks(MOI)] == [
        ("a", True), ("b", False)]


def test_une_carte_masquee_se_retrouve_puis_se_remet(compte):
    compte.taux = {EZURI: {"Sol Ring": 90.0}}
    compte.deck("a", EZURI)
    compte.masque("Sol Ring", "a", "supprime")
    assert compte.liste()["cards"] == []
    masquee, = buylist.list_hidden(MOI)
    # Le deck a pu être supprimé depuis : il n'a plus de commandant à nommer.
    assert masquee["card_name"] == "Sol Ring"
    assert {d["deck_id"]: d["commander"] for d in masquee["decks"]} == {
        "a": EZURI, "supprime": None}
    assert buylist.restore_card(MOI, "sol ring") == 2
    assert list(compte.cartes()) == ["Sol Ring"]


# ── Les cartes ajoutées à la main ────────────────────────────────────────────

def test_les_cartes_ajoutees_ouvrent_la_liste_hors_du_plafond(compte):
    compte.taux = {EZURI: {"Sol Ring": 90.0, "Arcane Signet": 80.0}}
    compte.deck("a", EZURI)
    compte.ajoute("Brainstorm")
    compte.ajoute("Counterspell")
    liste = compte.liste(top=1)
    assert [(c["card_name"], c["pinned"]) for c in liste["cards"]] == [
        ("Counterspell", True), ("Brainstorm", True), ("Sol Ring", False)]
    assert liste["total"] == 4


def test_une_carte_ajoutee_reste_meme_possedee_et_meme_terrain(compte):
    compte.taux = {EZURI: {"Command Tower": 95.0}}
    compte.terrains = {"Command Tower"}
    compte.deck("a", EZURI, "Command Tower")
    compte.possede("Command Tower", 4)
    compte.ajoute("Command Tower")
    assert compte.liste()["cards"] == [{
        "card_name": "Command Tower", "to_buy": 1, "owned": 4, "popularity": None,
        "decks": [], "pinned": True}]


def test_une_carte_ajoutee_couvre_les_decks_qui_l_attendent(compte):
    compte.deck("a", EZURI)
    compte.deck("b", EZURI)
    compte.deck("c", EZURI)
    compte.ajoute("Sol Ring", "a", "b")
    assert compte.cartes()["Sol Ring"]["to_buy"] == 2
    # L'analyse en réclame trois : la ligne garde ses commandants et son compte.
    compte.taux = {EZURI: {"Sol Ring": 90.0}}
    carte, = compte.liste()["cards"]
    assert (carte["to_buy"], len(carte["decks"]), carte["popularity"]) == (3, 3, 90.0)


def test_une_carte_ajoutee_nomme_les_decks_pour_lesquels_elle_l_a_ete(compte):
    """Son onglet se range et se filtre par deck : « 2 à acheter » sans dire pour qui
    n'aidait pas, et une carte déjà dans le deck n'est plus parmi ses suggestions."""
    compte.taux = {EZURI: {"Sol Ring": 90.0}, TALRAND: {"Brainstorm": 80.0}}
    compte.deck("a", EZURI, "Sol Ring")
    compte.deck("b", TALRAND)
    compte.ajoute("Sol Ring", "a", "b", "supprime")
    carte = compte.cartes()["Sol Ring"]
    assert [(d["deck_id"], d["commander"], d["inclusion_rate"]) for d in carte["decks"]] == [
        ("a", EZURI, 90.0), ("b", TALRAND, None)]
    # Un deck supprimé n'attend plus rien ; un deck écarté de l'analyse, si.
    assert carte["to_buy"] == 2
    compte.ecarte("b")
    assert [d["deck_id"] for d in compte.cartes()["Sol Ring"]["decks"]] == ["a", "b"]


def test_une_carte_ajoutee_compte_aussi_les_autres_decks_qui_la_reclament(compte):
    """Elle quitte « Ma liste » : l'exemplaire qu'y attendait un autre deck ne se
    comptait plus nulle part, alors que la vignette nommait les deux decks."""
    compte.taux = {EZURI: {"Sol Ring": 90.0}}
    compte.deck("a", EZURI)
    compte.deck("b", TALRAND)
    compte.ajoute("Sol Ring", "b")
    carte = compte.cartes()["Sol Ring"]
    assert ([d["deck_id"] for d in carte["decks"]], carte["to_buy"]) == (["a", "b"], 2)
    # Un exemplaire libre sert au deck de l'analyse, pas à celui pour lequel on l'a voulue.
    compte.possede("Sol Ring", 3)
    assert compte.cartes()["Sol Ring"]["to_buy"] == 1


def test_une_carte_ajoutee_garde_le_taux_que_montrait_sa_page(compte):
    """Une nouveauté se choisit souvent au-delà des cartes les plus jouées, et un deck
    peut s'écarter de l'analyse : le taux disparaissait avec eux."""
    compte.taux = {EZURI: {f"Carte {n:03}": 60.0 - n / 10 for n in range(300)}}
    compte.deck("a", EZURI)
    compte.ajoute("Carte 250", "a")
    assert compte.cartes()["Carte 250"]["decks"][0]["inclusion_rate"] == 35.0
    compte.ecarte("a")
    assert compte.cartes()["Carte 250"]["decks"][0]["inclusion_rate"] == 35.0


def test_une_carte_ajoutee_garde_son_taux_quand_les_statistiques_l_ecrivent_mal(compte):
    """« Nouveautés » la reconnaît aux lettres de son nom, et donnait donc un taux que
    l'onglet voisin n'avait plus."""
    compte.taux = {EZURI: {**{f"Carte {n:03}": 60.0 - n / 10 for n in range(300)}, "Selu ma": 8.2}}
    compte.deck("a", EZURI)
    compte.ajoute("Seluma", "a")
    assert compte.cartes()["Seluma"]["decks"][0]["inclusion_rate"] == 8.2


def test_une_carte_ajoutee_prend_le_nom_du_catalogue(compte):
    # La saisie n'a ni la casse, ni le verso : l'illustration et l'export les attendent.
    assert buylist.pin_card(MOI, "bilbo, luckwearer") == RECTO_VERSO
    assert buylist.pin_card(MOI, RECTO_VERSO) == RECTO_VERSO
    assert buylist.pin_card(MOI, "Carte inventée") is None
    assert buylist.list_pinned(MOI) == {RECTO_VERSO: []}


def test_une_carte_ajoutee_nomme_aussi_un_deck_sans_commandant(compte):
    """Rangée « Sans deck précis », elle semblait avoir perdu le deck où on l'a ajoutée."""
    compte.taux[EZURI] = {"Sol Ring": 80.0}
    compte.deck("a", EZURI)
    compte.deck("libre", "Unknown")
    compte.ajoute("Sol Ring", "libre")
    carte = compte.cartes()["Sol Ring"]
    assert carte["to_buy"] == 2
    assert carte["decks"] == [
        {"deck_id": "a", "name": "Deck a", "commander": EZURI, "inclusion_rate": 80.0},
        {"deck_id": "libre", "name": "Deck libre", "commander": "", "inclusion_rate": None}]


def test_on_sait_pour_quels_decks_une_carte_a_ete_ajoutee(compte):
    """La fiche d'une carte propose de l'ajouter pour le deck à l'écran, même si un
    autre l'attend déjà."""
    compte.deck("a", EZURI)
    compte.deck("b", TALRAND)
    compte.ajoute("Brainstorm")
    compte.ajoute(RECTO_VERSO, "a", "b")
    assert buylist.list_pinned(MOI) == {RECTO_VERSO: ["a", "b"], "Brainstorm": []}
    assert buylist.pinned_decks(MOI, "Bilbo, Luckwearer") == ["a", "b"]
    assert buylist.pinned_decks(MOI, "brainstorm") == []
    assert buylist.pinned_decks(MOI, "Sol Ring") is None


def test_ajouter_ou_retirer_repond_les_decks_qui_attendent_la_carte(compte, client, monkeypatch):
    """Le bouton de la fiche s'écrit d'après cette réponse : sans elle, il proposait encore
    d'ajouter la carte qui venait de l'être, et l'annonce disait partie une carte qu'un autre
    deck attend."""
    monkeypatch.setattr(decks_v2, "_user", lambda _request: {"id": MOI})
    compte.deck("a", EZURI)
    compte.deck("b", TALRAND)
    adresse = "/api/v2/buylist/pinned"

    def ajoute(deck_id):
        return client.post(adresse, json={"card_name": RECTO_VERSO, "deck_id": deck_id}).json()

    def retire(**cible):
        return client.delete(adresse, params={"card_name": RECTO_VERSO, **cible}).json()

    assert ajoute("a") == {"ok": True, "card_name": RECTO_VERSO, "decks": ["a"]}
    assert ajoute("b")["decks"] == ["a", "b"]
    assert client.get(adresse).json() == {"cards": [RECTO_VERSO], "decks": {RECTO_VERSO: ["a", "b"]}}
    assert retire(deck_id="a") == {"ok": True, "removed": 0, "decks": ["b"]}
    assert retire(deck_id="b") == {"ok": True, "removed": 1, "decks": None}
    # Retirée sans deck, elle part pour tous, et n'en retrouve aucun en revenant.
    assert [ajoute(deck)["decks"] for deck in ("a", "b")][-1] == ["a", "b"]
    assert retire() == {"ok": True, "removed": 1, "decks": None}
    assert ajoute(None)["decks"] == []
    # Ajoutée sans deck, elle vaut pour tous : la retirer depuis l'un d'eux la retire,
    # sauf pour ceux que l'écran dit garder.
    assert retire(deck_id="a")["decks"] is None
    ajoute(None)
    assert retire(deck_id="a", keep_for="a,b")["decks"] == ["b"]


# ── Les statistiques lues ────────────────────────────────────────────────────

def test_un_commandant_se_lit_une_fois_quel_que_soit_son_nombre_de_decks(compte):
    compte.deck("a", EZURI)
    compte.deck("b", EZURI)
    compte.deck("c", TALRAND)
    compte.ecarte("c")
    compte.liste()
    assert compte.lus == [EZURI]


def test_un_commandant_ne_se_relit_que_si_ses_statistiques_ont_change(compte):
    compte.taux = {EZURI: {"Sol Ring": 90.0}}
    compte.deck("a", EZURI)
    compte.liste()
    assert list(compte.cartes()) == ["Sol Ring"] and compte.lus == [EZURI]
    compte.taux = {EZURI: {"Arcane Signet": 60.0}}
    assert list(compte.cartes()) == ["Arcane Signet"] and compte.lus == [EZURI, EZURI]


@pytest.fixture
def statistiques(monkeypatch):
    """Lit les taux d'un commandant dans une base faite de ces (carte, taux)."""
    def lire(commandant, *cartes, sous=None, corrections=None, autres=()):
        engine = create_engine("sqlite://", poolclass=StaticPool)
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE deck_stat_commander (commander TEXT, card_name TEXT,"
                              " inclusion_rate REAL, decks_with_card INT DEFAULT 1,"
                              " total_decks INT DEFAULT 500)"))
            for nom, taux in cartes:
                conn.execute(text("INSERT INTO deck_stat_commander (commander, card_name,"
                                  " inclusion_rate) VALUES (:c, :n, :t)"),
                             {"c": sous or commandant, "n": nom, "t": taux})
            for ligne in autres:   # (commandant, carte, taux, decks)
                conn.execute(text("INSERT INTO deck_stat_commander (commander, card_name,"
                                  " inclusion_rate, total_decks) VALUES (:c, :n, :t, :d)"),
                             dict(zip("cntd", ligne, strict=True)))
        monkeypatch.setattr("manamind.db.engine.SessionLocal", sessionmaker(bind=engine))
        monkeypatch.setattr(collection_advisor, "referentiel",
                            lambda: SimpleNamespace(corrections=corrections or {}))
        lus = collection_advisor._cmd_freq_db(commandant)
        return {cle: (carte["card_name"], carte["inclusion_rate"]) for cle, carte in lus.items()}
    return lire


@pytest.mark.parametrize("ordre", [1, -1])
def test_une_carte_citee_sous_deux_ecritures_garde_le_taux_de_la_plus_jouee(statistiques, ordre):
    lignes = [("Anger", 80.0), ("ANGER", 0.4)][::ordre]
    assert statistiques(TALRAND, *lignes) == {"anger": ("Anger", 80.0)}


def test_une_carte_que_les_statistiques_ecrivent_mal_prend_son_vrai_nom(statistiques):
    """« Atraxa, Praetors'Voice » s'achetait en tête de liste, pour le deck qu'elle mène."""
    lus = statistiques(TALRAND, ("Knights'Charge", 77.0), ("Knights' Charge", 10.0),
                       ("Bala Ged Recovery", 5.0),
                       corrections={"Knights'Charge": "Knights' Charge"})
    assert lus == {"knights' charge": ("Knights' Charge", 77.0),
                   "bala ged recovery": ("Bala Ged Recovery", 5.0)}


def test_une_seule_carte_prise_pour_une_paire_a_ses_statistiques(statistiques):
    lus = statistiques("Minsc & Boo, Timeless Heroes", ("Sol Ring", 93.0),
                       sous="Boo, Timeless Heroes & Minsc")
    assert lus == {"sol ring": ("Sol Ring", 93.0)}


def test_une_paire_se_lit_sous_ses_propres_decks(statistiques):
    """Comme dans « Améliorer », même quand l'une des deux se joue davantage seule."""
    lus = statistiques("Fang & Vanille", ("Sol Ring", 93.0),
                       autres=[("Vanille", "Forest Bear", 80.0, 900)])
    assert lus == {"sol ring": ("Sol Ring", 93.0)}
    # Trop peu de decks les réunissent : la moitié la plus jouée prend le relais.
    lus = statistiques("Fang & Vanille", autres=[("Fang & Vanille", "Sol Ring", 93.0, 4),
                                                 ("Vanille", "Forest Bear", 80.0, 900)])
    assert lus == {"forest bear": ("Forest Bear", 80.0)}


def test_une_carte_masquee_sous_son_ancien_nom_le_reste(compte):
    compte.corrections = {"knights'charge": "Knights' Charge"}
    compte.taux = {EZURI: {"Knights' Charge": 77.0, "Sol Ring": 60.0}}
    compte.deck("a", EZURI)
    compte.masque("Knights'Charge", "a")
    assert list(compte.cartes()) == ["Sol Ring"]


def test_un_deck_a_deja_la_carte_que_les_statistiques_ecrivent_mal(compte):
    compte.corrections = {"Knights'Charge": "Knights' Charge"}
    compte.taux = {EZURI: {"Knights' Charge": 77.0, "Sol Ring": 60.0}}
    compte.deck("a", EZURI, "Knights'Charge")
    assert list(compte.cartes()) == ["Sol Ring"]


def test_une_correction_arrivee_apres_coup_s_applique(compte, monkeypatch):
    """Le classement gardé en mémoire datait d'avant le référentiel relu."""
    monkeypatch.setattr(buylist, "_cmd_freq_db", lambda _commandant: {"x": {
        "card_name": compte.corrections.get("Knights'Charge", "Knights'Charge"),
        "inclusion_rate": 77.0}})
    compte.deck("a", EZURI)
    assert list(compte.cartes()) == ["Knights'Charge"]
    compte.corrections = {"Knights'Charge": "Knights' Charge"}
    assert list(compte.cartes()) == ["Knights' Charge"]


def test_un_seul_des_deux_commandants_se_compare_a_la_paire(compte):
    """« Améliorer » le comparait à 530 decks, et la Buylist à aucun."""
    seul, partenaire = "Sakashima of a Thousand Faces", "Krark, the Thumbless"
    paire = f"{partenaire} & {seul}"
    compte.connus = {parties(paire): Commandant(paire, 530, paire=True)}
    compte.taux = {paire: {"Sol Ring": 90.0, "Seluma": 12.0}}
    compte.deck("a", seul, partenaire)
    compte.deck("b", seul)   # sans son partenaire dans la liste, on ne devine pas
    for liste in (compte.liste(), buylist.compute_new_cards(MOI)):
        assert (liste["decks_analyzed"], liste["decks_unknown"]) == (2, 1)
    assert [(c["card_name"], [(d["deck_id"], d["commander"]) for d in c["decks"]])
            for c in compte.liste()["cards"]] == [
        ("Sol Ring", [("a", paire)]), ("Seluma", [("a", paire)])]
    assert [(c["card_name"], c["deck_id"], c["commander"]) for c in compte.nouveautes()] == [
        ("Seluma", "a", paire)]
    # Écarter le deck ne change ni le nom, ni le taux d'une carte ajoutée pour lui.
    compte.ajoute("Seluma", "a")
    compte.ecarte("a")
    assert [(d["commander"], d["inclusion_rate"]) for d in compte.cartes()["Seluma"]["decks"]] == [
        (paire, 12.0)]


def test_les_decks_que_rien_ne_permet_de_comparer_sont_comptes(compte):
    """« Déjà dans leurs decks » serait faux d'un commandant que personne ne joue."""
    compte.taux = {EZURI: {"Sol Ring": 90.0}}
    compte.deck("a", EZURI, "Sol Ring")
    compte.deck("b", TALRAND)
    compte.deck("c", "Unknown")
    for liste in (compte.liste(), buylist.compute_new_cards(MOI)):
        assert (liste["cards"], liste["decks_analyzed"], liste["decks_unknown"]) == ([], 2, 1)


def test_un_deck_sans_commandant_ne_s_analyse_pas(compte):
    compte.deck("a", "Unknown")
    compte.deck("b", "")
    assert compte.liste() == {
        "total": 0, "cards": [], "decks_analyzed": 0, "decks_unknown": 0, "decks_total": 0}


# ── Les nouveautés ───────────────────────────────────────────────────────────

def test_une_nouveaute_dit_pour_quel_deck_elle_est_deja_ajoutee(compte):
    compte.taux = {EZURI: {"Seluma": 12.0}, TALRAND: {"Seluma": 30.0}}
    compte.deck("a", EZURI)
    compte.deck("b", TALRAND)
    compte.ajoute("Seluma", "a")
    assert [(c["deck_id"], c["inclusion_rate"], c["pinned"]) for c in compte.nouveautes()] == [
        ("b", 30.0, False), ("a", 12.0, True)]


def test_une_carte_ajoutee_sans_deck_vaut_pour_tous(compte):
    compte.taux = {EZURI: {"Seluma": 12.0}, TALRAND: {"Seluma": 30.0}}
    compte.deck("a", EZURI)
    compte.deck("b", TALRAND)
    compte.ajoute("Seluma")
    assert [carte["pinned"] for carte in compte.nouveautes()] == [True, True]


def test_une_nouveaute_se_compare_au_deck_et_a_la_collection_par_sa_face_avant(compte):
    # Les statistiques et la collection ne citent que le recto.
    compte.taux = {EZURI: {"Bilbo, Luckwearer": 20.0}}
    compte.deck("a", EZURI)
    compte.possede("Bilbo, Luckwearer", 2)
    carte, = compte.nouveautes()
    assert (carte["card_name"], carte["owned"]) == (RECTO_VERSO, 2)
    compte.deck("b", EZURI, RECTO_VERSO)
    assert [carte["deck_id"] for carte in compte.nouveautes()] == ["a"]


def test_un_deck_ecarte_n_a_pas_de_nouveautes(compte):
    compte.taux = {EZURI: {"Seluma": 12.0}}
    compte.deck("a", EZURI)
    compte.ecarte("a")
    assert buylist.compute_new_cards(MOI) == {
        "cards": [], "months": 6, "min_inclusion": 7.0, "decks_analyzed": 0,
        "decks_unknown": 0, "decks_total": 1}
