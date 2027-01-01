"""Trouver un commandant : pour une carte, avec sa collection, ou à la place d'un autre.

Le référentiel se construit ici de quelques lignes, et le SQL du compte tourne
sur SQLite. Trois comptes se partagent la base : aucun ne doit lire les decks ni
la collection d'un autre — tous recevaient les propositions du compte 1.
"""
from __future__ import annotations

import inspect
from types import SimpleNamespace as Ligne

import pytest
from mtgdb.db.models.card import normalize_card_name
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from manamind import card_commander_matcher as matcher
from manamind import commander_swap, disponibilite, user_decks
from manamind.card_commander_matcher import (
    PALMARES, Referentiel, cle_commandant, commandants_de_la_collection, composition,
    suggest_commanders,
)
from manamind.disponibilite import Inventaire
from manamind.routers import collection as routes_collection

CELUI_QUI_CHERCHE, VOISIN, SANS_RIEN = 2, 1, 3


# ── Un catalogue et des statistiques de poche ────────────────────────────────

def _carte(nom, couleurs="", prix=None, type_line="Creature", game_changer=False):
    return Ligne(name=nom, normalized_name=normalize_card_name(nom), type_line=type_line,
                 color_identity=list(couleurs), game_changer=game_changer, price=prix)


def _commandant(nom, decks, **taux):
    """`taux` : le nom de la carte, espaces en tirets bas, et son pourcentage."""
    cartes = sorted(taux.items(), key=lambda c: -c[1])
    return Ligne(commander=nom, decks=decks,
                 cartes="\n".join(c.replace("_", " ") for c, _ in cartes),
                 taux=" ".join(str(t) for _, t in cartes))


CATALOGUE = [
    _carte("Atraxa", "WUBG", 10), _carte("Krark", "R", 1),
    _carte("Sakashima", "U", 2, game_changer=True),
    _carte("Minsc & Boo, Timeless Heroes", "RG", 3),
    _carte("Esika // The Prismatic Bridge", "WUBRG", 4),
    _carte("Henzie \"Toolbox\" Torre", "BRG", 1),
    _carte("Etude", "U", 30, "Enchantment", game_changer=True),
    _carte("Dime", "W", 20, "Enchantment"),
    _carte("Eclair", "R", 5, "Instant"), _carte("Elfe", "G", 2),
    _carte("Pont // Verso", "U", 8), _carte("Banale", "", 50, "Artifact"),
    _carte("Island", "U", 1, "Basic Land — Island"),
]
FREQUENCES = [Ligne(card_name="Banale", global_frequency=83.0),
              Ligne(card_name="Island", global_frequency=60.0),
              Ligne(card_name="Etude", global_frequency=20.0),
              Ligne(card_name="ETUDE", global_frequency=1.0)]
PALMARES_DES_DECKS = [
    _commandant("Atraxa", 1000, Banale=95.0, Island=90.0, Etude=60.0, Dime=55.0, Pont=40.0,
                Elfe=12.0, ETUDE=11.0),
    _commandant("Krark & Sakashima", 500, Etude=70.0, Eclair=65.0, Pont=51.0),
    _commandant("Boo, Timeless Heroes & Minsc", 300, Eclair=80.0, Elfe=60.0),
    _commandant("Esika // The Prismatic Bridge", 2, Dime=100.0, Etude=100.0, Elfe=100.0),
    # Des titres de decks que les statistiques rangent parmi les commandants.
    _commandant("B3", 6, Etude=100.0), _commandant("Krark & EDH", 4, Eclair=100.0),
]


TRADUCTIONS = [
    Ligne(name="Atraxa", printed_name="Atraxa, cœur de Wöhlrajh"),
    Ligne(name="Esika // The Prismatic Bridge", printed_name="Esika, déesse de l'Arbre"),
    Ligne(name="Krark", printed_name="Krark, l’édenté"),
    Ligne(name="Une légende sans deck", printed_name="Coeur sans deck"),
]


@pytest.fixture(scope="module")
def ref():
    return Referentiel(CATALOGUE, FREQUENCES, PALMARES_DES_DECKS, TRADUCTIONS)


@pytest.fixture
def base(monkeypatch, ref):
    """Fabrique de sessions, branchée partout où l'application en ouvre une."""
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
            "CREATE TABLE user_deck_cards (user_id INT, deck_id TEXT, commander TEXT,"
            " card_name TEXT, quantity INT)",
            "CREATE TABLE user_moxfield_decks (id INTEGER PRIMARY KEY, user_id INT, deck_id TEXT,"
            " name TEXT, commander TEXT)",
            "CREATE TABLE user_opened_sets (user_id INT, set_code TEXT)",
            "CREATE TABLE scryfall_cards (id INT, name TEXT, type_line TEXT)",
            "CREATE TABLE scryfall_card_printings (card_id INT, set_code TEXT, rarity TEXT,"
            " lang TEXT, digital INT)",
            "CREATE TABLE deck_stat_commander (commander TEXT, card_name TEXT, inclusion_rate REAL,"
            " decks_with_card INT, total_decks INT)",
        ):
            conn.execute(text(ddl))
        ajout = text("INSERT INTO deck_stat_commander VALUES (:c, :n, :t, :d, :total)")
        for ligne in PALMARES_DES_DECKS:
            for carte, taux in zip(ligne.cartes.split("\n"), ligne.taux.split(), strict=True):
                conn.execute(ajout, {
                    "c": ligne.commander, "n": carte, "t": float(taux),
                    "d": round(float(taux) * ligne.decks / 100), "total": ligne.decks})
        # Sous dix pour cent, seule la base s'en souvient.
        conn.execute(ajout, {"c": "Atraxa", "n": "Eclair", "t": 4.2, "d": 42, "total": 1000})

    ouvrir = sessionmaker(bind=engine)
    monkeypatch.setattr(disponibilite, "_extensions", {})
    for module in (matcher, commander_swap, user_decks, routes_collection):
        monkeypatch.setattr(module, "SessionLocal", ouvrir)
    for module in (matcher, commander_swap):
        monkeypatch.setattr(module, "referentiel", lambda: ref)
        monkeypatch.setattr(module, "illustrations", lambda session, user_id, noms: {
            nom: f"/{nom}.jpg" for nom in set(noms)})
    return ouvrir


@pytest.fixture
def session(base):
    with base() as s:
        yield s


def _collection(session, *cartes, uid=CELUI_QUI_CHERCHE):
    for nom, quantite in cartes:
        session.execute(text("INSERT INTO user_collection VALUES (:u, :n, :q, 1)"),
                        {"u": uid, "n": nom, "q": quantite})
    session.commit()


def _deck(session, deck_id, commandant, *cartes, uid=CELUI_QUI_CHERCHE):
    session.execute(text("INSERT INTO user_moxfield_decks (user_id, deck_id, name, commander)"
                         " VALUES (:u, :d, :n, :c)"),
                    {"u": uid, "d": deck_id, "n": f"Deck {deck_id}", "c": commandant})
    for nom in cartes:
        session.execute(text("INSERT INTO user_deck_cards VALUES (:u, :d, :c, :n, 1)"),
                        {"u": uid, "d": deck_id, "c": commandant, "n": nom})
    session.commit()


def _extension(session, *cartes, uid=CELUI_QUI_CHERCHE):
    session.execute(text("INSERT INTO user_opened_sets VALUES (:u, 'abc')"), {"u": uid})
    for i, nom in enumerate(cartes):
        session.execute(text("INSERT INTO scryfall_cards VALUES (:i, :n, 'Creature')"),
                        {"i": i, "n": nom})
        session.execute(text("INSERT INTO scryfall_card_printings"
                             " VALUES (:i, 'abc', 'common', 'en', 0)"), {"i": i})
    session.commit()


def _noms(reponse, champ="suggestions"):
    return [c["commander"] for c in reponse[champ]]


# ── Les noms ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("ecriture", [
    "Krark & Sakashima", "Sakashima & Krark", "sakashima + KRARK",
])
def test_une_paire_se_reconnait_dans_les_deux_ordres(ref, ecriture):
    assert ref.commandant(ecriture).nom == "Krark & Sakashima"
    assert ref.commandant(ecriture).couleurs == {"U", "R"}


def test_un_commandant_recto_verso_se_reconnait_sans_son_verso(ref):
    assert ref.commandant("Esika") is ref.commandant("Esika // The Prismatic Bridge")


def test_les_guillemets_et_les_points_ne_changent_pas_un_nom():
    assert cle_commandant("Henzie _Toolbox_ Torre") == cle_commandant('Henzie "Toolbox" Torre')


def test_une_carte_dont_le_nom_porte_une_esperluette_n_est_pas_une_paire(ref):
    trouve = ref.commandant("Minsc & Boo, Timeless Heroes")
    assert trouve.cartes == ("Minsc & Boo, Timeless Heroes",)
    # Les statistiques l'écrivent à l'envers : c'est sous ce nom qu'on les interroge.
    assert trouve.cite == "Boo, Timeless Heroes & Minsc"


def test_un_nom_mal_ecrit_par_les_statistiques_retrouve_celui_du_catalogue():
    """Seuls ceux dont la clé change : la casse et le verso se comparent déjà."""
    lu = Referentiel(CATALOGUE, [Ligne(card_name=nom, global_frequency=1.0) for nom in (
        "Etude", "ETUDE", "Pont", "Minsc &Boo, Timeless Heroes", "Inconnue")], [])
    assert lu.corrections == {nom: "Minsc & Boo, Timeless Heroes" for nom in (
        "Minsc &Boo, Timeless Heroes", "minsc &boo, timeless heroes")}


def test_un_jeton_ne_prend_pas_le_nom_mal_ecrit_d_une_carte():
    """« _____ Goblin » n'est pas le jeton « Goblin », ni « Bind // Liberate » « Bind »."""
    lu = Referentiel(
        [_carte("_____ Goblin"), _carte("Illusion // Reality"), _carte("Bind"),
         _carte("Bind // Liberate"), _carte("Summon: Fenrir"),
         _carte("Goblin", type_line="Token Creature"), _carte("Illusion", type_line="Token Creature")],
        [Ligne(card_name=nom, global_frequency=1.0) for nom in (
            "_____Goblin", "Illusion //Reality", "Bind //Liberate", "Summon:Fenrir", "Goblin")], [])
    assert {ecrit: nom for ecrit, nom in lu.corrections.items() if ecrit != ecrit.lower()} == {
        "_____Goblin": "_____ Goblin", "Illusion //Reality": "Illusion // Reality",
        "Bind //Liberate": "Bind // Liberate", "Summon:Fenrir": "Summon: Fenrir"}
    assert (lu.carte("Goblin").nom, lu.carte("Bind").nom) == ("Goblin", "Bind")
    assert lu.ecritures("_____ Goblin") == ["_____ Goblin", "_____Goblin"]


def test_un_titre_de_deck_n_est_pas_un_commandant(ref):
    assert ref.commandant("B3") is None
    assert ref.commandant("Krark & EDH") is None
    assert len(ref.commandants) == 4


def test_les_illustrations_d_une_paire_suivent_l_ordre_de_ses_cartes(ref):
    paire = ref.commandant("Krark & Sakashima")
    seule = matcher.fiche(paire, {"Sakashima": "/s.jpg"}, {})
    assert seule["commander_cards"] == ["Krark", "Sakashima"]
    # L'illustration absente garde sa place : la page montrait sinon l'une sous
    # le nom de l'autre.
    assert seule["commander_images"] == [None, "/s.jpg"]
    assert seule["commander_image"] == "/s.jpg"
    assert matcher.fiche(paire, {}, {})["commander_image"] is None


def test_une_carte_citee_sous_deux_ecritures_ne_compte_qu_une_fois(ref):
    atraxa = ref.commandant("Atraxa")
    assert [ref.cartes[p].nom for p in atraxa.positions].count("Etude") == 1
    assert ref.ecritures("Etude") == ["Etude", "ETUDE"]


def test_un_referentiel_perime_sert_encore_pendant_sa_relecture(monkeypatch, ref):
    vide, neuf = Referentiel([], [], []), Referentiel(CATALOGUE, FREQUENCES, PALMARES_DES_DECKS)
    lectures = iter([vide, ref, vide, OSError("base injoignable"), neuf, neuf])

    def lire():
        lu = next(lectures)
        if isinstance(lu, Exception):
            raise lu
        return lu
    monkeypatch.setattr(matcher, "_garde", None)
    monkeypatch.setattr(matcher, "_lire", lire)

    def demander():
        recu = matcher.referentiel()
        with matcher._verrou:       # la relecture lancée à part est finie
            return recu
    # Une base encore vide n'est pas retenue ; ensuite, une lecture suffit.
    assert demander() is vide
    assert demander() is ref and demander() is ref
    # Passé l'heure, la base s'est vidée, puis ne répond plus, puis revient.
    monkeypatch.setattr(matcher, "_DUREE", -1)
    assert [demander() is attendu for attendu in (ref, ref, ref, neuf)] == [True] * 4


# ── Chacun ses decks, chacun sa collection ───────────────────────────────────

def test_aucune_fonction_ne_suppose_un_compte():
    """Un identifiant par défaut rendait à tous les propositions du compte 1."""
    for module in (matcher, commander_swap):
        for nom, fonction in inspect.getmembers(module, inspect.isfunction):
            parametre = inspect.signature(fonction).parameters.get("user_id")
            assert parametre is None or parametre.default is inspect.Parameter.empty, nom


def test_les_propositions_viennent_des_decks_du_compte(session):
    _deck(session, "a", "Atraxa")
    _deck(session, "b", "Krark & Sakashima", uid=VOISIN)

    moi = suggest_commanders(session, CELUI_QUI_CHERCHE, "Etude")
    assert _noms(moi) == ["Atraxa"]
    assert [d["deck_id"] for d in moi["suggestions"][0]["decks"]] == ["a"]
    assert _noms(suggest_commanders(session, VOISIN, "Etude")) == ["Krark & Sakashima"]
    assert suggest_commanders(session, SANS_RIEN, "Etude")["suggestions"] == []


def test_la_carte_d_un_voisin_ne_retire_pas_une_proposition(session):
    _deck(session, "a", "Atraxa")
    _deck(session, "b", "Atraxa", "Etude", uid=VOISIN)

    assert _noms(suggest_commanders(session, CELUI_QUI_CHERCHE, "Etude")) == ["Atraxa"]
    chez_lui = suggest_commanders(session, VOISIN, "Etude")
    assert chez_lui["suggestions"] == [] and [d["deck_id"] for d in chez_lui["already"]] == ["b"]


def test_parmi_tous_les_decks_nommes_restent_ceux_du_compte(session):
    _deck(session, "b", "Atraxa", uid=VOISIN)
    toutes = suggest_commanders(session, CELUI_QUI_CHERCHE, "Etude", mode="all")
    assert "Atraxa" in _noms(toutes)
    assert all(not s["decks"] for s in toutes["suggestions"])


def test_la_collection_d_un_voisin_ne_compte_pas(session):
    _collection(session, ("Etude", 1), uid=VOISIN)
    _collection(session, ("Elfe", 1))
    cartes = {c["card_name"] for entree in
              commandants_de_la_collection(session, CELUI_QUI_CHERCHE)["commanders"]
              for c in entree["cards"]}
    assert cartes == {"Elfe"}


# ── Pour une carte ───────────────────────────────────────────────────────────

def test_un_commandant_reste_propose_tant_qu_un_de_ses_decks_n_a_pas_la_carte(session):
    _deck(session, "plein", "Atraxa", "Etude")
    _deck(session, "vide", "Atraxa")
    proposee, = suggest_commanders(session, CELUI_QUI_CHERCHE, "Etude")["suggestions"]
    assert {d["deck_id"]: d["deck_quantity"] for d in proposee["decks"]} == {"plein": 1, "vide": 0}
    assert proposee["inclusion_rate"] == 60.0 and proposee["decks_with_card"] == 600


def test_un_deck_sans_statistiques_est_nomme_plutot_que_tu(session):
    _deck(session, "a", "Unknown")
    _deck(session, "b", "Un Commandant Inédit")
    reponse = suggest_commanders(session, CELUI_QUI_CHERCHE, "Etude")
    assert reponse["suggestions"] == [] and reponse["my_decks"] == 2
    assert {d["deck_id"] for d in reponse["unknown_decks"]} == {"a", "b"}


def test_le_seuil_de_decks_ecarte_un_commandant_a_peine_connu(session):
    tous = suggest_commanders(session, CELUI_QUI_CHERCHE, "Etude", mode="all")
    assert _noms(tous)[0] == "Esika // The Prismatic Bridge"
    connus = suggest_commanders(session, CELUI_QUI_CHERCHE, "Etude", mode="all", min_decks=8)
    assert _noms(connus) == ["Krark & Sakashima", "Atraxa"]


def test_une_carte_recto_verso_se_trouve_sous_ses_deux_noms(session):
    for nom in ("Pont", "Pont // Verso"):
        assert "Atraxa" in _noms(suggest_commanders(session, CELUI_QUI_CHERCHE, nom, mode="all"))


# ── Avec une collection ──────────────────────────────────────────────────────

def _couverture(session, commandant="Atraxa", **options):
    reponse = commandants_de_la_collection(session, CELUI_QUI_CHERCHE, **options)
    return next(c for c in reponse["commanders"] if c["commander"] == commandant)


def test_une_carte_supposee_reste_a_verifier_et_n_a_pas_de_quantite(session):
    _collection(session, ("Dime", 1))
    _extension(session, "Etude")
    atraxa = _couverture(session)
    assert (atraxa["confirmed_count"], atraxa["assumed_count"]) == (1, 1)
    assert (atraxa["card_count"], atraxa["total_value"]) == (2, 50.0)
    assert (atraxa["confirmed_value"], atraxa["assumed_value"]) == (20.0, 30.0)
    supposee = next(c for c in atraxa["cards"] if c["card_name"] == "Etude")
    assert supposee == {"card_name": "Etude", "low_price": 30.0, "owned": 0, "status": "assumed"}


def test_une_carte_supposee_ne_fait_que_departager(session):
    _collection(session, ("Eclair", 1))
    _extension(session, "Etude")
    classement = commandants_de_la_collection(session, CELUI_QUI_CHERCHE)["commanders"]
    # Trente euros à vérifier ne passent pas devant cinq euros possédés.
    assert [(c["commander"], c["confirmed_value"], c["assumed_value"]) for c in classement] == [
        ("Krark & Sakashima", 5.0, 30.0), ("Minsc & Boo, Timeless Heroes", 5.0, 0),
        ("Atraxa", 0, 30.0), ("Esika // The Prismatic Bridge", 0, 30.0)]


def test_une_carte_possedee_prime_sur_la_supposition(session):
    _collection(session, ("Etude", 2))
    _extension(session, "Etude")
    atraxa = _couverture(session)
    assert (atraxa["confirmed_count"], atraxa["assumed_count"]) == (1, 0)


def test_le_second_exemplaire_d_une_carte_jouee_ne_fonde_pas_un_nouveau_deck(session):
    _collection(session, ("Etude", 3), ("Dime", 1))
    _deck(session, "a", "Krark & Sakashima", "Etude")
    assert _couverture(session)["card_count"] == 1
    assert _couverture(session, mode="all")["card_count"] == 2


def test_les_cartes_jouees_partout_ne_distinguent_personne(session):
    _collection(session, ("Banale", 1), ("Island", 10), ("Elfe", 1))
    assert _couverture(session)["total_value"] == 2.0


def test_le_classement_suit_la_valeur_et_respecte_le_seuil_de_decks(session):
    _collection(session, ("Etude", 1), ("Dime", 1), ("Eclair", 1), ("Elfe", 1))
    tous = commandants_de_la_collection(session, CELUI_QUI_CHERCHE)
    assert _noms(tous, "commanders") == [
        "Atraxa", "Esika // The Prismatic Bridge", "Krark & Sakashima",
        "Minsc & Boo, Timeless Heroes"]
    connus = commandants_de_la_collection(session, CELUI_QUI_CHERCHE, min_decks=8)
    assert "Esika // The Prismatic Bridge" not in _noms(connus, "commanders")


def test_seules_les_cent_cartes_les_plus_jouees_comptent(monkeypatch, session):
    _collection(session, ("Etude", 1), ("Elfe", 1))
    assert _couverture(session)["card_count"] == 2
    monkeypatch.setattr(matcher, "PALMARES", 4)
    assert PALMARES == 100 and _couverture(session)["card_count"] == 1


def test_une_collection_vide_ne_propose_rien_et_le_dit(session):
    reponse = commandants_de_la_collection(session, SANS_RIEN)
    assert reponse == {"mode": "available", "collection_known": False, "commanders": []}
    detail = composition(session, SANS_RIEN, "Atraxa")
    assert detail["owned"] == [] and detail["collection_known"] is False
    # Ne rien savoir n'est pas affirmer l'absence.
    assert {c["status"] for c in detail["missing"]} == {"unknown"}


@pytest.mark.parametrize("mode", ["available", "all"])
def test_la_liste_et_le_detail_annoncent_les_memes_comptes(session, mode):
    _collection(session, ("Etude", 1), ("Dime", 1), ("Pont // Verso", 1))
    _extension(session, "Elfe")
    _deck(session, "a", "Krark & Sakashima", "Etude")
    entree, detail = _couverture(session, mode=mode), composition(
        session, CELUI_QUI_CHERCHE, "Atraxa", mode)
    for champ in ("confirmed_count", "confirmed_value", "assumed_count", "assumed_value"):
        assert entree[champ] == detail[champ]
    assert entree["total_value"] == detail["owned_value"]
    assert {c["card_name"] for c in entree["cards"]} == {c["card_name"] for c in detail["owned"]}


def test_une_carte_possedee_mais_jouee_n_est_ni_a_portee_ni_a_acheter(session):
    _collection(session, ("Etude", 1), ("Dime", 1))
    _deck(session, "a", "Krark & Sakashima", "Etude")
    detail = composition(session, CELUI_QUI_CHERCHE, "Atraxa")
    assert [c["card_name"] for c in detail["owned"]] == ["Dime"]
    assert [(c["card_name"], c["status"]) for c in detail["elsewhere"]] == [("Etude", "taken")]
    assert {c["card_name"] for c in detail["missing"]} == {"Pont // Verso", "Elfe"}
    assert all(c["owned"] == 0 for c in detail["missing"])

    tout = composition(session, CELUI_QUI_CHERCHE, "Atraxa", "all")
    assert {c["card_name"] for c in tout["owned"]} == {"Etude", "Dime"} and not tout["elsewhere"]


def test_le_detail_garde_ce_que_lit_la_creation_d_un_deck(session):
    """`deck_new.html` montre les cartes jouées avec le commandant qui manquent."""
    detail = composition(session, SANS_RIEN, "Krark & Sakashima")
    assert detail["missing"][0]["card_name"] == "Etude"
    assert {"card_name", "image_url", "low_price", "inclusion_rate"} <= detail["missing"][0].keys()
    _collection(session, ("Etude", 1))
    entree = commandants_de_la_collection(session, CELUI_QUI_CHERCHE)["commanders"][0]
    assert {"commander", "commander_image", "card_count", "total_value"} <= entree.keys()
    assert composition(session, SANS_RIEN, "Personne") is None


def test_les_game_changers_sont_marques_partout_ou_un_commandant_montre_des_cartes(session):
    """Ces vignettes se dessinent telles quelles, sans repasser par le catalogue :
    la pastille y manquait."""
    def marquees(cartes):
        return {c["card_name"] for c in cartes if c["game_changer"]}

    _collection(session, ("Etude", 1), ("Dime", 1))
    _deck(session, "a", "Krark & Sakashima", "Etude", "Eclair")
    assert marquees(composition(session, CELUI_QUI_CHERCHE, "Atraxa", "all")["owned"]) == {"Etude"}
    assert marquees(composition(session, CELUI_QUI_CHERCHE, "Atraxa")["elsewhere"]) == {"Etude"}
    assert marquees(composition(session, SANS_RIEN, "Atraxa")["missing"]) == {"Etude"}

    atraxa, = _remplacants(candidate="Atraxa")["candidates"]
    assert marquees(atraxa["cards"]["kept"]) == {"Etude"}
    assert marquees(atraxa["cards"]["color"]) == set()
    _deck(session, "b", "Krark & Sakashima", "Dime")
    atraxa, = _remplacants(candidate="Atraxa", deck_id="b")["candidates"]
    assert marquees(atraxa["missing_cards"]) == {"Etude"}

    # Le commandant aussi, et dans une paire la bonne carte des deux.
    assert composition(session, SANS_RIEN, "Krark & Sakashima")["commander_game_changers"] == [
        False, True]


def test_un_deck_a_terminer_recoit_les_cartes_qui_lui_manquent_encore(session, monkeypatch):
    """Retirées après coup des vingt premières, celles du deck ne laissaient bientôt rien."""
    monkeypatch.setattr(matcher, "MANQUANTES", 1)
    _deck(session, "a", "Atraxa", "Etude", "Dime")
    detail = composition(session, CELUI_QUI_CHERCHE, "Atraxa", deck_id="a")
    assert [c["card_name"] for c in detail["missing"]] == ["Pont // Verso"]
    assert (detail["missing_count"], detail["owned"], detail["elsewhere"]) == (2, [], [])


# ── À la place d'un autre ────────────────────────────────────────────────────

def _remplacants(uid=CELUI_QUI_CHERCHE, commandant="Krark & Sakashima", deck_id="a", **options):
    return commander_swap.suggest_swaps(uid, commandant, deck_id=deck_id, **options)


def test_gardee_hors_couleurs_ou_peu_jouee(session):
    _deck(session, "a", "Krark & Sakashima", "Krark", "Etude", "Eclair", "Pont // Verso", "Banale")
    reponse = _remplacants()
    atraxa = next(c for c in reponse["candidates"] if c["commander"] == "Atraxa")
    # Le commandant ne compte pas parmi ses cartes, la carte banale sort du score.
    assert (reponse["deck_card_count"], reponse["scored_count"]) == (4, 3)
    assert (atraxa["kept_count"], atraxa["lost_color_count"],
            atraxa["lost_archetype_count"]) == (2, 1, 0)
    assert atraxa["kept_value"] == 38.0 and atraxa["kept_pct"] == 88.4
    assert atraxa["affinity_value"] == 21.2
    assert "Krark & Sakashima" not in _noms(reponse, "candidates")


def test_un_candidat_que_le_deck_joue_deja_n_est_pas_une_perte(session):
    _deck(session, "a", "Krark & Sakashima", "Atraxa", "Etude")
    atraxa, = _remplacants(candidate="Atraxa")["candidates"]
    assert [(c["card_name"], c["inclusion_rate"]) for c in atraxa["cards"]["kept"]] == [
        ("Etude", 60.0), ("Atraxa", 100.0)]
    assert (atraxa["kept_value"], atraxa["lost_archetype_count"]) == (40.0, 0)
    # Ne garder que lui-même ne suffit pas pour être proposé.
    _deck(session, "b", "Krark & Sakashima", "Atraxa")
    assert _noms(_remplacants(deck_id="b"), "candidates") == []


def test_l_ancien_commandant_est_deja_dans_le_deck(session):
    _deck(session, "a", "Etude & Dime", "Elfe")
    atraxa, = _remplacants(commandant="Etude & Dime", candidate="Atraxa")["candidates"]
    assert [c["card_name"] for c in atraxa["missing_cards"]] == ["Banale"]


def test_une_carte_du_deck_garde_le_nom_qu_il_lui_donne(session):
    # Sous son nom officiel, le deck ne la retrouve pas : elle semblait retirée.
    _deck(session, "a", "Krark & Sakashima", "Et ude")
    atraxa, = _remplacants(candidate="Atraxa")["candidates"]
    assert [(c["card_name"], c["deck_quantity"], c["image_url"])
            for c in atraxa["cards"]["kept"]] == [("Et ude", 1, "/Etude.jpg")]


def test_l_affinite_departage_autrement_que_la_valeur(session):
    _deck(session, "a", "Atraxa", "Etude", "Dime", "Eclair")
    assert _noms(_remplacants(commandant="Atraxa"), "candidates")[0].startswith("Esika")
    assert _noms(_remplacants(commandant="Atraxa", min_decks=8), "candidates") == [
        "Krark & Sakashima", "Minsc & Boo, Timeless Heroes"]
    assert _noms(_remplacants(commandant="Atraxa", sort="affinity", max_colors=2),
                 "candidates")[0] == "Krark & Sakashima"
    assert "Esika // The Prismatic Bridge" not in _noms(
        _remplacants(commandant="Atraxa", max_colors=4), "candidates")


def test_ce_qui_manque_ne_s_achete_que_si_l_on_n_en_a_pas_de_libre(session):
    _deck(session, "a", "Krark & Sakashima", "Eclair", "Elfe")
    _collection(session, ("Dime", 1))
    atraxa = next(c for c in _remplacants()["candidates"] if c["commander"] == "Atraxa")
    # Étude et Dime sont jouées par plus de la moitié de ses decks, comme la
    # carte banale ; l'Île, terrain de base, ne s'ajoute pas à une buylist.
    assert (atraxa["missing_count"], atraxa["missing_value"]) == (3, 100.0)
    assert (atraxa["to_buy_count"], atraxa["to_buy_value"]) == (2, 80.0)


def test_une_carte_supposee_reste_a_acheter_comme_dans_la_buylist(session):
    # La déduire en silence la faisait passer pour confirmée.
    _deck(session, "a", "Krark & Sakashima", "Eclair", "Elfe")
    _collection(session, ("Elfe", 1))
    _extension(session, "Dime")
    atraxa, = _remplacants(candidate="atraxa")["candidates"]
    assert (atraxa["missing_count"], atraxa["to_buy_count"]) == (3, 3)
    # La fiche la dit à vérifier, et la range du même côté.
    dime = next(c for c in atraxa["missing_cards"] if c["card_name"] == "Dime")
    assert (dime["status"], dime["free"]) == ("assumed", 0)


def test_tout_ce_qui_manque_se_compte():
    # Une liste arrêtée à quatorze cartes annonçait « 14 à acheter » à un
    # commandant sur deux, qu'il en manque quinze ou cinquante.
    socle = [_carte(f"Socle {n}", prix=n) for n in range(40)]
    large = Referentiel([_carte("Atraxa", "WUBG"), *socle], [],
                        [_commandant("Atraxa", 1000, **{c.name: 60.0 for c in socle})])
    absentes = commander_swap.manquantes(large, large.commandant("Atraxa"),
                                         {large.position("Socle 39")})
    assert [large.cartes[p].nom for p, _ in absentes] == [
        f"Socle {n}" for n in range(38, -1, -1)]


def test_le_detail_d_un_candidat_nomme_les_cartes_et_leur_taux_exact(session):
    _deck(session, "a", "Krark & Sakashima", "Etude", "Elfe")
    _deck(session, "b", "Minsc & Boo, Timeless Heroes", "Minsc & Boo, Timeless Heroes", "Etude",
          "Elfe")
    atraxa, = _remplacants(candidate="atraxa")["candidates"]
    assert [(c["card_name"], c["inclusion_rate"], c["deck_quantity"])
            for c in atraxa["cards"]["kept"]] == [("Etude", 60.0, 1), ("Elfe", 12.0, 1)]
    assert atraxa["missing_cards"][0]["card_name"] == "Banale"

    krark, = _remplacants(commandant="Minsc & Boo, Timeless Heroes", deck_id="b",
                          candidate="Krark & Sakashima")["candidates"]
    assert [c["card_name"] for c in krark["cards"]["color"]] == ["Elfe"]


def test_une_carte_jouee_a_la_marge_garde_son_vrai_taux(session, ref, monkeypatch):
    # Éclair n'est joué que dans 4,2 % des decks d'Atraxa : sous le plancher du
    # référentiel, mais ce n'est pas « jamais ».
    rouge = Referentiel([*CATALOGUE[1:], _carte("Atraxa", "WUBRG", 10)], FREQUENCES,
                        PALMARES_DES_DECKS)
    monkeypatch.setattr(commander_swap, "referentiel", lambda: rouge)
    _deck(session, "a", "Krark & Sakashima", "Eclair")
    atraxa, = _remplacants(candidate="Atraxa")["candidates"]
    assert atraxa["kept_count"] == 0
    assert [(c["card_name"], c["inclusion_rate"]) for c in atraxa["cards"]["archetype"]] == [
        ("Eclair", 4.2)]


def test_les_taux_se_lisent_dans_l_inventaire_du_compte(session):
    _deck(session, "a", "Krark & Sakashima", "Etude")
    _collection(session, ("Etude", 1), uid=VOISIN)
    atraxa, = _remplacants(candidate="Atraxa")["candidates"]
    assert atraxa["cards"]["kept"][0]["owned"] == 0
    assert Inventaire.charger(session, VOISIN).champs("Etude")["owned"] == 1


# ── Les routes ───────────────────────────────────────────────────────────────

ROUTES = ("/api/commander-suggest?card=Etude", "/api/collection-commanders",
          "/api/v2/commander-build/Atraxa", "/api/commander-search?q=atr",
          "/api/commander-swap?deck=a")


@pytest.fixture
def connecte(client, monkeypatch, base):
    from manamind.routers import commander_swap as routes_swap
    for module in (routes_collection, routes_swap):
        monkeypatch.setattr(module, "get_current_user", lambda mm_token: {"id": CELUI_QUI_CHERCHE})
    return client


@pytest.mark.parametrize("route", ROUTES)
def test_chaque_route_exige_une_session(client, route):
    assert client.get(route).status_code == 401


def test_les_routes_repondent_pour_le_compte_connecte(connecte, session):
    _deck(session, "a", "Krark & Sakashima", "Etude")
    _collection(session, ("Dime", 1))
    for route in ("/api/commander-suggest?card=Dime&mode=all",
                  "/api/collection-commanders?mode=all",
                  "/api/v2/commander-build/Atraxa?mode=all", "/api/commander-swap?deck=a"):
        reponse = connecte.get(route)
        assert reponse.status_code == 200, (route, reponse.text)
    trouves = connecte.get("/api/commander-search?q=at").json()
    assert _noms(trouves, "commanders")[0] == "Atraxa"


@pytest.mark.parametrize("saisie, trouves", [
    ("Déesse", ["Esika // The Prismatic Bridge"]), ("deesse", ["Esika // The Prismatic Bridge"]),
    ("CŒUR", ["Atraxa"]), ("coeur", ["Atraxa"]), ("wohlrajh", ["Atraxa"]),
    ("l’arbre", ["Esika // The Prismatic Bridge"]), ("l'edente", ["Krark & Sakashima"]),
    ("prismatic", ["Esika // The Prismatic Bridge"]), ("a", []), ("", []),
    ("Atraxa, cœur de Wöhlrajh" + " et la suite" * 20, []),
])
def test_un_commandant_se_cherche_comme_on_le_tape(connecte, saisie, trouves):
    """Sans ligature, sans accent, avec l'apostrophe d'un téléphone, ou un nom très long."""
    reponse = connecte.get("/api/commander-search", params={"q": saisie})
    assert (reponse.status_code, _noms(reponse.json(), "commanders")) == (200, trouves)


def test_un_commandant_trouve_par_son_nom_francais_le_montre(session):
    en_francais, = matcher.chercher_commandants(session, CELUI_QUI_CHERCHE, "deesse")
    en_anglais, = matcher.chercher_commandants(session, CELUI_QUI_CHERCHE, "bridge")
    assert (en_francais["printed_name"], en_anglais["printed_name"]) == (
        "Esika, déesse de l'Arbre", None)


def test_le_deck_d_un_autre_compte_est_introuvable(connecte, session):
    _deck(session, "chez-lui", "Atraxa", "Etude", uid=VOISIN)
    for route in ("/api/commander-swap?deck=chez-lui",
                  "/api/commander-swap?deck=chez-lui&candidate=Esika"):
        reponse = connecte.get(route)
        assert reponse.status_code == 404 and "introuvable" in reponse.json()["error"]


def test_un_deck_sans_commandant_en_cherche_un(connecte, session):
    _deck(session, "a", None, "Etude", "Dime")
    reponse = connecte.get("/api/commander-swap?deck=a").json()
    # À valeur égale, le commandant connu par le plus de decks passe devant.
    assert _noms(reponse, "candidates")[:2] == ["Atraxa", "Esika // The Prismatic Bridge"]
    assert (reponse["deck_id"], reponse["deck_name"]) == ("a", "Deck a")


def test_les_refus_disent_quoi_faire(connecte, session):
    _deck(session, "a", "Atraxa", "Etude")
    for route, code in (("/api/commander-swap", 400), ("/api/commander-suggest?card=%20", 400),
                        ("/api/v2/commander-build/Personne", 404),
                        ("/api/commander-swap?deck=a&candidate=Personne", 404)):
        reponse = connecte.get(route)
        assert reponse.status_code == code and reponse.json()["error"], route


def test_les_routes_doublons_de_la_disponibilite_ont_disparu(connecte):
    for route in ("/api/card-source", "/api/card-in-decks"):
        assert connecte.get(route, params={"name": "Sol Ring"}).status_code == 404
