"""Nouvelles cartes : lesquelles, pour quel deck, et à quel point elles y tiennent."""
from __future__ import annotations

from contextlib import nullcontext
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from manamind import nouveautes
from manamind.nouveautes import (
    commandants_connus,
    compacte,
    decks_potentiels,
    ecritures,
    lift,
    nouveautes_des_decks,
)


def test_les_decks_potentiels_sont_ceux_dont_l_identite_admet_la_carte():
    par_identite = {frozenset("W"): 100, frozenset("WU"): 50, frozenset("U"): 70}
    # Une carte blanche : les decks blancs et bleu-blanc.
    assert decks_potentiels(par_identite, {"W"}) == 150
    # Une carte incolore se joue partout.
    assert decks_potentiels(par_identite, set()) == 220


def test_le_lift_rapporte_l_inclusion_aux_decks_potentiels():
    # 1,93 % des decks du commandant ; 115 des 375 104 decks potentiels.
    assert lift(1.93, 115, 375104) == 62.95
    assert lift(0, 115, 375104) is None
    assert lift(1.93, 0, 375104) is None


def test_le_plancher_garde_la_part_sous_100():
    assert lift(50.0, 40, 20) == 0.5


# ── Reconnaître une carte et un commandant ───────────────────────────────────

@pytest.mark.parametrize("cite, officiel", [
    # Le verso n'est jamais cité par les statistiques.
    ("Bilbo, Luckwearer", "Bilbo, Luckwearer // Burglar's Plot"),
    # Une espace perdue, une espace en trop.
    ("Summon:Fenrir", "Summon: Fenrir"),
    ("Dr. Mc Coy", "Dr. McCoy"),
    ("Wear //Tear", "Wear // Tear"),
    ("Lim-Dul's Vault", "Lim-Dûl's Vault"),
])
def test_une_carte_se_reconnait_malgre_son_ecriture(cite, officiel):
    assert compacte(cite) == compacte(officiel) != ""


def test_un_nom_absent_n_a_pas_de_cle():
    assert compacte(None) == compacte("") == ""


ESIKA = "Esika, God of the Tree // The Prismatic Bridge"
KRATOS = "Atreus, Impulsive Son & Kratos, Stoic Father"


def test_un_commandant_se_cherche_sous_son_nom_entier_puis_ses_faces_avant():
    assert ecritures("Talrand, Sky Summoner") == ["talrand, sky summoner"]
    assert ecritures("Minsc & Boo, Timeless Heroes") == [
        "minsc & boo, timeless heroes", "boo, timeless heroes & minsc"]
    # Rangé dans les statistiques sous sa seule face avant.
    assert ecritures(ESIKA) == [ESIKA.lower(), "esika, god of the tree"]
    assert ecritures(KRATOS) == [KRATOS.lower()]


class Statistiques:
    """Une session dont les statistiques ne connaissent que ces commandants."""

    def __init__(self, *noms):
        self.noms = noms

    def execute(self, _sql, valeurs):
        return [SimpleNamespace(commander=nom) for nom in self.noms
                if nom.lower() in valeurs["noms"]]


def test_un_commandant_prend_le_nom_que_lui_donnent_les_statistiques():
    session = Statistiques("Esika, God of the Tree", KRATOS)
    assert commandants_connus(session, [ESIKA, KRATOS.upper(), "Ezuri", ""]) == {
        ESIKA: "Esika, God of the Tree", KRATOS.upper(): KRATOS}


def test_une_paire_que_personne_ne_joue_ne_prend_pas_les_taux_d_une_moitie():
    session = Statistiques("Atreus, Impulsive Son", "Kratos, Stoic Father")
    assert commandants_connus(session, [KRATOS]) == {}


# ── La liste de la page des achats et de l'accueil ───────────────────────────

EZURI = {"deck_id": "e", "name": "Elfes", "commander": "Ezuri, Renegade Leader"}
TALRAND = {"deck_id": "t", "name": "Drakes", "commander": "Talrand, Sky Summoner"}
RECENTES = {compacte(nom): (nom, {"W"}) for nom in (
    "Bilbo, Luckwearer // Burglar's Plot", "Seluma", "Talrand, Sky Summoner")}


def test_une_nouveaute_a_une_ligne_par_deck_qui_la_joue():
    lignes = nouveautes_des_decks([EZURI, TALRAND], {}, {
        EZURI["commander"]: [("Bilbo, Luckwearer", 12.34)],
        TALRAND["commander"]: [("Bilbo, Luckwearer", 40.0), ("Sol Ring", 95.0)]}, RECENTES, 7.0)
    # Chacune à son taux, sous le nom du catalogue ; Sol Ring n'est pas récente.
    assert [(r["card_name"], r["deck_name"], r["inclusion_rate"]) for r in lignes] == [
        ("Bilbo, Luckwearer // Burglar's Plot", "Drakes", 40.0),
        ("Bilbo, Luckwearer // Burglar's Plot", "Elfes", 12.3)]


def test_une_nouveaute_deja_dans_le_deck_ou_a_sa_tete_ne_se_propose_pas():
    taux = {TALRAND["commander"]: [("Talrand, Sky Summoner", 100.0), ("Seluma", 63.0)]}
    assert nouveautes_des_decks([TALRAND], {"t": {compacte("Seluma")}}, taux, RECENTES, 7.0) == []


def test_une_nouveaute_citee_sous_deux_ecritures_n_a_qu_une_ligne():
    taux = {TALRAND["commander"]: [("Bilbo, Luckwearer", 30.0),
                                   ("Bilbo,Luckwearer // Burglar's Plot", 12.0)]}
    lignes = nouveautes_des_decks([TALRAND], {}, taux, RECENTES, 7.0)
    # La mieux placée des deux, celle qui réunit le plus de decks.
    assert [r["inclusion_rate"] for r in lignes] == [30.0]


def test_le_seuil_des_nouveautes_est_inclus():
    taux = {TALRAND["commander"]: [("Seluma", 7.0), ("Bilbo, Luckwearer", 6.99)]}
    assert [r["card_name"] for r in nouveautes_des_decks([TALRAND], {}, taux, RECENTES, 7.0)] == [
        "Seluma"]


# ── La donnée du jour ────────────────────────────────────────────────────────

@pytest.fixture
def cache(monkeypatch):
    """Un cache vide, et des fils qui attendent qu'on les lance."""
    lances = []

    class Fil:
        def __init__(self, target, args, daemon):
            self.lancer = lambda: target(*args)

        def start(self):
            lances.append(self)

    monkeypatch.setattr(nouveautes, "_cache", {})
    monkeypatch.setattr(nouveautes, "_en_cours", set())
    monkeypatch.setattr(nouveautes, "SessionLocal", lambda: nullcontext("autre session"))
    monkeypatch.setattr(nouveautes.threading, "Thread", Fil)
    return lances


def test_la_donnee_du_jour_ne_se_calcule_qu_une_fois(cache):
    appels = []
    for _ in range(3):
        valeur = nouveautes._du_jour("session", "x", lambda s: appels.append(s) or "valeur")
        assert valeur == "valeur"
    assert appels == ["session"] and not cache


def test_la_donnee_de_la_veille_sert_pendant_qu_on_la_renouvelle(cache):
    hier = date.today() - timedelta(days=1)
    nouveautes._cache["x"] = (hier, "ancienne")
    # Deux visiteurs avant la fin du calcul : aucun n'attend, un seul calcul part.
    assert nouveautes._du_jour("session", "x", lambda s: "nouvelle") == "ancienne"
    assert nouveautes._du_jour("session", "x", lambda s: "nouvelle") == "ancienne"
    assert len(cache) == 1
    cache[0].lancer()
    assert nouveautes._du_jour("session", "x", lambda s: "jamais") == "nouvelle"


def test_un_renouvellement_rate_laisse_la_veille_et_recommence(cache):
    def panne(_session):
        raise RuntimeError("base injoignable")

    nouveautes._cache["x"] = (date.today() - timedelta(days=1), "ancienne")
    nouveautes._du_jour("session", "x", panne)
    cache[0].lancer()
    assert nouveautes._du_jour("session", "x", lambda s: "nouvelle") == "ancienne"
    cache[1].lancer()
    assert nouveautes._cache["x"] == (date.today(), "nouvelle")
