"""Ce qu'un deck joue, et ce à quoi il se compare : jamais plus que ce que l'on sait.

Tout se calcule sans base. Les decks d'ici sont inventés : `_sorts(4, "pioche")`
fait quatre cartes de pioche, `_ailleurs(64, pioche=10)` des decks de 64 cartes
qui en jouent dix.
"""
from __future__ import annotations

import pytest

from manamind.diagnostic_deck import (
    ABSENTES_MAX,
    Fiche,
    Role,
    comparer_roles,
    couleurs,
    cout_moyen,
    diagnostiquer,
    echelle,
    environ,
    pluriel,
    repere_terrains,
)
from manamind.roles_deck import ROLES, TOUTES, Carte, is_basic_land


def _carte(*roles, type_line="Sorcery", cout=3.0, symboles="", sources=()):
    return Carte(nom="Carte", type_line=type_line, cout=cout, roles=frozenset(roles),
                 symboles=symboles, sources=frozenset(sources))


def _sorts(nombre, *roles, taux=None, **carte):
    """`nombre` cartes différentes qui tiennent ces rôles."""
    return [Fiche(f"{' et '.join(roles) or 'Sort'} {i}", _carte(*roles, **carte), 1, taux)
            for i in range(nombre)]


def _forets(nombre, sources="G"):
    return [Fiche("Forest", _carte(type_line="Basic Land — Forest", cout=0, sources=sources),
                  nombre)]


def _ailleurs(total, **nombres):
    """Des decks tous pareils : `total` cartes, dont tant par rôle."""
    cartes = [_carte(role) for role, nombre in nombres.items() for _ in range(nombre)]
    return [(carte, 1.0) for carte in cartes + [_carte()] * (total - len(cartes))]


def _diagnostic(deck, ailleurs=(), *, absentes=(), identite="G", **reste):
    choisies = [fiche for fiche in deck if not is_basic_land(fiche.nom)]
    # Le commandant compte dans la taille du deck.
    cartes = 1 + sum(fiche.quantite for fiche in deck)
    return diagnostiquer(
        deck, comparer_roles(choisies, ailleurs, cartes), cartes=cartes, identite=identite,
        absentes=list(absentes) if ailleurs else None, **reste)


# ── Comparer les rôles ───────────────────────────────────────────────────────

def test_la_moyenne_est_celle_d_un_deck_de_cent_cartes():
    # Les listes comparées jouent 80 sorts, dont dix de pioche : elles dépassent les
    # cent cartes. Un deck de cent en joue 64, quel que soit le compte du vôtre.
    ailleurs = _ailleurs(80, pioche=10) + [(_carte(type_line="Land"), 1.0)] * 20
    for sorts in (50, 64, 70):
        role = comparer_roles(_sorts(4, "pioche") + _sorts(sorts - 4), ailleurs)["pioche"]
        assert (role.deck, role.reference, role.a_proportion) == (4, 8.0, False)


@pytest.mark.parametrize("cartes, sorts, moyenne", [(41, 40, 5.0), (94, 64, 8.0), (130, 88, 11.0)])
def test_une_liste_courte_ou_longue_se_compare_a_proportion(cartes, sorts, moyenne):
    # Ailleurs, dix cartes de pioche pour quatre-vingts sorts.
    deck = _sorts(4, "pioche") + _sorts(sorts - 4) + _sorts(5, type_line="Land")
    role = comparer_roles(deck, _ailleurs(80, pioche=10), cartes)["pioche"]
    assert (role.reference, role.a_proportion) == (moyenne, True)


def test_l_echelle_ramene_une_moyenne_a_la_taille_du_deck():
    # Ailleurs, quatre-vingts sorts et vingt terrains, que l'échelle ne compte pas.
    ailleurs = _ailleurs(80) + [(_carte(type_line="Land"), 1.0)] * 20
    assert echelle(_sorts(70), ailleurs) == 64 / 80
    # Un commandant de terrains n'en joue que cinquante : sa moyenne n'est pas agrandie.
    assert echelle(_sorts(70), _ailleurs(50)) == 1
    assert echelle(_sorts(40) + _sorts(5, type_line="Land"), ailleurs, 50) == 40 / 80
    assert echelle(_sorts(64), []) is None and echelle([], ailleurs) is None


def test_un_ecart_se_signale_s_il_compte_et_sort_de_l_ordinaire():
    assert Role(4, 10.4, variance=4).manque
    # Moins de deux cartes d'écart ne disent rien, si net que soit l'écart.
    assert not Role(0, 1.9, variance=0).notable
    # Quatre de moins, là où les decks varient d'autant.
    assert not Role(4, 8, variance=16).notable
    assert Role(20, 9.9, variance=4).surplus


def test_une_carte_inconnue_du_catalogue_ne_tient_aucun_role():
    comptes = comparer_roles([Fiche("Carte mal écrite")], [(None, 1.0), (_carte("pioche"), 1.0)],
                             cartes=2)
    assert comptes["pioche"].deck == 0
    # Elle compte dans la taille des autres decks, sans rôle connu.
    assert comptes["pioche"].reference == 0.5


# ── Une ligne du tableau des rôles ───────────────────────────────────────────

def test_les_cartes_d_un_role():
    deck = [Fiche("Rare", _carte("pioche"), 3, 2.0), Fiche("Courante", _carte("pioche"), 1, 60.0),
            Fiche("Autre", _carte(), 1, 50.0)]
    absentes = [Fiche(f"Absente {i:02}", _carte("pioche"), taux=float(i)) for i in range(40)]
    ligne = _diagnostic(deck, _ailleurs(64, pioche=10), absentes=absentes)["roles"][0]
    # Les exemplaires, comme les catégories du même tableau.
    assert (ligne["key"], ligne["label"], ligne["deck"]) == ("pioche", "Pioche", 4)
    assert ligne["cards"] == [{"card_name": "Rare", "rate": 2.0},
                              {"card_name": "Courante", "rate": 60.0}]
    assert len(ligne["missing"]) == ABSENTES_MAX
    assert ligne["missing"][0] == {"card_name": "Absente 39", "rate": 39.0}


def test_sans_comparaison_on_ignore_ce_qui_manque():
    diagnostic = _diagnostic(_sorts(4, "pioche") + _sorts(60) + _forets(35))
    assert [role["key"] for role in diagnostic["roles"]] == list(ROLES)
    # Une liste vide dirait « il ne vous manque rien ».
    assert {(role["reference"], role["missing"]) for role in diagnostic["roles"]} == {(None, None)}


# ── Coût moyen, terrains et couleurs ─────────────────────────────────────────

def test_cout_moyen_des_sorts():
    deck = [Fiche("À deux", _carte(cout=2), 1), Fiche("Trois fois à quatre", _carte(cout=4), 3),
            Fiche("Forest", _carte(type_line="Basic Land — Forest", cout=0), 20),
            Fiche("Verso terrain", _carte(type_line="Sorcery // Land", cout=7), 1),
            Fiche("Inconnue")]
    assert cout_moyen(deck) == 3.5
    assert cout_moyen(_forets(10)) is None


def test_les_terrains_se_situent_a_cout_moyen_egal():
    assert repere_terrains(3.39, 100) == (32, 38)
    assert repere_terrains(1.9, 100) == (25, 35)
    # Un deck en chantier, ou sans sort, ne se situe pas.
    assert repere_terrains(3.39, 80) is None
    assert repere_terrains(None, 100) is None


def test_les_terrains_d_un_deck():
    # Le repère ne dépend pas du nombre qu'en joue le deck.
    for terrains in (30, 41):
        deck = _sorts(99 - terrains, cout=3.2) + _forets(terrains)
        assert _diagnostic(deck, _ailleurs(64))["lands"] == {"low": 32, "high": 38}
    # Un nombre de terrains se juge sur un deck d'une centaine de cartes.
    assert _diagnostic(_sorts(30) + _forets(10), _ailleurs(64))["lands"] is None


def _deux_couleurs(blanches, vertes):
    """Un deck aux deux tiers blanc, un tiers vert, et tant de sources de chaque."""
    return (_sorts(40, symboles="W") + _sorts(20, symboles="G")
            + [Fiche(f"Blanche {i}", _carte(type_line="Land", cout=0, sources="W"), 1)
               for i in range(blanches)]
            + [Fiche(f"Verte {i}", _carte(type_line="Land", cout=0, sources="G"), 1)
               for i in range(vertes)])


def test_une_couleur_a_court_de_sources_se_signale():
    blanc, vert = _diagnostic(_deux_couleurs(17, 22), _ailleurs(99), identite="GW")["colors"]
    assert blanc == {"color": "W", "sources": 17, "low": 23, "typical": 28, "notable": True}
    assert (vert["color"], vert["notable"]) == ("G", False)


def test_une_source_polyvalente_vaut_pour_chaque_couleur():
    deck = [Fiche("Tour", _carte(type_line="Land", cout=0, sources=TOUTES), 1),
            Fiche("Plaine", _carte(type_line="Land", cout=0, sources="W"), 1),
            Fiche("Sort", _carte(symboles="WU"), 1)]
    assert [(ligne["color"], ligne["sources"]) for ligne in couleurs(deck, "WU", True)] == [
        ("W", 2), ("U", 1)]
    # Sans commandant, les couleurs sont celles que le deck demande.
    assert [ligne["color"] for ligne in couleurs(deck, "", True)] == ["W", "U"]


def test_un_deck_d_une_seule_couleur_n_a_pas_de_repere():
    ligne, = _diagnostic(_sorts(64, symboles="G") + _forets(35), _ailleurs(64))["colors"]
    assert (ligne["sources"], ligne["low"], ligne["notable"]) == (35, None, False)


# ── Taille et notes ──────────────────────────────────────────────────────────

def test_taille_d_un_deck():
    complet = _diagnostic(_sorts(64) + _forets(35), _ailleurs(64))["size"]
    assert complet == {"cards": 100, "spells": 64, "text": None}
    court = _diagnostic(_sorts(63) + _forets(35), _ailleurs(64))["size"]
    assert court["text"] == ("Commandant compris, ce deck compte 99 cartes : il en manque 1 pour "
                             "atteindre les 100 du format.")
    long = _diagnostic(_sorts(80) + _forets(39), _ailleurs(64))["size"]
    assert long["text"] == ("Commandant compris, ce deck compte 120 cartes, soit 20 de plus que "
                            "les 100 du format.")
    sans = _diagnostic(_sorts(80) + _forets(39), sans_commandant=True)["size"]
    assert sans["text"] == "Ce deck compte 120 cartes, soit 20 de plus que les 100 du format."
    # Rien que des terrains, ou rien du tout : pas de sort, donc rien à analyser.
    for deck in ([], _forets(30) + _sorts(1, type_line="Land")):
        assert _diagnostic(deck, _ailleurs(64))["size"]["spells"] == 0


def test_les_moyennes_a_l_echelle_du_deck_le_disent():
    ailleurs = _ailleurs(64, pioche=10)
    assert not _diagnostic(_sorts(64) + _forets(35), ailleurs)["scaled"]
    assert _diagnostic(_sorts(30) + _forets(5), ailleurs)["scaled"]
    assert _diagnostic(_sorts(80) + _forets(39), ailleurs)["scaled"]
    # Sans decks à comparer, il n'y a pas de moyenne à ramener.
    assert not _diagnostic(_sorts(30) + _forets(5))["scaled"]


def test_un_deck_a_part_le_dit():
    entier, chantier = _sorts(64) + _forets(35), _sorts(30)
    assert _diagnostic(entier, _ailleurs(64))["note"] is None
    assert _diagnostic(entier, _ailleurs(64), designation="ces commandants",
                       atypique=True)["note"] == (
        "La plupart de vos cartes sont rares dans les autres decks de ces commandants : ce deck "
        "suit sa propre voie, et la moyenne le situe mal.")
    # Trente cartes rares ne font pas encore une voie.
    assert _diagnostic(chantier, _ailleurs(64), atypique=True)["note"] is None


def test_un_deck_vide():
    diagnostic = _diagnostic([], _ailleurs(64, pioche=10), absentes=[
        Fiche("Absente", _carte("pioche"), taux=80.0)])
    assert (diagnostic["note"], diagnostic["size"]["text"]) == (None, (
        "Commandant compris, ce deck compte 1 carte : il en manque 99 pour atteindre les 100 du "
        "format."))
    # Ce que jouent les autres se propose déjà.
    assert diagnostic["roles"][0]["missing"] == [{"card_name": "Absente", "rate": 80.0}]


def test_nombres_en_toutes_lettres():
    assert [environ(nombre) for nombre in (10.4, 14.6, 4.4)] == [
        "une dizaine", "une quinzaine", "4 environ"]
    assert (pluriel(1, "terrain"), pluriel(2, "terrain")) == ("1 terrain", "2 terrains")
    assert pluriel(3, "deck public", "decks publics") == "3 decks publics"
