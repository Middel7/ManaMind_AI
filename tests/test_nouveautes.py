"""Nouvelles cartes d'un commandant : decks potentiels et lift."""
from __future__ import annotations

from manamind.nouveautes import decks_potentiels, lift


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
