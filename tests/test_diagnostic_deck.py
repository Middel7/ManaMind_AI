"""Diagnostic : un constat se prouve, se nuance, et se tait quand il n'y a rien à dire.

Tout se calcule sans base. Les decks d'ici sont inventés : `_sorts(4, "pioche")`
fait quatre cartes de pioche, `_ailleurs(64, pioche=10)` des decks de 64 cartes
qui en jouent dix.
"""
from __future__ import annotations

import re

import pytest

from manamind.diagnostic_deck import (
    ABSENTES_MAX,
    APPUIS_MAX,
    CONSTATS_MAX,
    Fiche,
    Role,
    comparer_roles,
    couleurs,
    cout_moyen,
    decimal,
    diagnostiquer,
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


def _diagnostic(deck, ailleurs=(), *, absentes=(), identite="G", decks=200, cout_reference=None,
                **reste):
    choisies = [fiche for fiche in deck if not is_basic_land(fiche.nom)]
    # Le commandant compte dans la taille du deck.
    cartes = 1 + sum(fiche.quantite for fiche in deck)
    return diagnostiquer(
        deck, comparer_roles(choisies, ailleurs, cartes), cartes=cartes, identite=identite,
        absentes=list(absentes) if ailleurs else None, decks=decks, cout_reference=cout_reference,
        **reste)


def _par_cle(constats):
    return {constat["key"]: constat for constat in constats}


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


# ── Les constats de rôle ─────────────────────────────────────────────────────

def test_un_manque_se_dit_avec_ses_chiffres():
    diagnostic = _diagnostic(_sorts(4, "pioche") + _sorts(60) + _forets(35),
                             _ailleurs(64, pioche=10))
    constat = _par_cle(diagnostic["findings"])["pioche"]
    assert constat == {
        "key": "pioche", "kind": "role", "role": "pioche", "title": "Pioche",
        "direction": "low", "marked": True,
        "value": "4 cartes", "reference": "une dizaine", "gap": "6 de moins",
        "text": "Cela peut être voulu ; si le deck s’essouffle en cours de partie, c’est la "
                "première piste."}
    assert diagnostic["note"] is None


def test_l_interaction_ne_se_signale_qu_une_fois():
    diagnostic = _diagnostic(
        _sorts(20, "cible", "interaction") + _sorts(44) + _forets(35),
        [(_carte("cible", "interaction"), 1.0)] * 8 + _ailleurs(56))
    constats = _par_cle(diagnostic["findings"])
    assert "cible" not in constats
    assert constats["interaction"]["direction"] == "high"
    assert constats["interaction"]["text"].startswith(
        "L’écart tient surtout aux destructions ciblées : 20, contre 8 environ. ")


def test_les_ecarts_les_plus_nets_d_abord_et_cinq_au_plus():
    deck = _sorts(64) + _forets(35)
    diagnostic = _diagnostic(deck, _ailleurs(64, pioche=12, acceleration=10, protection=8, tuteur=6,
                                             recursion=5, contresort=4, masse=3))
    assert [c["key"] for c in diagnostic["findings"]] == [
        "pioche", "acceleration", "protection", "tuteur", "recursion"]
    assert len(diagnostic["findings"]) == CONSTATS_MAX


def test_un_point_d_appui_se_prouve_comme_un_constat():
    deck = _sorts(10, "pioche") + _sorts(54) + _forets(35)
    diagnostic = _diagnostic(deck, _ailleurs(64, pioche=10), cout_reference=3.1)
    appuis = _par_cle(diagnostic["strengths"])
    assert appuis["pioche"]["direction"] == "ok" and not appuis["pioche"]["marked"]
    assert appuis["pioche"]["value"] == "10 cartes"
    assert appuis["pioche"]["reference"] == "une dizaine"
    assert appuis["pioche"]["text"] == (
        "De quoi renouveler votre main, au moins autant que les autres decks de ce commandant.")
    assert not diagnostic["scaled"]
    # Dix pour 10,3 ailleurs : « au moins autant » serait faux.
    presque = _par_cle(_diagnostic(deck, _ailleurs(62, pioche=10))["strengths"])["pioche"]
    assert "à peu près autant que les autres" in presque["text"]
    # Cent vingt cartes : la moyenne est à leur mesure, et la phrase le dit.
    long = _diagnostic(_sorts(12, "pioche") + _sorts(68) + _forets(39), _ailleurs(60, pioche=9))
    assert long["scaled"]
    assert _par_cle(long["strengths"])["pioche"]["text"].endswith(
        "que les autres decks de ce commandant à taille égale.")
    assert "terrains" in appuis and len(diagnostic["strengths"]) <= APPUIS_MAX
    # Vingt decks au moins pour affirmer que tout va bien.
    peu = _diagnostic(deck, _ailleurs(64, pioche=10), cout_reference=3.1, decks=12)
    assert [appui["kind"] for appui in peu["strengths"]] == ["lands"]


# ── Une ligne du tableau des rôles ───────────────────────────────────────────

def test_les_cartes_d_un_role():
    deck = [Fiche("Rare", _carte("pioche"), 1, 2.0), Fiche("Courante", _carte("pioche"), 1, 60.0),
            Fiche("Autre", _carte(), 1, 50.0)]
    absentes = [Fiche(f"Absente {i:02}", _carte("pioche"), taux=float(i)) for i in range(40)]
    ligne = _diagnostic(deck, _ailleurs(64, pioche=10), absentes=absentes)["roles"][0]
    assert (ligne["key"], ligne["label"]) == ("pioche", "Pioche")
    assert ligne["cards"] == [{"card_name": "Rare", "rate": 2.0},
                              {"card_name": "Courante", "rate": 60.0}]
    assert len(ligne["missing"]) == ABSENTES_MAX
    assert ligne["missing"][0] == {"card_name": "Absente 39", "rate": 39.0}


def test_sans_comparaison_on_ignore_ce_qui_manque():
    diagnostic = _diagnostic(_sorts(4, "pioche") + _sorts(60) + _forets(35), decks=0)
    assert [role["key"] for role in diagnostic["roles"]] == list(ROLES)
    # Une liste vide dirait « il ne vous manque rien ».
    assert {(role["reference"], role["missing"]) for role in diagnostic["roles"]} == {(None, None)}
    assert not any(c["kind"] in ("role", "average_cost")
                   for c in diagnostic["findings"] + diagnostic["strengths"])


# ── Coût moyen, terrains et couleurs ─────────────────────────────────────────

def test_cout_moyen_des_sorts():
    deck = [Fiche("À deux", _carte(cout=2), 1), Fiche("Trois fois à quatre", _carte(cout=4), 3),
            Fiche("Forest", _carte(type_line="Basic Land — Forest", cout=0), 20),
            Fiche("Verso terrain", _carte(type_line="Sorcery // Land", cout=7), 1),
            Fiche("Inconnue")]
    assert cout_moyen(deck) == 3.5
    assert cout_moyen(_forets(10)) is None


def test_un_cout_moyen_se_signale_a_partir_de_quatre_dixiemes():
    deck = _sorts(64, cout=3.4) + _forets(35)
    constat = _par_cle(_diagnostic(deck, _ailleurs(64), cout_reference=2.98)["findings"])["cout"]
    assert (constat["value"], constat["reference"]) == ("3,40", "2,98")
    assert constat["gap"] == "0,42 de plus"
    assert constat["text"].startswith("Vos sorts coûtent plus cher en moyenne. Cela peut être")
    assert _diagnostic(deck, _ailleurs(64), cout_reference=3.1)["findings"] == []


def test_les_terrains_se_situent_a_cout_moyen_egal():
    assert repere_terrains(3.39, 100) == (32, 38)
    assert repere_terrains(1.9, 100) == (25, 35)
    # Un deck en chantier, ou sans sort, ne se situe pas.
    assert repere_terrains(3.39, 80) is None
    assert repere_terrains(None, 100) is None


@pytest.mark.parametrize("terrains, sens, ecart", [
    (30, "low", "2 de moins"), (32, None, None), (38, None, None), (41, "high", "3 de plus")])
def test_trop_ou_trop_peu_de_terrains(terrains, sens, ecart):
    diagnostic = _diagnostic(_sorts(99 - terrains, cout=3.2) + _forets(terrains), _ailleurs(64))
    constat = _par_cle(diagnostic["findings"]).get("terrains")
    assert (constat and constat["direction"], constat and constat["gap"]) == (sens, ecart)
    assert diagnostic["lands"] == {
        "deck": terrains, "low": 32, "high": 38,
        "text": f"{terrains} terrains, pour un coût moyen de 3,20. À ce coût, la plupart des decks "
                "Commander en jouent de 32 à 38."}


def _deux_couleurs(blanches, vertes):
    """Un deck aux deux tiers blanc, un tiers vert, et tant de sources de chaque."""
    return (_sorts(40, symboles="W") + _sorts(20, symboles="G")
            + [Fiche(f"Blanche {i}", _carte(type_line="Land", cout=0, sources="W"), 1)
               for i in range(blanches)]
            + [Fiche(f"Verte {i}", _carte(type_line="Land", cout=0, sources="G"), 1)
               for i in range(vertes)])


def test_une_couleur_a_court_de_sources_se_signale():
    diagnostic = _diagnostic(_deux_couleurs(17, 22), _ailleurs(99), identite="GW")
    constat = _par_cle(diagnostic["findings"])["couleurs"]
    assert (constat["kind"], constat["title"]) == ("colors", "Sources de mana blanc")
    assert (constat["value"], constat["reference"], constat["gap"]) == (
        "17 sources", "23 ou plus", "6 de moins")
    assert constat["text"] == (
        "67 % des symboles de vos coûts demandent du blanc. Parmi les decks multicolores qui en "
        "demandent autant, neuf sur dix ont au moins 23 sources.")
    blanc, vert = diagnostic["colors"]
    assert blanc == {"color": "W", "symbols": 40, "share": 67, "sources": 17, "low": 23,
                     "typical": 28, "notable": True}
    assert (vert["color"], vert["notable"]) == ("G", False)


def test_deux_couleurs_a_court_ne_font_qu_un_constat():
    diagnostic = _diagnostic(_deux_couleurs(19, 17), _ailleurs(96), identite="GW")
    constats = [c for c in diagnostic["findings"] if c["kind"] == "colors"]
    assert [c["title"] for c in constats] == ["Sources de mana blanc"]
    assert constats[0]["text"].endswith(" Le vert (17 pour au moins 20) est dans le même cas.")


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
    assert complet == {"cards": 100, "spells": 65, "lands": 35, "complete": True, "text": None}
    court = _diagnostic(_sorts(63) + _forets(35), _ailleurs(64))["size"]
    assert court["text"] == ("Commandant compris, ce deck compte 99 cartes : il en manque 1 pour "
                             "atteindre les 100 du format.")
    long = _diagnostic(_sorts(80) + _forets(39), _ailleurs(64))["size"]
    assert long["text"] == ("Commandant compris, ce deck compte 120 cartes, soit 20 de plus que "
                            "les 100 du format.")
    sans = _diagnostic(_sorts(80) + _forets(39), decks=0, sans_commandant=True)["size"]
    assert sans["text"] == "Ce deck compte 120 cartes, soit 20 de plus que les 100 du format."


def test_une_liste_en_chantier_ne_signale_que_ses_manques():
    deck = _sorts(12, "acceleration") + _sorts(18) + _forets(5)
    diagnostic = _diagnostic(deck, _ailleurs(60, pioche=10, acceleration=8), cout_reference=1.0)
    assert not diagnostic["size"]["complete"]
    assert [c["key"] for c in diagnostic["findings"]] == ["pioche"]
    assert diagnostic["strengths"] == []
    assert diagnostic["note"] == (
        "Liste en cours : seuls les manques sont signalés, à proportion de sa taille.")
    assert diagnostic["scaled"]
    assert diagnostic["lands"]["low"] is None
    assert diagnostic["lands"]["text"] == (
        "Le nombre de terrains se juge sur un deck d’une centaine de cartes.")
    # Ses contresorts, commencés les premiers, ne cachent pas ce qui lui manque.
    contresorts = _sorts(12, "contresort", "interaction") + _sorts(18)
    reponses = [(_carte("cible", "interaction"), 1.0)] * 8 + _ailleurs(52)
    assert [c["key"] for c in _diagnostic(contresorts, reponses)["findings"]] == ["cible"]


def test_un_deck_vide():
    diagnostic = _diagnostic([], _ailleurs(64, pioche=10), absentes=[
        Fiche("Absente", _carte("pioche"), taux=80.0)])
    assert diagnostic["findings"] == diagnostic["strengths"] == []
    assert diagnostic["note"] == "Ajoutez des cartes à ce deck pour obtenir un diagnostic."
    assert diagnostic["average_cost"] == {"deck": None, "reference": None}
    # Ce que jouent les autres se propose déjà.
    assert diagnostic["roles"][0]["missing"] == [{"card_name": "Absente", "rate": 80.0}]


def test_la_note_dit_pourquoi_il_n_y_a_rien():
    entier, chantier = _sorts(64) + _forets(35), _sorts(30)
    assert _diagnostic(entier, _ailleurs(64))["note"] == (
        "Rien de net à signaler : ce deck est proche des autres decks de ce commandant.")
    assert _diagnostic(entier, _ailleurs(64), designation="ces commandants",
                       atypique=True)["note"].startswith(
        "La plupart de vos cartes sont rares dans les autres decks de ces commandants")
    assert _diagnostic(entier, decks=0)["note"] == (
        "Aucun deck auquel le comparer pour l’instant : seule sa base de mana est située, sur des "
        "repères tous commandants confondus.")
    # Soixante cartes choisies, mais quatre-vingts en tout : rien ne la situe non plus.
    assert _diagnostic(_sorts(64) + _forets(15), decks=0)["note"] == (
        "Aucun deck auquel le comparer pour l’instant.")
    assert _diagnostic(chantier, decks=0)["note"] == (
        "Liste en cours, et aucun deck auquel la comparer pour l’instant.")


def test_la_moyenne_n_est_jamais_une_cible():
    """Aucune phrase n'ordonne ni ne juge, et chacune se termine."""
    pour_tous = {role: 10 for role in ROLES if role != "interaction"}
    decks = (_sorts(99, cout=5), _forets(99), _deux_couleurs(5, 30),
             *(_sorts(40, role, cout=1.2) + _sorts(20) + _forets(39) for role in pour_tous))
    phrases = []
    for deck in decks:
        for ailleurs in (_ailleurs(99, **pour_tous), _ailleurs(64)):
            diagnostic = _diagnostic(deck, ailleurs, identite="GW", cout_reference=3)
            phrases += [c["text"] for c in diagnostic["findings"] + diagnostic["strengths"]]
    assert len(set(phrases)) >= 20
    for phrase in phrases:
        assert phrase.endswith("."), phrase
        assert not re.search(r"\b(erreur|défaut|mauvais\w*|devez|devriez|il faut|trop peu)\b",
                             phrase), phrase


def test_nombres_en_toutes_lettres():
    assert [environ(nombre) for nombre in (10.4, 14.6, 4.4)] == [
        "une dizaine", "une quinzaine", "4 environ"]
    assert decimal(3.386) == "3,39"
    assert (pluriel(1, "terrain"), pluriel(2, "terrain")) == ("1 terrain", "2 terrains")
    assert pluriel(3, "deck public", "decks publics") == "3 decks publics"
