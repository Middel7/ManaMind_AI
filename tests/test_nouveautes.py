"""Nouvelles cartes d'un commandant : mise en forme et écart à la moyenne."""
from __future__ import annotations

from types import SimpleNamespace as Row

from manamind.nouveautes import lift, mettre_en_forme


def _row(name, decks, rate, glob):
    return Row(card_name=name, decks_with_card=decks, total_decks=1154,
               inclusion_rate=rate, global_frequency=glob)


def test_le_lift_rapporte_l_inclusion_a_la_moyenne():
    assert lift(2.2, 0.45) == 4.89
    assert lift(2.2, None) is None
    assert lift(0, 1.0) is None


def test_commandant_et_terrains_de_base_ecartes_tri_par_inclusion():
    rows = [
        _row("Federation Outpost", 14, 1.03, 0.3),
        _row("Giada, Font of Hope", 40, 3.0, 0.1),
        _row("Plains", 900, 80.0, 30.0),
        _row("Seluma, Light of Aysen", 25, 1.93, 0.42),
    ]
    out = mettre_en_forme("Giada, Font of Hope", rows)
    assert [e["card_name"] for e in out] == ["Seluma, Light of Aysen", "Federation Outpost"]
    assert out[0] == {"card_name": "Seluma, Light of Aysen", "decks": 25,
                      "total_decks": 1154, "inclusion_rate": 1.93, "lift": 4.6}
