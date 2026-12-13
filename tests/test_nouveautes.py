"""Nouvelles cartes d'un commandant : decks récents, decks potentiels, lift."""
from __future__ import annotations

from datetime import date

from manamind.nouveautes import Jours, debut_potentiel, decks_potentiels, mesurer


def test_les_decks_se_comptent_depuis_une_date():
    jours = Jours({date(2026, 10, 1): 5, date(2026, 11, 1): 7, date(2026, 12, 1): 11})
    assert jours.depuis(date(2026, 9, 1)) == 23
    assert jours.depuis(date(2026, 11, 1)) == 18
    assert jours.depuis(date(2026, 11, 2)) == 11
    assert jours.depuis(date(2027, 1, 1)) == 0
    assert Jours().depuis(date(2026, 1, 1)) == 0


def test_les_decks_potentiels_sont_ceux_dont_l_identite_admet_la_carte():
    debut = date(2026, 10, 1)
    par_identite = {
        frozenset("W"): Jours({date(2026, 11, 1): 100}),
        frozenset("WU"): Jours({date(2026, 11, 1): 50, date(2026, 9, 1): 999}),
        frozenset("U"): Jours({date(2026, 11, 1): 70}),
    }
    # Une carte blanche : les decks blancs et bleu-blanc modifiés depuis.
    assert decks_potentiels(par_identite, {"W"}, debut) == 150
    # Une carte incolore se joue partout.
    assert decks_potentiels(par_identite, set(), debut) == 220


def test_l_annonce_precede_la_sortie():
    assert debut_potentiel(date(2026, 10, 29)) == date(2026, 10, 1)


def test_inclusion_et_lift_sur_les_decks_recents():
    # 25 des 300 decks récents du commandant ; 61 des 15 000 decks potentiels.
    inclusion, lift = mesurer(25, 300, 61, 15000)
    assert round(inclusion, 2) == 8.33
    assert lift == 20.49


def test_les_planchers_gardent_les_taux_sous_100():
    inclusion, lift = mesurer(30, 10, 40, 20)
    assert inclusion == 100.0
    assert lift == 1.0
    assert mesurer(0, 0, 0, 0) == (0.0, None)


def test_la_decote_des_precons_se_reporte():
    inclusion, lift = mesurer(25, 300, 61, 15000, ponderation=0.5)
    assert round(inclusion, 2) == 4.17
    assert lift == 10.25
