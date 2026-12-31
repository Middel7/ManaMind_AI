"""Cartes inutilisées : ce que l'accueil en annonce est ce que leur page montre."""
from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from manamind import accueil, cartes_inutilisees
from manamind.cartes_inutilisees import classer, lister, popularite, repond
from manamind.disponibilite import Inventaire, cle
from manamind.nouveautes import compacte
from manamind.recommandations import Referentiel
from manamind.roles_deck import Carte

EZURI = {"deck_id": "ezuri", "name": "Elfes", "commander": "Ezuri, Renegade Leader"}
TALRAND = {"deck_id": "talrand", "name": "Drakes", "commander": "Talrand, Sky Summoner"}
VERT, BLEU = frozenset("G"), frozenset("U")


def _base(*cartes, citations=(), potentiels=()):
    return Referentiel({compacte(carte.nom): carte for carte in cartes},
                       citations={nom: (compacte(nom), decks) for nom, decks in citations},
                       potentiels=dict(potentiels))


def _citee(nom, part, deck=EZURI):
    return {"card_name": nom, "inclusion_rate": part, "deck_id": deck["deck_id"],
            "deck_name": deck["name"], "commander": deck["commander"]}


# ── Où se joue une carte ─────────────────────────────────────────────────────

def test_la_popularite_est_une_part_des_decks_de_ses_couleurs():
    base = _base(Carte("Elvish Archdruid", identite=VERT),
                 citations=[("Elvish Archdruid", 300)], potentiels=[(VERT, 4000), (BLEU, 100)])
    assert popularite(base, "elvisharchdruid") == 7.5


def test_une_carte_citee_sous_deux_ecritures_garde_la_plus_jouee():
    base = Referentiel({"summonixion": Carte("Summon: Ixion")},
                       citations={"Summon: Ixion": ("summonixion", 40),
                                  "Summon:Ixion": ("summonixion", 900)},
                       ecritures={"summonixion": ("Summon:Ixion",)},
                       potentiels={frozenset(): 1000})
    assert popularite(base, "summonixion") == 90.0


def test_sans_statistique_la_popularite_est_inconnue_et_non_nulle():
    base = _base(Carte("Alpha"), potentiels=[(frozenset(), 5000)])
    assert popularite(base, "alpha") is None
    assert popularite(base, "carteinconnue") is None


def test_un_taux_infime_ne_se_lit_pas_dans_aucun_deck():
    base = _base(Carte("Alpha"), citations=[("Alpha", 1)], potentiels=[(frozenset(), 90_000)])
    assert popularite(base, "alpha") == 0.1


def test_la_liste_suit_le_pourcentage_que_montre_chaque_carte():
    base = _base(Carte("Alpha"), Carte("Beta"), Carte("Gamma"), Carte("Delta"),
                 citations=[("Alpha", 500), ("Beta", 90), ("Gamma", 200)],
                 potentiels=[(frozenset(), 1000)])
    places = classer(["alpha", "beta", "gamma", "delta"], [_citee("Beta", 64.0)], base)
    # Alpha est plus jouée que Beta partout ailleurs, mais Beta se montre à 64 %.
    assert [(place.cle, place.part) for place in places] == [
        ("beta", 64.0), ("alpha", 50.0), ("gamma", 20.0), ("delta", 0.0)]


def test_une_carte_recto_verso_retrouve_son_deck():
    base = _base(Carte("Bilbo, Luckwearer // Burglar's Plot"))
    place, = classer([cle("Bilbo, Luckwearer // Burglar's Plot")],
                     [_citee("Bilbo, Luckwearer // Burglar's Plot", 12.0)], base)
    assert (place.meilleur["deck_id"], place.utile) == ("ezuri", True)


# ── Filtres ──────────────────────────────────────────────────────────────────

def test_une_couleur_suffit_et_l_incolore_se_demande():
    golgari, signet = Carte("Alpha", identite=frozenset("BG")), Carte("Arcane Signet")
    assert repond(golgari, ["G", "W"], [])
    assert not repond(golgari, ["W"], [])
    assert not repond(golgari, ["C"], [])
    assert repond(signet, ["C"], [])
    assert not repond(signet, ["G"], [])


def test_le_type_se_lit_dans_la_ligne_de_type():
    carte = Carte("Alpha", "Legendary Artifact Creature — Golem")
    assert repond(carte, [], ["creature", "Land"])
    assert not repond(carte, [], ["Instant"])


def test_une_carte_que_le_catalogue_ignore_ne_repond_a_aucun_filtre():
    assert repond(None, [], [])
    assert not repond(None, ["C"], [])
    assert not repond(None, [], ["Creature"])


# ── Un compte ────────────────────────────────────────────────────────────────

class Lecture:
    """Rend les cartes demandées, dans l'ordre reçu : la requête est propre à PostgreSQL."""

    def __init__(self):
        self.demandes = []

    def execute(self, _requete, parametres):
        self.demandes.append(parametres)
        cles = parametres["cles"]
        page = cles[parametres["offset"]:][:parametres["limit"]]
        champs = ("scryfall_id", "set_code", "finish", "printing_unknown", "rarity", "image_small",
                  "image_normal", "type_line", "mana_cost", "mana_value", "color_identity",
                  "game_changer", "unit_price")
        return SimpleNamespace(fetchall=lambda: [
            SimpleNamespace(cle=k, card_name=k, total=len(cles), ajoutee=datetime(2026, 12, 1),
                            **dict.fromkeys(champs)) for k in page])


@pytest.fixture
def compte(monkeypatch):
    """Sept cartes possédées, une seule dans un deck, et deux commandants connus."""
    cartes = [Carte("Elvish Archdruid", "Creature — Elf Druid", identite=VERT),
              Carte("Beast Whisperer", "Creature — Elf Druid", identite=VERT),
              Carte("Rhystic Study", "Enchantment", identite=BLEU),
              Carte("Drake Haven", "Enchantment", identite=BLEU),
              Carte("Sol Ring", "Artifact"), Carte("Mind Stone", "Artifact"),
              Carte("Alpha", "Artifact")]
    base = _base(*cartes, citations=[("Rhystic Study", 700), ("Mind Stone", 90)],
                 potentiels=[(VERT, 1000), (BLEU, 1000), (frozenset(), 1000)])
    inventaire = Inventaire({cle(carte.nom): 1 for carte in cartes}, {"sol ring": {"ezuri": 1}})
    taux = {EZURI["commander"]: [("Sol Ring", 90.0), ("Elvish Archdruid", 60.0),
                                 ("Beast Whisperer", 9.9)],
            TALRAND["commander"]: [("Drake Haven", 10.0), ("Elvish Archdruid", 95.0)]}
    decks = [EZURI, TALRAND]

    def charger(_session, _user_id, seuil):
        contenu = {deck["deck_id"]: inventaire.cartes_du_deck(deck["deck_id"]) for deck in decks}
        return accueil._Compte(
            decks, [], inventaire, contenu,
            {deck: {compacte(k) for k in cles} for deck, cles in contenu.items()},
            {"ezuri": accueil.Repere(EZURI["commander"], VERT),
             "talrand": accueil.Repere(TALRAND["commander"], BLEU)},
            {nom: [couple for couple in couples if couple[1] >= seuil]
             for nom, couples in taux.items()}, base.cartes)

    monkeypatch.setattr(accueil, "_charger", charger)
    monkeypatch.setattr(cartes_inutilisees, "referentiel", lambda _session: base)
    monkeypatch.setattr(Inventaire, "charger", classmethod(lambda _cls, _session, _uid: inventaire))
    return Lecture()


def test_les_cartes_pour_mes_decks_sont_celles_de_l_accueil(compte):
    page = lister(compte, 1, pour_mes_decks=True)
    annoncees = accueil.cartes_utiles(compte, 1)
    # Sol Ring est déjà dans un deck, Beast Whisperer sous le seuil, et Elvish Archdruid
    # n'entre pas dans un deck bleu, quoi qu'en disent ses 95 %.
    assert [cle(c["card_name"]) for c in annoncees] == ["elvish archdruid", "drake haven"]
    assert [c["card_name"] for c in page["items"]] == ["elvish archdruid", "drake haven"]
    assert page["total"] == page["fit_total"] == len(annoncees)


def test_toutes_les_cartes_sans_deck_y_sont_une_seule_fois(compte):
    page = lister(compte, 1)
    assert [c["card_name"] for c in page["items"]] == [
        "rhystic study", "elvish archdruid", "drake haven", "beast whisperer", "mind stone",
        "alpha"]
    assert page["total"] == page["unused_total"] == 6


def test_chaque_carte_dit_ou_elle_se_joue(compte):
    cartes = {c["card_name"]: c for c in lister(compte, 1)["items"]}
    assert cartes["elvish archdruid"]["best"] == {
        "deck_id": "ezuri", "deck_name": "Elfes", "commander": EZURI["commander"], "rate": 60.0}
    # Sous le seuil de l'accueil, le deck se cite encore : la carte n'y va pas pour autant.
    assert cartes["beast whisperer"]["best"]["rate"] == 9.9
    assert not cartes["beast whisperer"]["fit"]
    assert (cartes["rhystic study"]["popularity"], cartes["rhystic study"]["best"]) == (70.0, None)
    assert cartes["alpha"]["popularity"] is None
    assert cartes["alpha"]["status"] == "free"


def test_un_filtre_ne_change_pas_les_nombres_de_la_collection(compte):
    page = lister(compte, 1, couleurs=["G"], types=["creature"], limit=1)
    assert [c["card_name"] for c in page["items"]] == ["elvish archdruid"]
    assert (page["total"], page["unused_total"], page["fit_total"]) == (2, 6, 2)


def test_une_page_vide_ne_lit_pas_la_base(compte):
    page = lister(compte, 1, couleurs=["R"])
    assert (page["items"], page["total"], page["collection_known"]) == ([], 0, True)
    assert compte.demandes == []


# ── Route ────────────────────────────────────────────────────────────────────

def test_la_liste_exige_une_session(client: TestClient):
    assert client.get("/api/v2/collection/unused").status_code == 401
