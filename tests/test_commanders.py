"""Tests du format canonique des commandants.

Ce format n'est pas cosmetique : les statistiques d'inclusion sont indexees
par la chaine « A & B » triee. Une paire ecrite autrement, ou amputee de l'un
de ses deux noms, ne trouve aucune statistique et laisse l'analyse muette.
"""
from __future__ import annotations

import pytest

from manamind.commanders import (
    can_lead,
    commander_names,
    commander_spellings,
    is_commander,
    join_commanders,
    split_commanders,
)

KRARK = "Krark, the Thumbless"
SAKASHIMA = "Sakashima of a Thousand Faces"
PAIR = f"{KRARK} & {SAKASHIMA}"
# Une seule carte, que les statistiques prennent pour une paire.
DUO = "Minsc & Boo, Timeless Heroes"
# Une carte au nom composé elle aussi, mais qui a une partenaire.
BEBOP, ROCKSTEADY = "Bebop, Skull & Crossbones", "Rocksteady, Mutant Marauder"


class TestSplit:
    def test_un_seul_commandant(self):
        assert split_commanders(SAKASHIMA) == [SAKASHIMA]

    def test_paire(self):
        assert split_commanders(PAIR) == [KRARK, SAKASHIMA]

    def test_vide(self):
        assert split_commanders(None) == []
        assert split_commanders("") == []
        assert split_commanders("   ") == []

    def test_espaces_autour_du_separateur(self):
        assert split_commanders(f"{KRARK}&{SAKASHIMA}") == [KRARK, SAKASHIMA]

    def test_une_carte_recto_verso_reste_un_commandant(self):
        dfc = "Cosima, God of the Voyage // The Omenkeel"
        assert split_commanders(dfc) == [dfc]


class TestNames:
    @pytest.mark.parametrize("cartes", [
        [KRARK], [KRARK, SAKASHIMA], [DUO], [BEBOP], [BEBOP, ROCKSTEADY], [ROCKSTEADY, BEBOP],
    ])
    def test_des_cartes_et_non_des_morceaux_de_nom(self, cartes):
        """« Bebop, Skull » passait pour un commandant absent de sa propre liste."""
        assert commander_names(" & ".join(cartes), set(cartes)) == cartes

    def test_un_nom_inconnu_du_catalogue_se_coupe_a_chaque_esperluette(self):
        assert commander_names(PAIR, ()) == [KRARK, SAKASHIMA]
        assert commander_names(None, ()) == []


class TestJoin:
    def test_ordre_alphabetique_quel_que_soit_l_ordre_donne(self):
        assert join_commanders([SAKASHIMA, KRARK]) == PAIR
        assert join_commanders([KRARK, SAKASHIMA]) == PAIR

    def test_doublon_ecarte(self):
        assert join_commanders([KRARK, KRARK]) == KRARK
        assert join_commanders([KRARK, KRARK.lower()]) == KRARK

    def test_nom_vide_ignore(self):
        assert join_commanders([KRARK, "", None]) == KRARK

    def test_nom_portant_un_esperluette_garde_l_ordre_donne(self):
        # « Leo, Chaos & Order » rendrait le redecoupage ambigu : on ne trie
        # pas, mais on ne perd aucun des deux noms.
        leo = "Leo, Chaos & Order"
        assert join_commanders([leo, KRARK]) == f"{leo} & {KRARK}"

    def test_aller_retour(self):
        assert split_commanders(join_commanders([SAKASHIMA, KRARK])) == [KRARK, SAKASHIMA]


class TestSpellings:
    def test_un_nom_seul(self):
        assert commander_spellings(KRARK) == [KRARK]
        assert commander_spellings(None) == commander_spellings("") == []

    def test_une_paire_puis_chacun_des_deux(self):
        assert commander_spellings(PAIR) == [PAIR, KRARK, SAKASHIMA]
        assert commander_spellings(f"{SAKASHIMA} & {KRARK}")[:2] == [f"{SAKASHIMA} & {KRARK}", PAIR]

    def test_un_nom_qui_porte_une_esperluette(self):
        assert commander_spellings(DUO)[:2] == [DUO, "Boo, Timeless Heroes & Minsc"]


class TestIsCommander:
    def test_chaque_nom_de_la_paire(self):
        assert is_commander(PAIR, KRARK)
        assert is_commander(PAIR, SAKASHIMA)

    def test_casse_ignoree(self):
        assert is_commander(PAIR, KRARK.upper())

    def test_carte_ordinaire(self):
        assert not is_commander(PAIR, "Lightning Bolt")
        # Une carte dont le nom ressemble a celui du commandant sans l'etre.
        assert not is_commander(PAIR, "Krark's Thumb")

    def test_nom_qui_porte_une_esperluette(self):
        assert is_commander(DUO, DUO)
        assert is_commander("Boo, Timeless Heroes & Minsc", DUO)
        assert not is_commander(DUO, "Minsc & Krark")
        assert not is_commander(PAIR, DUO)

    def test_deck_sans_commandant(self):
        assert not is_commander(None, KRARK)
        assert not is_commander(PAIR, "") and not is_commander(PAIR, " & ")
        assert not is_commander("", KRARK)

    def test_carte_recto_verso_sous_l_une_ou_l_autre_ecriture(self):
        """Les deux faces ou la seule face avant designent la meme carte.

        Selon le deckbuilder d'origine, un commandant recto-verso est ecrit
        « A // B » ou « A » : ne reconnaitre que l'une des deux ecritures le
        laissait passer pour une carte ordinaire du deck, donc proposable au
        retrait.
        """
        dfc = "Cosima, God of the Voyage // The Omenkeel"
        front = "Cosima, God of the Voyage"
        assert is_commander(dfc, front)
        assert is_commander(dfc, dfc)
        assert is_commander(front, dfc)
        assert not is_commander(dfc, "The Omenkeel")


@pytest.mark.parametrize(("type_line", "texte", "attendu"), [
    ("Legendary Creature — Elf Druid", "", True),
    ("Legendary Artifact — Vehicle", "", True),
    ("Legendary Enchantment — Background", "", True),
    ("Legendary Planeswalker — Teferi", "Teferi can be your commander.", True),
    ("Legendary Planeswalker — Jace", "", False),
    ("Artifact", "", False),
    ("Creature — Human // Legendary Creature — Angel", "", False),
    (None, None, False),
])
def test_qui_peut_mener_un_deck(type_line, texte, attendu):
    assert can_lead(type_line, texte) is attendu
