"""Recommandations : ce que l'analyse propose, met en doute et explique.

Les calculs tournent sans base, sur un catalogue et des statistiques de poche.
La lecture d'un compte et les routes passent par SQLite, avec les deux
fonctions de PostgreSQL qu'elles emploient rejouées en Python. Les decks sont
inventés ; les cartes citées existent, parce que leurs noms sont le sujet.
"""
from __future__ import annotations

import asyncio
import re
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from mtgdb.db.models.card import normalize_card_name
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from manamind import (
    card_commander_matcher,
    disponibilite,
    nouveautes,
    recommandations,
    user_decks,
)
from manamind.diagnostic_deck import Role
from manamind.nouveautes import compacte
from manamind.recommandations import (
    AJOUTS_MAX,
    LIGNE_MAX,
    POIDS,
    Commandant,
    Deck,
    Reference,
    Referentiel,
    Stat,
    adequation,
    ajouts,
    analyser,
    arrondi,
    besoin,
    choisir_reference,
    cle_de_liste,
    confiance,
    enumerer,
    lier,
    lift,
    meneurs,
    parties,
    pourcentage,
    proposer,
    recommander,
    retenir,
    retraits,
    score,
    specificite,
    synergie,
    tenue,
)
from manamind.roles_deck import Carte
from manamind.routers import collection as routes_collection, recommendations as routes

MENEUSE = "Meneuse des marais"
# Douze cartes que jouent six decks sur dix : de quoi faire un deck ordinaire.
SOUTIENS = [f"Soutien {i}" for i in range(12)]
INTRUSE = "Intruse"
# De quoi porter un deck à cent cartes : en dessous, la liste est en chantier.
MARAIS = {"Swamp": 90}
# La fin de toute phrase qui dit deux cartes « liées » : ce que l'on en sait, sans plus.
LIEN = " : elles se jouent dans le même type de decks."


def _carte(nom, *roles, identite="", type_line="Sorcery", cout=2.0, porte=(), recompense=(),
           legale=True):
    return Carte(nom=nom, type_line=type_line, cout=cout, identite=frozenset(identite),
                 roles=frozenset(roles), porte=frozenset(porte), recompense=frozenset(recompense),
                 legale=legale)


def _deck(cartes, taux, *, fiches=(), inconnues=(), decks=1000, commandant=MENEUSE, cout_moyen=None,
          recentes=(), ignorees=(), partout=5_000, voisines=(), combos=None, paire=False):
    """Un deck de `cartes`, parmi `decks` decks qui jouent `taux` ({carte: %}).

    Une carte que `fiches` ne décrit pas est un rituel sans rôle. Tous
    commandants confondus, un deck sur vingt joue chaque carte. Les voisines des
    cartes `ignorees` n'ont pas été calculées.
    """
    quantites = cartes if isinstance(cartes, dict) else dict.fromkeys(cartes, 1)
    catalogue = {compacte(nom): _carte(nom) for nom in (*quantites, *taux, commandant)
                 if nom not in inconnues}
    catalogue["swamp"] = _carte("Swamp", type_line="Basic Land — Swamp", cout=0)
    catalogue |= {compacte(carte.nom): carte for carte in fiches}
    return Deck(
        quantites.items(), commandant, Reference(Commandant(commandant, decks, cout_moyen, paire)),
        Referentiel(cartes=catalogue,
                    potentiels={carte.identite: 100_000 for carte in catalogue.values()},
                    recentes=frozenset(map(compacte, recentes)),
                    decrites=frozenset(catalogue) - set(map(compacte, ignorees))),
        {compacte(nom): Stat(round(decks * part / 100), part, partout, (nom,))
         for nom, part in taux.items()},
        [(compacte(a), compacte(b), .8) for a, b in voisines], combos)


def _ajouts(deck):
    return {carte["card_name"]: carte for carte in ajouts(deck, proposer(deck))}


def _codes(raisons):
    return [raison["code"] for raison in raisons]


def _texte(raisons, code):
    return next(raison["text"] for raison in raisons if raison["code"] == code)


# ── Une carte, plusieurs écritures ───────────────────────────────────────────

ECRITURES = [
    ("Summon: Fenrir", "Summon:Fenrir"), ("Knights' Charge", "Knights'Charge"),
    ("Wear // Tear", "Wear //Tear"), ("Wear / Tear", "Wear //Tear"),
    ("Bala Ged Recovery // Bala Ged Sanctuary", "Bala Ged Recovery"),
    ("Spell Pierce", "SPELLPIERCE"),
]


@pytest.mark.parametrize("liste, statistiques", ECRITURES)
def test_une_carte_deja_dans_le_deck_n_est_jamais_proposee(liste, statistiques):
    assert cle_de_liste(liste) == compacte(statistiques) != ""
    deck = _deck([liste], {statistiques: 80.0, "Autre carte": 50.0})
    assert list(_ajouts(deck)) == ["Autre carte"]


def test_un_ajout_porte_son_nom_officiel_un_retrait_celui_du_deck():
    officielle = _carte("Wear // Tear")
    propose = _deck([], {"Wear //Tear": 60.0}, fiches=[officielle])
    assert list(_ajouts(propose)) == ["Wear // Tear"]
    joue = _deck({"Wear / Tear": 1}, {"Wear //Tear": 2.0}, fiches=[officielle])
    assert [carte["card_name"] for carte in retraits(joue)] == ["Wear / Tear"]


# ── Les calculs ──────────────────────────────────────────────────────────────

def test_une_donnee_absente_ne_vaut_pas_zero():
    assert sum(POIDS.values()) == pytest.approx(1)
    assert score({"popularite": .8, "synergie": None, "specificite": None, "besoin": None}) == (
        pytest.approx(.8))
    assert score({"popularite": .8, "synergie": 0, "specificite": None, "besoin": None}) == (
        pytest.approx(.6 * .8 / .85))
    assert score({"popularite": None}) == 0


def test_lift():
    # Dix fois plus jouée ici que dans l'ensemble des decks de ses couleurs.
    assert lift(50, 5_000, 100_000, 100_000) == pytest.approx(10, abs=.01)
    assert lift(5, 5_000, 100_000, 1_000) == pytest.approx(1)
    # Deux decks ne font pas une signature.
    assert lift(100, 1_000, 100_000, 2) == pytest.approx(10)
    # Une carte neuve n'est encore dans aucun compte général : on n'en sait rien.
    assert lift(30, 0, 100_000, 1_000) is None


def test_composantes_bornees():
    assert specificite(None) is None
    assert [specificite(valeur) for valeur in (0, .5, 1, 32, 500)] == [0, 0, 0, 1, 1]
    assert [synergie(voisines) for voisines in (0, 2, 4, 9)] == [0, .5, 1, 1]
    assert besoin([]) == 0
    assert besoin([Role(0, 4.0)]) == 1


def test_entre_deux_cartes_aussi_rares_l_isolee_sort_d_abord():
    assert tenue(2, 1000, 0) < tenue(2, 1000, 2) < tenue(2, 1000, 4) == tenue(2, 1000, 9)
    assert tenue(2, 1000, 1) < tenue(10, 1000, 1)


def test_nombres_montres():
    assert [confiance(decks) for decks in (0, 4, 5, 19, 20, 99, 100)] == [
        "none", "none", "low", "low", "medium", "medium", "good"]
    assert [adequation(note) for note in (.6, .5, .2)] == ["strong", "good", "fair"]
    # Le seuil de l'accueil se compare au même arrondi ; un taux infime n'est pas nul.
    assert [arrondi(taux) for taux in (19.96, 67.84, .004, 0)] == [20.0, 67.8, .1, 0.0]
    assert [pourcentage(taux) for taux in (.4, 1.2, 67.8)] == ["moins de 1 %", "1 %", "68 %"]
    assert enumerer(["A"]) == "A"
    assert enumerer(["A", "B", "C"]) == "A, B et C"


def test_un_lien_vaut_dans_les_deux_sens():
    liens = lier([("a", "b", .7), ("c", "a", .9), ("a", "a", 1), ("x", "y", .8)], {"b", "c"})
    assert liens == {"a": ["c", "b"]}
    # La même paire citée par ses deux cartes ne compte qu'une fois.
    assert lier([("a", "b", .7), ("b", "a", .6)], {"b"}) == {"a": ["b"]}


# ── Les decks auxquels on compare ────────────────────────────────────────────

PAIRE = "Malcolm, Keen-Eyed Navigator & Vial Smasher the Fierce"
CONNUS = {parties(c.nom): c for c in (
    Commandant("Teysa Karlov", 1000), Commandant(PAIRE, 420, paire=True),
    Commandant("Rograkh, Son of Rohgahh", 900), Commandant("Tymna the Weaver", 300),
    Commandant("Rograkh, Son of Rohgahh & Tymna the Weaver", 2, paire=True),
    Commandant("Esika, God of the Tree", 800), Commandant("Commandante discrète", 3),
    Commandant("Commandante rare", 8), Commandant("Commandante peu jouée", 40),
)}


def _reference(commandant, *cartes):
    return choisir_reference(commandant, set(map(cle_de_liste, cartes)), CONNUS)


def test_un_commandant_connu_se_retrouve_sous_toutes_ses_ecritures():
    assert _reference("Teysa Karlov").texte == (
        "Comparé à 1\u202f000 decks de ce commandant.")
    inversee = "Vial Smasher the Fierce & Malcolm, Keen-Eyed Navigator"
    assert _reference(inversee).commandant.nom == PAIRE
    assert _reference("Esika, God of the Tree // The Prismatic Bridge").decks == 800


def test_la_paire_se_devine_si_l_autre_commandant_est_dans_la_liste():
    trouvee = _reference("Vial Smasher the Fierce", "Malcolm, Keen-Eyed Navigator", "Sol Ring")
    assert (trouvee.commandant.nom, trouvee.substitut) == (PAIRE, "paire")
    assert trouvee.texte == (f"Comparé à 420 decks de la paire {PAIRE} : les deux cartes sont dans "
                             "votre deck.")
    # Sans elle, on ne devine pas.
    seule = _reference("Vial Smasher the Fierce", "Sol Ring")
    assert (seule.decks, seule.fiable) == (0, False)
    assert seule.texte.startswith("Aucun deck public de ce commandant n’est connu")


def test_une_paire_trop_rare_se_compare_a_sa_moitie_la_plus_jouee():
    reference = _reference("Tymna the Weaver & Rograkh, Son of Rohgahh")
    assert (reference.commandant.nom, reference.substitut) == ("Rograkh, Son of Rohgahh", "moitié")
    assert reference.texte == ("Trop peu de decks jouent cette paire : comparé à 900 decks menés "
                               "par Rograkh, Son of Rohgahh seul.")


@pytest.mark.parametrize("commandant", [None, "", "Unknown"])
def test_un_deck_sans_commandant_ne_se_compare_pas(commandant):
    reference = _reference(commandant)
    assert reference.decks == 0
    assert reference.texte == (
        "Ce deck n’a pas de commandant : indiquez-le pour le comparer à d’autres.")


def test_la_reference_dit_ses_limites():
    assert _reference("Commandante discrète").texte == (
        "Seulement 3 decks publics de ce commandant : trop peu pour comparer le vôtre.")
    assert _reference("Commandante rare").texte == (
        "Comparé à 8 decks de ce commandant. C’est trop peu pour trancher : à lire comme des "
        "idées.")
    assert _reference("Commandante peu jouée").texte == (
        "Comparé à 40 decks de ce commandant. C’est peu : à lire comme une indication.")


def test_un_commandant_dont_le_nom_porte_une_esperluette():
    carte = "Minsc & Boo, Timeless Heroes"
    assert meneurs(carte, {compacte(carte)}) == {compacte(carte)}
    # Les statistiques l'ont pris pour une paire, rangée dans l'autre ordre.
    assert meneurs("Boo, Timeless Heroes & Minsc", {compacte(carte)}) == {compacte(carte)}
    assert len(meneurs(PAIRE, set())) == 2


# ── Les ajouts ───────────────────────────────────────────────────────────────

def test_ce_qui_ne_se_propose_pas():
    deck = _deck(
        ["Sol Ring"],
        {"Sol Ring": 90.0, "Arcane Signet": 80.0, MENEUSE: 40.0, "Trop rare": .9,
         "Interdite": 60.0, "Hors couleurs": 50.0, "Titre d’un deck": 45.0},
        fiches=[_carte(MENEUSE, identite="B"), _carte("Interdite", legale=False),
                _carte("Hors couleurs", identite="WB")],
        inconnues=["Titre d’un deck"])
    assert list(_ajouts(deck)) == ["Arcane Signet"]


def test_moins_de_cinq_decks_ne_proposent_rien():
    deck = _deck(["Sol Ring"], {"Sol Ring": 100.0, "Arcane Signet": 100.0}, decks=4)
    assert deck.stats == {}
    assert _ajouts(deck) == {} and retraits(deck) == []
    assert all(role.reference is None for role in deck.roles.values())


def test_une_carte_vue_dans_un_seul_deck_ne_se_propose_que_frequente():
    taux = {"Une fois sur douze": 8.3, "Deux fois sur douze": 16.7}
    assert list(_ajouts(_deck([], taux, decks=12))) == ["Deux fois sur douze"]
    # Une sur cinq atteint le seuil de l'accueil, qui l'annonce : elle est dans la liste.
    assert list(_ajouts(_deck([], {"Une fois sur cinq": 20.0}, decks=5))) == ["Une fois sur cinq"]


def test_la_liste_s_arrete_sans_jamais_ecarter_une_carte_frequente():
    def garder(frequentes, rares):
        taux = {f"F{i}": 25.0 for i in range(frequentes)} | {f"R{i}": 2.0 for i in range(rares)}
        gardees = retenir(proposer(_deck([], taux)))
        return len(gardees), sum(p.stat.taux >= 20 for p in gardees)

    assert garder(100, 400) == (AJOUTS_MAX, 100)
    assert garder(300, 50) == (300, 300)


def test_une_carte_du_joueur_reste_dans_la_liste():
    propositions = proposer(_deck([], {f"R{i}": 9.0 - i / 100 for i in range(400)}))
    siennes = {propositions[10].cle, propositions[-1].cle}
    gardees = retenir(propositions, siennes)
    # Elle garde sa place dans l'ordre : la posséder ne la fait pas monter.
    assert gardees == [*propositions[:AJOUTS_MAX], propositions[-1]]


def test_les_dernieres_places_vont_d_abord_aux_cartes_que_la_page_sait_filtrer():
    # Liées au deck, les cartes à 2 % passent devant les autres dans l'ordre des notes.
    liees = {f"L{i}": 2.0 for i in range(300)}
    seules = {f"S{i}": 12.0 for i in range(40)}
    voisines = [(liee, soutien) for liee in liees for soutien in SOUTIENS[:4]]
    propositions = proposer(_deck(SOUTIENS, dict.fromkeys(SOUTIENS, 60.0) | liees | seules,
                                  voisines=voisines))
    assert propositions[0].stat.taux == 2.0
    gardees = retenir(propositions)
    assert len(gardees) == AJOUTS_MAX
    assert sum(p.stat.taux == 12.0 for p in gardees) == 40
    # L'ordre reste celui des notes.
    assert gardees == [p for p in propositions if p in gardees]


def test_les_ajouts_suivent_leur_note():
    taux = dict.fromkeys(SOUTIENS, 60.0) | {"Populaire": 40.0, "Liée": 38.0}
    voisines = [("Liée", soutien) for soutien in SOUTIENS[:4]]
    assert list(_ajouts(_deck(SOUTIENS, taux, voisines=voisines))) == ["Liée", "Populaire"]
    # Un lien que l'on ignore n'est pas un lien absent : il ne la fait pas descendre.
    seule, ignoree = (proposer(_deck(SOUTIENS, taux | {"Liée": 0}, ignorees=ignorees))[0].note
                      for ignorees in ((), ["Populaire"]))
    assert ignoree > seule


@pytest.mark.parametrize("terrains, ailleurs", [
    ({"Swamp": 59}, "les autres decks de ce commandant en comptent 9 environ"),
    # Trop courte ou trop longue, une liste se compare à proportion.
    ({}, "à taille égale, les autres decks de ce commandant en comptent 8 environ"),
    ({"Swamp": 90}, "à taille égale, les autres decks de ce commandant en comptent 8 environ"),
])
def test_un_role_qui_manque_se_dit_en_premier(terrains, ailleurs):
    sorts = [f"Sort {i}" for i in range(40)]
    pioches = [f"Pioche {i}" for i in range(10)]
    deck = _deck(dict.fromkeys(sorts, 1) | terrains, dict.fromkeys(sorts + pioches, 90.0),
                 partout=90_000, fiches=[_carte(nom, "pioche") for nom in pioches])
    carte = _ajouts(deck)["Pioche 0"]
    assert carte["reason"] == "Pioche : votre deck en a moins que les autres."
    assert _codes(carte["reasons"]) == ["need", "popularity"]
    assert carte["reasons"][0]["text"] == (
        f"Votre deck ne compte aucune carte de pioche ; {ailleurs}.")


@pytest.mark.parametrize("nombre, texte, court", [
    (1, None, "Jouée par une partie des decks de ce commandant."),
    (2, "Liée à Soutien 0 et Soutien 1, déjà dans votre deck",
     "Liée à Soutien 0 et une autre de vos cartes."),
    (3, "Liée à Soutien 0, Soutien 1 et Soutien 2, déjà dans votre deck",
     "Liée à Soutien 0 et 2 autres de vos cartes."),
    (7, "Liée à Soutien 0, Soutien 1 et 5 autres cartes de votre deck",
     "Liée à Soutien 0 et 6 autres de vos cartes."),
])
def test_les_cartes_liees_se_nomment(nombre, texte, court):
    deck = _deck(SOUTIENS, dict.fromkeys(SOUTIENS, 60.0) | {"Ajout": 10.0},
                 voisines=[("Ajout", soutien) for soutien in SOUTIENS[:nombre]])
    carte = _ajouts(deck)["Ajout"]
    assert carte["reason"] == court
    if texte is None:
        assert _codes(carte["reasons"]) == ["popularity"]
    else:
        assert carte["reasons"][0]["text"] == f"{texte}{LIEN}"
        assert carte["reasons"][0]["cards"] == SOUTIENS[:min(nombre, 6)]


def test_une_carte_jouee_partout_n_explique_rien():
    deck = _deck(SOUTIENS, dict.fromkeys(SOUTIENS, 60.0) | {"Ajout": 10.0}, partout=30_000,
                 voisines=[("Ajout", soutien) for soutien in SOUTIENS])
    assert deck.actives == set()
    assert _codes(_ajouts(deck)["Ajout"]["reasons"]) == ["popularity"]


def test_un_nom_court_ne_designe_qu_une_carte():
    norn, autres = "Elesh Norn, Grand Cenobite", ["Jin-Gitaxias, Core Augur", "Sheoldred, One"]
    voisines = [("Ajout", nom) for nom in [*autres, norn]]
    taux = dict.fromkeys([*autres, norn], 40.0) | {"Ajout": 10.0}
    citer = _ajouts(_deck([*autres, norn], taux, voisines=voisines))["Ajout"]
    assert citer["reasons"][0]["text"] == (
        f"Liée à Elesh Norn, Jin-Gitaxias et Sheoldred, déjà dans votre deck{LIEN}")
    # Menée par une autre Norn, la phrase ne doit pas laisser croire qu'elle parle d'elle.
    ambigu = _ajouts(_deck([*autres, norn], taux, voisines=voisines,
                           commandant="Elesh Norn, Mother of Machines"))["Ajout"]
    assert ambigu["reasons"][0]["text"] == (
        "Liée à «\u00a0Elesh Norn, Grand Cenobite\u00a0», Jin-Gitaxias et Sheoldred, déjà dans "
        f"votre deck{LIEN}")


def test_un_nom_court_ne_designe_pas_la_carte_dont_on_parle():
    ajout, voisine = "Aurelia, Exemplar of Justice", "Aurelia, the Warleader"
    taux = dict.fromkeys([voisine, *SOUTIENS], 40.0) | {ajout: 10.0}
    carte = _ajouts(_deck([voisine, *SOUTIENS], taux,
                          voisines=[(ajout, voisine), (ajout, SOUTIENS[0])]))[ajout]
    assert carte["reasons"][0]["text"] == (
        "Liée à «\u00a0Aurelia, the Warleader\u00a0» et Soutien 0, déjà dans votre "
        f"deck{LIEN}")


def test_un_nom_court_ne_commence_pas_un_autre():
    cites = ["Danitha Capashen, Paragon", "Danitha, New Benalia's Light", "Sai, Master"]
    voisines = [("Ajout", nom) for nom in cites]
    taux = dict.fromkeys(cites, 40.0) | {"Ajout": 10.0}
    carte = _ajouts(_deck(cites, taux, voisines=voisines))["Ajout"]
    assert carte["reasons"][0]["text"] == (
        "Liée à «\u00a0Danitha Capashen, Paragon\u00a0», «\u00a0Danitha, New Benalia's "
        f"Light\u00a0» et Sai, déjà dans votre deck{LIEN}")


def test_le_theme_se_prouve_par_un_compte():
    elfes = [_carte(nom, type_line="Creature — Elf", porte={"elf"}) for nom in SOUTIENS]
    taux = dict.fromkeys(SOUTIENS, 60.0) | {"Reine": 12.0}
    reine = _carte("Reine", type_line="Creature — Elf", porte={"elf"}, recompense={"elf"})
    carte = _ajouts(_deck(SOUTIENS, taux, fiches=[*elfes, reine]))["Reine"]
    assert carte["reason"] == "Profite de vos 12 Elfes."
    # Neuf Elfes ne font pas un thème.
    assert "theme" not in _codes(_ajouts(
        _deck(SOUTIENS[:9], taux, fiches=[*elfes, reine]))["Reine"]["reasons"])


def test_une_signature_se_dit_sans_fausse_precision():
    deck = _deck([], {"Trois fois": 15.6, "Trente fois": 160 / 1.02, "Ordinaire": 5.0},
                 partout=5_000)
    signatures = {nom: [r["text"] for r in carte["reasons"] if r["code"] == "signature"]
                  for nom, carte in _ajouts(deck).items()}
    assert signatures == {
        "Trois fois": ["3 fois plus jouée avec ce commandant que dans l’ensemble des decks de ses "
                       "couleurs."],
        "Trente fois": ["Beaucoup plus jouée avec ce commandant que dans l’ensemble des decks de "
                        "ses couleurs."],
        "Ordinaire": []}


def test_une_carte_recente_ne_passe_pas_pour_une_signature():
    deck = _deck([], {"Nouvelle": 60.0}, recentes=["Nouvelle"], partout=600)
    carte = _ajouts(deck)["Nouvelle"]
    assert carte["recent"] and carte["overall_rate"] is None
    assert _codes(carte["reasons"]) == ["recent", "popularity"]


def test_une_ligne_de_vignette_reste_courte():
    long = "Nom interminable d’une carte qui déborde de sa vignette"
    noms = [f"{long} {i}" for i in range(12)]
    deck = _deck([*noms, INTRUSE, "Moitié de combo"],
                 dict.fromkeys(noms, 60.0) | {"Ajout": 10.0, INTRUSE: 1.0, "Moitié de combo": 1.0},
                 voisines=[(a, nom) for a in ("Ajout", INTRUSE) for nom in noms[:3]],
                 combos={compacte("Moitié de combo"): [(noms[1], False)]})
    lignes = [carte["reason"] for carte in [*_ajouts(deck).values(), *retraits(deck)]]
    # Le nom ne tient pas sur la vignette : l'ajout comme le retrait s'en passent.
    assert sorted(lignes) == [
        "Liée à 3 cartes de votre deck.",
        "Peu jouée avec ce commandant, mais liée à 3 cartes de votre deck.",
        "Peut former un combo avec une autre carte de votre deck."]
    assert max(map(len, lignes)) <= LIGNE_MAX


# ── Les retraits ─────────────────────────────────────────────────────────────

def _examiner(cartes=(*SOUTIENS, INTRUSE), taux=None, terrains=MARAIS, **reste):
    """L'intruse, telle que la jugent les retraits d'un deck par ailleurs ordinaire.

    None si elle y tient sa place : elle n'est alors pas dans la liste.
    """
    deck = _deck(dict.fromkeys(cartes, 1) | terrains,
                 dict.fromkeys(SOUTIENS, 60.0) | {INTRUSE: 1.0} if taux is None else taux, **reste)
    return next((carte for carte in retraits(deck) if carte["card_name"] == INTRUSE), None)


def test_plusieurs_indices_font_une_candidate():
    carte = _examiner()
    assert carte["verdict"] == "candidate"
    assert _codes(carte["reasons"]) == ["rare", "isolated"]
    assert carte["reasons"][0]["text"] == (
        "Présente dans 1 % des decks de ce commandant. Peu jouée ne veut pas dire mauvaise.")
    assert carte["reason"] == (
        "Peu jouée avec ce commandant, et sans lien fort avec le reste du deck.")
    absente = _examiner(taux=dict.fromkeys(SOUTIENS, 60.0))
    assert (absente["in_stats"], absente["inclusion_rate"], absente["decks"]) == (False, 0.0, 0)
    assert absente["reasons"][0]["text"] == (
        "Aucun des 1\u202f000 decks publics de ce commandant ne la joue. C’est peut-être votre "
        "choix.")


ELFES = [_carte(nom, porte={"elf"}) for nom in SOUTIENS]
PIOCHES = [f"Pioche {i}" for i in range(12)]
# {cas: (ce qui change, sa première raison de rester)}
PROTEGEES = {
    "liste en chantier": ({"terrains": {}}, None),
    "carte récente": ({"recentes": [INTRUSE]}, "recent"),
    "moins de vingt decks": ({"decks": 19}, None),
    "deux voisines dans le deck": (
        {"voisines": [(INTRUSE, SOUTIENS[0]), (SOUTIENS[1], INTRUSE)]}, "partners"),
    "combo possible": ({"combos": {compacte(INTRUSE): [(SOUTIENS[3], False)]}}, "combo"),
    "thème du deck": ({"fiches": [*ELFES, _carte(INTRUSE, recompense={"elf"})]}, "theme"),
    "stratégie peu commune": ({"taux": dict.fromkeys(SOUTIENS, 2.0) | {INTRUSE: 1.0}}, None),
    "jouée par un deck sur douze": (
        {"taux": dict.fromkeys(SOUTIENS, 60.0) | {INTRUSE: 8.0}}, None),
    "rôle qui manque au deck": (
        {"taux": dict.fromkeys([*SOUTIENS, *PIOCHES], 60.0) | {INTRUSE: 1.0},
         "fiches": [_carte(nom, "pioche") for nom in (INTRUSE, *PIOCHES)]}, "need"),
}


@pytest.mark.parametrize("cas", PROTEGEES)
def test_jamais_candidate(cas):
    options, raison = PROTEGEES[cas]
    carte = _examiner(**options)
    assert carte["verdict"] == "uncertain"
    assert _codes(carte["keep_reasons"])[:1] == ([raison] if raison else [])


SOLIDES = {
    "quatre voisines dans le deck": {"voisines": [(INTRUSE, nom) for nom in SOUTIENS[:4]]},
    "combo présent": {"combos": {compacte(INTRUSE): [(SOUTIENS[5], False), (SOUTIENS[3], True)]}},
    "jouée par un deck sur cinq": {"taux": dict.fromkeys(SOUTIENS, 60.0) | {INTRUSE: 20.0}},
}


@pytest.mark.parametrize("cas", SOLIDES)
def test_une_carte_solide_n_est_ni_montree_ni_expliquee(cas, monkeypatch):
    expliquees = []
    for raisons in ("_raisons_de_retirer", "_raisons_de_garder"):
        monkeypatch.setattr(recommandations, raisons,
                            lambda deck, cle, *_: expliquees.append(cle) or [])
    assert _examiner(**SOLIDES[cas]) is None
    # Les douze cartes qui portent le deck non plus : rien ne se calcule pour elles.
    assert expliquees == []


def test_on_ne_dit_isolee_que_ce_que_l_on_sait():
    ignoree = _examiner(ignorees=[INTRUSE])
    assert (ignoree["verdict"], _codes(ignoree["reasons"])) == ("uncertain", ["rare"])
    # Dans une liste à peine commencée, rien n'a encore de voisines.
    debut = _examiner(cartes=[*SOUTIENS[:4], INTRUSE])
    assert "isolated" not in _codes(debut["reasons"])
    # Un combo, même possible, la rattache à une autre carte.
    combo = _examiner(combos={compacte(INTRUSE): [(SOUTIENS[3], False)]})
    assert "isolated" not in _codes(combo["reasons"])


def test_un_nom_inconnu_se_verifie_avant_de_se_juger():
    carte = _examiner(taux=dict.fromkeys(SOUTIENS, 60.0), inconnues=[INTRUSE])
    assert (carte["verdict"], carte["inclusion_rate"]) == ("uncertain", None)
    assert carte["reason"] == "Nom inconnu du catalogue, à vérifier."
    assert _codes(carte["reasons"]) == ["unknown"]


def test_un_combo_nomme_l_autre_carte():
    # Un combo complet retiendrait la carte, si le format ne l'interdisait pas.
    complet = _examiner(fiches=[_carte(INTRUSE, legale=False)], combos={
        compacte(INTRUSE): [(SOUTIENS[5], False), (SOUTIENS[3], True)]})
    # Celui qui ne demande rien d'autre passe devant une simple possibilité.
    assert complet["keep_reasons"][0] == {
        "code": "combo", "text": "Forme un combo avec Soutien 3, aussi dans votre deck.",
        "cards": ["Soutien 3", "Soutien 5"]}
    possible = _examiner(combos={compacte(INTRUSE): [("Heliod, Sun-Crowned", False)]})
    assert possible["keep_reasons"][0]["text"] == (
        "Peut former un combo avec «\u00a0Heliod, Sun-Crowned\u00a0», aussi dans votre deck.")
    assert possible["reason"] == "Peut former un combo avec «\u00a0Heliod, Sun-Crowned\u00a0»."


def test_la_liste_commence_par_la_plus_facile_a_retirer():
    cartes = {**dict.fromkeys(SOUTIENS, 1), **MARAIS, "Isolée": 1, "Liée": 1, "Discrète": 2}
    taux = dict.fromkeys(SOUTIENS, 60.0) | {"Isolée": 3.0, "Liée": 3.0, "Discrète": 8.0}
    deck = _deck(cartes, taux, voisines=[("Liée", nom) for nom in SOUTIENS[:2]])
    lignes = [(ligne["card_name"], ligne["verdict"], ligne["quantity"]) for ligne in retraits(deck)]
    assert lignes == [
        ("Isolée", "candidate", 1), ("Discrète", "uncertain", 2), ("Liée", "uncertain", 1)]


def test_un_role_en_surplus_nomme_les_autres_cartes_qui_le_tiennent():
    masses = [f"Colère {i}" for i in range(8)]
    sorts = [f"Sort {i}" for i in range(12)]
    taux = dict.fromkeys(sorts, 60.0) | {nom: 40.0 - i for i, nom in enumerate(masses)}
    taux |= {masses[0]: 1.0} | {f"Autre {i}": 50.0 for i in range(12)}

    def colere(terrains):
        deck = _deck(dict.fromkeys([*masses, *sorts], 1) | terrains, taux,
                     fiches=[_carte(nom, "masse", "interaction") for nom in masses])
        return next(carte for carte in retraits(deck) if carte["card_name"] == masses[0])

    carte = colere(MARAIS)
    assert carte["verdict"] == "candidate"
    assert carte["reason"] == "Peu jouée, et votre deck compte déjà 8 destructions de masse."
    surplus = next(raison for raison in carte["reasons"] if raison["code"] == "surplus")
    # Cent onze cartes : la moyenne des autres est ramenée à cette taille.
    assert surplus["text"].endswith(" ailleurs à taille égale.")
    # Ce qui resterait sans elle, du plus joué au moins joué : jamais un échange.
    assert surplus["cards"] == masses[1:]
    assert surplus["text"].startswith("Votre deck compte déjà 8 destructions de masse, contre ")
    # La même liste, en chantier : elle a commencé par ses destructions, rien n'est de trop.
    assert "surplus" not in _codes(colere({})["reasons"])


def test_une_carte_chere_pese_quand_le_deck_coute_deja_cher():
    chere = {"fiches": [_carte(INTRUSE, cout=7.0)], "voisines": [(INTRUSE, SOUTIENS[0])]}
    carte = _examiner(cout_moyen=1.5, **chere)
    assert (carte["verdict"], _codes(carte["reasons"])) == ("candidate", ["rare", "curve"])
    assert carte["reason"] == "Peu jouée avec ce commandant, et vos sorts coûtent déjà cher."
    assert _codes(_examiner(cout_moyen=2.0, **chere)["reasons"]) == ["rare"]
    assert _codes(_examiner(cout_moyen=1.5, terrains={}, **chere)["reasons"]) == ["rare"]


def test_un_terrain_pese_quand_le_deck_en_compte_trop():
    terrains = [f"Terrain {i}" for i in range(40)]
    sorts = [f"Sort {i}" for i in range(59)]
    deck = _deck([*terrains, *sorts], dict.fromkeys([*sorts, *terrains[1:]], 60.0),
                 fiches=[_carte(nom, type_line="Land", cout=0) for nom in terrains])
    carte = retraits(deck)[0]
    assert (carte["card_name"], carte["verdict"]) == ("Terrain 0", "candidate")
    assert carte["reasons"][1]["text"] == (
        "Votre deck compte déjà 40 terrains, quand la plupart en jouent de 26 à 37.")


def test_une_carte_interdite_passe_avant_tout_indice():
    interdite = {"fiches": [_carte(INTRUSE, legale=False)]}
    # Ni sa popularité, ni ses liens, ni le peu de decks comparés n'y changent rien.
    carte = _examiner(taux={INTRUSE: 40.0}, decks=19,
                      voisines=[(INTRUSE, nom) for nom in SOUTIENS[:4]], **interdite)
    assert carte["verdict"] == "candidate"
    assert carte["reason"] == "Cette carte n’est pas autorisée en Commander."
    assert _codes(carte["reasons"]) == ["banned"]
    deck = _deck({**dict.fromkeys([*SOUTIENS, "Isolée", INTRUSE], 1), **MARAIS},
                 dict.fromkeys(SOUTIENS, 60.0) | {INTRUSE: 40.0}, **interdite)
    assert [carte["card_name"] for carte in retraits(deck)[:2]] == [INTRUSE, "Isolée"]
    # Celle qui n'est pas encore sortie n'est admise nulle part, sans être interdite.
    a_venir = _examiner(recentes=[INTRUSE], **interdite)
    assert (a_venir["verdict"], _codes(a_venir["keep_reasons"])) == ("uncertain", ["recent"])


def test_ni_commandant_ni_terrain_de_base_dans_les_retraits():
    deck = _deck({MENEUSE: 1, "Forest": 12, "Snow-Covered Swamp": 3, "Wastes": 1, "Sol Ring": 1},
                 {"Sol Ring": 2.0})
    assert [ligne["card_name"] for ligne in retraits(deck)] == ["Sol Ring"]
    assert deck.taille == 18


def test_aucune_phrase_ne_propose_un_echange_ni_ne_condamne():
    phrases = []
    for options, *_ in PROTEGEES.values():
        taux = options.get("taux", dict.fromkeys(SOUTIENS, 60.0)) | {"Ajout": 30.0}
        options = options | {"taux": taux}
        cartes = dict.fromkeys([*SOUTIENS, INTRUSE], 1) | options.pop("terrains", MARAIS)
        deck = _deck(cartes, **options)
        for ligne in [*_ajouts(deck).values(), *retraits(deck)]:
            phrases += [ligne["reason"], *(r["text"] for r in ligne["reasons"]),
                        *(r["text"] for r in ligne.get("keep_reasons", ()))]
    assert len(set(phrases)) > 15
    for phrase in phrases:
        assert phrase.endswith("."), phrase
        assert not re.search(r"remplac|échang|devez|devriez|inutile|edhrec", phrase, re.I), phrase


# ── La lecture d'un compte ───────────────────────────────────────────────────

ESIKA = "Esika, God of the Tree // The Prismatic Bridge"
# (nom, type, coût, identité, autorisée, tags)
CATALOGUE = [
    (ESIKA, "Legendary Creature — God // Legendary Enchantment", 3, "WUBRG", 1, ()),
    ("Bala Ged Recovery // Bala Ged Sanctuary", "Sorcery // Land", 3, "G", 1, ("regrowth-any",)),
    ("Summon: Fenrir", "Enchantment Creature — Saga Wolf", 3, "G", 1, ("ramp",)),
    ("Cultivate", "Sorcery", 3, "G", 1, ("land ramp",)),
    ("Regrowth", "Sorcery", 2, "G", 1, ("regrowth-any",)),
    ("Sol Ring", "Artifact", 1, "", 1, ("mana rock",)),
    ("Primeval Titan", "Creature — Giant", 6, "G", 0, ()),
    ("Forest", "Basic Land — Forest", 0, "G", 1, ()),
    ("Naturalize", "Instant", 2, "G", 1, ()),
    ("Llanowar Elves", "Creature — Elf Druid", 1, "G", 1, ()),
    # Un jeton et une carte d'art portent parfois le nom d'une vraie carte.
    ("Sol Ring", "Token Artifact", 0, "", 0, ()),
    ("Regrowth // Regrowth", "Card // Card", 0, "", 0, ()),
]
STATISTIQUES = [
    ("Bala Ged Recovery", 200, 40.0), ("Summon:Fenrir", 150, 30.0), ("Cultivate", 300, 60.0),
    ("CULTIVATE", 5, 1.0), ("Regrowth", 175, 35.0), ("Sol Ring", 400, 80.0),
    ("Primeval Titan", 250, 50.0), ("Forest", 450, 90.0), ("Esika, God of the Tree", 10, 2.0),
    ("Jardin suspendu", 225, 45.0),     # un titre de deck, pris pour une carte
    ("Naturalize", 4, 0.8), ("Llanowar Elves", 3, 0.6),     # trop rares pour être proposées
]
DECKS = {
    (1, "jardin", "Jardin des dieux"): {
        ESIKA: 1, "Bala Ged Recovery // Bala Ged Sanctuary": 1, "Summon: Fenrir": 1, "Cultivate": 1,
        "Forest": 8, "Faute de frape": 1, "Naturalize": 1, "Llanowar Elves": 1},
    (1, "verger", "Le verger"): {"Regrowth": 1, "Sol Ring": 1, "Forest": 9},
    (2, "voisin", "Chez le voisin"): {"Cultivate": 1},
}


@pytest.fixture
def base(monkeypatch):
    """Fabrique de sessions, sur une base où deux comptes ont leurs decks."""
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fonctions(connexion, _):
        connexion.create_function("mm_normalize_name", 1, normalize_card_name)
        connexion.create_function(
            "split_part", 3, lambda valeur, sep, n: (valeur.split(sep) + [""] * n)[n - 1])

    with engine.begin() as conn:
        def remplir(table, colonnes, lignes):
            conn.execute(text(f"CREATE TABLE {table} ({', '.join(colonnes)})"))
            champs = ", ".join(f":{i}" for i in range(len(colonnes)))
            for ligne in lignes:
                conn.execute(text(f"INSERT INTO {table} VALUES ({champs})".replace(":", ":c")),
                             {f"c{i}": valeur for i, valeur in enumerate(ligne)})

        remplir("scryfall_cards", ("id", "name", "type_line", "mana_value", "color_identity",
                                   "legal_commander", "mana_cost", "oracle_text"),
                [(i, *carte[:5], None, None) for i, carte in enumerate(CATALOGUE)])
        remplir("scryfall_card_tags", ("card_id", "tag_name"),
                [(i, tag) for i, carte in enumerate(CATALOGUE) for tag in carte[5]])
        remplir("deck_stat_commander",
                ("commander", "card_name", "decks_with_card", "inclusion_rate", "total_decks"),
                [("Esika, God of the Tree", *ligne, 500) for ligne in STATISTIQUES])
        remplir("deck_stat_commander_curve", ("commander", "decks", "avg_mana_value"),
                [("Esika, God of the Tree", 480, 3.2)])
        remplir("deck_stat_global", ("card_name", "decks_count"),
                [(nom, 20 * decks) for nom, decks, _ in STATISTIQUES])
        remplir("card_neighbors", ("card_name", "neighbor", "similarity"),
                [("Regrowth", "Summon:Fenrir", .9), ("Bala Ged Recovery", "Regrowth", .8)])
        remplir("user_moxfield_decks", ("id", "user_id", "deck_id", "name", "commander"),
                [(i, *deck, ESIKA) for i, deck in enumerate(DECKS)])
        remplir("user_deck_cards", ("user_id", "deck_id", "card_name", "quantity"),
                [(uid, deck_id, nom, quantite) for (uid, deck_id, _), cartes in DECKS.items()
                 for nom, quantite in cartes.items()])
        remplir("user_collection", ("user_id", "card_name", "quantity", "printing_id"),
                [(1, "Sol Ring", 2, 7), (1, "Cultivate", 1, 7)])
        remplir("user_opened_sets", ("user_id", "set_code"), [])

    ouvrir = sessionmaker(bind=engine)
    monkeypatch.setattr(nouveautes, "_cache", {})
    monkeypatch.setattr(nouveautes, "_cartes_recentes", lambda _session: {})
    monkeypatch.setattr(nouveautes, "_decks_par_identite",
                        lambda _session: {frozenset("WUBRG"): 100_000})
    monkeypatch.setattr(recommandations, "deck_combos", lambda _session, _uid, deck_id: {deck_id: {
        "detected": [{"cards": ["Cultivate", "Llanowar Elves"]}] if deck_id == "jardin" else [],
        "potential": [{"cards": ["Naturalize", "Summon: Fenrir"]}] if deck_id == "jardin" else []}})
    monkeypatch.setattr(disponibilite, "_extensions", {})
    for module in (routes, routes_collection, user_decks):
        monkeypatch.setattr(module, "SessionLocal", ouvrir)
    return ouvrir


@pytest.fixture
def jardin(base):
    with base() as session:
        return recommander(session, 1, "jardin")


def test_l_analyse_d_un_deck(jardin):
    assert jardin["deck"] == {"deck_id": "jardin", "name": "Jardin des dieux", "commander": ESIKA}
    # Le nombre de decks est celui dont les taux sont tirés, pas celui de la courbe.
    assert jardin["reference"] == {
        "commander": "Esika, God of the Tree", "substitute": False, "decks": 500,
        "confidence": "good", "text": "Comparé à 500 decks de ce commandant."}
    assert jardin["collection_known"] is True
    assert jardin["diagnostic"]["size"]["cards"] == 15
    assert jardin["diagnostic"].keys() == {"size", "scaled", "note", "roles", "lands", "colors"}


def test_les_ajouts_lus_en_base(jardin):
    # Ni la carte interdite, ni le terrain de base, ni le commandant, ni le titre
    # de deck, ni ce que la liste contient déjà sous une autre écriture.
    assert [carte["card_name"] for carte in jardin["additions"]] == ["Sol Ring", "Regrowth"]
    anneau, regain = jardin["additions"]
    assert anneau.keys() >= {
        "card_name", "inclusion_rate", "decks", "overall_rate", "fit", "roles", "land", "recent",
        "reason", "reasons", "owned", "used", "free", "opened", "unknown_printing", "deck_count",
        "status", "deck_quantity"}
    assert (anneau["inclusion_rate"], anneau["overall_rate"], anneau["roles"]) == (
        80.0, 8.0, ["acceleration"])
    # Deux exemplaires, dont un dans le verger.
    assert (anneau["status"], anneau["free"]) == ("free", 1)
    assert anneau["reasons"][-1] == {
        "code": "available", "text": "Vous en avez un exemplaire libre.", "cards": []}
    # La table des voisines porte l'écriture des statistiques, la phrase le nom officiel.
    assert regain["reasons"][0]["cards"] == ["Summon: Fenrir", "Bala Ged Recovery"]
    assert (regain["status"], _codes(regain["reasons"])[-1]) == ("missing", "popularity")


def test_les_retraits_lus_en_base(jardin):
    # Trois cartes sont jouées par 30 % des decks au moins, et un combo complet retient
    # Llanowar Elves, que presque personne ne joue.
    faute, rare = jardin["cuts"]
    assert (faute["card_name"], faute["in_stats"]) == ("Faute de frape", False)
    assert _texte(faute["reasons"], "unknown") == (
        "Le catalogue ne connaît pas cette carte : vérifiez son nom.")
    assert (rare["card_name"], rare["in_stats"], rare["inclusion_rate"], rare["decks"]) == (
        "Naturalize", True, .8, 4)
    assert rare["keep_reasons"][0] == {
        "code": "combo", "text": "Peut former un combo avec Summon: Fenrir, aussi dans votre deck.",
        "cards": ["Summon: Fenrir"]}
    assert rare.keys() >= {
        "quantity", "verdict", "reason", "reasons", "roles", "land", "status", "deck_quantity"}


def test_chaque_carte_du_deck_a_son_taux(jardin):
    # L'analyse les cite toutes, pas seulement celles à examiner. La carte écrite de
    # deux façons garde son meilleur taux ; un nom inconnu n'en a pas.
    assert jardin["rates"] == {
        "Bala Ged Recovery // Bala Ged Sanctuary": 40.0, "Summon: Fenrir": 30.0, "Cultivate": 60.0,
        "Faute de frape": None, "Naturalize": .8, "Llanowar Elves": .6}


def test_deux_decks_du_meme_commandant_ne_se_melangent_pas(base):
    with base() as session:
        verger = recommander(session, 1, "verger")
    assert [carte["card_name"] for carte in verger["additions"]] == [
        "Cultivate", "Bala Ged Recovery // Bala Ged Sanctuary", "Summon: Fenrir"]
    assert verger["rates"] == {"Sol Ring": 80.0, "Regrowth": 35.0}


def test_le_deck_d_un_autre_compte_n_existe_pas(base):
    with base() as session:
        assert analyser(session, 1, "voisin") is None
        assert recommander(session, 2, "jardin") is None


def test_un_deck_vide_ou_sans_commandant(base):
    with base() as session:
        session.execute(text("INSERT INTO user_moxfield_decks VALUES (8, 1, 'vide', NULL, :c)"),
                        {"c": ESIKA})
        session.execute(text("INSERT INTO user_moxfield_decks VALUES (9, 1, 'orphelin', '', NULL)"))
        session.execute(text("INSERT INTO user_deck_cards VALUES (1, 'orphelin', 'Sol Ring', 1)"))
        vide, orphelin = (recommander(session, 1, deck_id) for deck_id in ("vide", "orphelin"))
    # Rien à retirer d'un deck vide, mais de quoi commencer.
    assert vide["deck"]["name"] == ESIKA and vide["cuts"] == []
    assert vide["additions"][0]["card_name"] == "Sol Ring"
    assert orphelin["deck"] == {"deck_id": "orphelin", "name": "Deck sans nom", "commander": None}
    assert orphelin["additions"] == orphelin["cuts"] == []
    assert orphelin["reference"]["commander"] is None
    assert orphelin["reference"]["confidence"] == "none"
    assert orphelin["diagnostic"]["size"]["text"].startswith("Ce deck compte 1 carte : ")
    assert all(role["missing"] is None for role in orphelin["diagnostic"]["roles"])


def test_le_prechargement_ne_retarde_ni_n_empeche_le_demarrage(monkeypatch):
    monkeypatch.setattr(nouveautes, "_cache", {})
    rouvrir = threading.Event()

    def injoignable():
        rouvrir.wait(5)
        raise RuntimeError("base injoignable")

    lus = []
    monkeypatch.setattr(recommandations, "SessionLocal", injoignable)
    recommandations.precharger(lambda: lus.append("commandants"))
    fil, = [fil for fil in threading.enumerate() if fil.name == "recommandations"]
    assert fil.daemon and fil.is_alive() and lus == []
    rouvrir.set()
    fil.join(5)
    assert not fil.is_alive() and nouveautes._cache == {}
    # L'échec de l'une n'empêche pas l'autre.
    assert lus == ["commandants"]


def test_le_serveur_precharge_les_deux_referentiels(monkeypatch):
    import server

    lectures = []
    monkeypatch.setattr(server.subprocess, "run",
                        lambda *args, **options: SimpleNamespace(returncode=0, stderr=""))
    monkeypatch.setattr(server, "_get_deck_engine", lambda: None)
    monkeypatch.setattr(recommandations, "precharger", lambda *autres: lectures.append(autres))

    async def demarrer():
        async with server.lifespan(server.app):
            pass

    asyncio.run(demarrer())
    assert lectures == [(card_commander_matcher.referentiel,)]


def test_la_premiere_lecture_du_jour_ne_se_fait_qu_une_fois(monkeypatch):
    monkeypatch.setattr(nouveautes, "_cache", {})
    lectures = []

    def lire(_session):
        lectures.append(1)
        threading.Event().wait(.05)
        return Referentiel(cartes={})

    monkeypatch.setattr(recommandations, "_lire_referentiel", lire)
    fils = [threading.Thread(target=recommandations.referentiel, args=(None,)) for _ in range(4)]
    for fil in fils:
        fil.start()
    for fil in fils:
        fil.join(5)
    assert len(lectures) == 1


# ── Les routes ───────────────────────────────────────────────────────────────

ANALYSE = "/api/v2/decks/{}/recommendations"


@pytest.fixture
def connecter(client: TestClient, base, monkeypatch):
    """Connecte le client à un compte de la base."""
    import server

    from manamind import auth

    def comme(uid, role="user"):
        compte = {"id": uid, "email": "x@example.org", "display_name": "Essai", "role": role}
        monkeypatch.setitem(server.app.dependency_overrides, auth.get_current_user, lambda: compte)
        monkeypatch.setattr(routes_collection, "get_current_user", lambda mm_token=None: compte)
        return client
    return comme


@pytest.mark.parametrize("chemin", [ANALYSE.format("jardin"), "/api/deck-trim?deck=jardin"])
def test_sans_session_401(client: TestClient, chemin):
    client.cookies.clear()
    assert client.get(chemin).status_code == 401


def test_la_route_d_analyse(connecter):
    client = connecter(1)
    reponse = client.get(ANALYSE.format("jardin"))
    assert reponse.status_code == 200
    assert reponse.json().keys() == {"deck", "reference", "collection_known", "additions", "cuts",
                                     "rates", "roles", "diagnostic"}
    # Ni la source des statistiques, ni une note : seulement ce qu'elles permettent de dire.
    assert "edhrec" not in reponse.text.lower()
    assert not re.search(r'"(score|note_\w+|weights|components)"', reponse.text)
    for deck_id in ("voisin", "inexistant"):
        assert client.get(ANALYSE.format(deck_id)).status_code == 404


def test_alleger_suit_le_meme_classement(connecter, jardin):
    client = connecter(1)
    reponse = client.get("/api/deck-trim?deck=jardin").json()
    assert [carte["card_name"] for carte in reponse["results"]] == [
        carte["card_name"] for carte in jardin["cuts"]]
    assert reponse["results"] == [
        {"rank": 1, "card_name": "Faute de frape", "quantity": 1, "inclusion_rate": None,
         "decks_with_card": 0, "in_stats": False, "total_decks": 500},
        {"rank": 2, "card_name": "Naturalize", "quantity": 1, "inclusion_rate": .8,
         "decks_with_card": 4, "in_stats": True, "total_decks": 500}]
    assert (reponse["commander"], reponse["total_decks"], reponse["error"]) == (ESIKA, 500, None)
    # Faute d'identifiant, le commandant désigne le plus ancien de ses decks.
    assert client.get("/api/deck-trim", params={"commander": ESIKA}).json() == reponse
    for recherche in ("?deck=voisin", "?commander=Inconnue", ""):
        assert client.get(f"/api/deck-trim{recherche}").status_code == 404


# ── Le moteur réservé aux administrateurs ────────────────────────────────────

MOTEUR = [("POST", "/api/deck/analyze"), ("POST", "/api/engine/start"),
          ("GET", "/api/deck/explanation?commander=Esika&card=Sol+Ring")]


@pytest.fixture
def moteur(client: TestClient, monkeypatch):
    """Le client, dans un rôle donné, face à un moteur en panne."""
    from manamind import auth
    from manamind.routers import engine

    def en_panne():
        raise RuntimeError("C:/modeles/secret.pkl introuvable")

    monkeypatch.setattr(engine, "_get_engine", en_panne)
    monkeypatch.setattr(engine, "_engine_ready", lambda: True)

    def comme(role):
        monkeypatch.setattr(auth, "get_current_user", lambda mm_token=None: {
            "id": 1, "email": "x@example.org", "display_name": "Essai", "role": role})
        return client
    return comme


@pytest.mark.parametrize("methode, chemin", MOTEUR)
def test_le_moteur_exige_une_session_et_le_role(client: TestClient, moteur, methode, chemin):
    client.cookies.clear()
    assert client.request(methode, chemin, json={}).status_code == 401
    assert moteur("user").request(methode, chemin, json={}).status_code == 403


def test_un_administrateur_passe_et_lit_du_francais(moteur):
    client = moteur("admin")
    assert client.post("/api/engine/start").json() == {"status": "already_ready"}
    vide = client.post("/api/deck/analyze", json={"decklist": ["Sol Ring"]})
    assert (vide.status_code, vide.json()) == (400, {"error": "Indiquez le commandant du deck."})
    illisible = client.post("/api/deck/analyze", content=b"{")
    assert (illisible.status_code, illisible.json()) == (
        400, {"error": "Demande illisible : rechargez la page."})
    # La panne va au journal, pas à l'écran.
    for reponse in (client.post("/api/deck/analyze", json={"commander": "A", "decklist": ["B"]}),
                    client.get(MOTEUR[2][1])):
        assert reponse.status_code == 503
        assert "secret" not in reponse.text and "indisponible" in reponse.json()["error"]
