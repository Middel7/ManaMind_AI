"""Rôles et thèmes d'une carte : ce que les phrases en disent doit être vrai d'elle.

Les tags sont ceux du catalogue, recopiés pour des cartes que tout joueur
connaît : une carte rangée au mauvais endroit se voit ici, pas à l'écran.
"""
from __future__ import annotations

import pytest

from manamind.roles_deck import (
    NOMS,
    REPONSES,
    ROLES,
    TOUTES,
    decrire,
    denombrer,
    is_basic_land,
    phrase_theme,
    roles,
    sources,
    symboles,
    themes_portes,
    themes_recompenses,
)

# {carte: (terrain, ses tags, ses rôles)}
CARTES = {
    # « interrupt » est un ancien type de carte, pas un contresort.
    "Dark Ritual": (False, {"adds multiple mana", "interrupt", "ritual"}, {"acceleration"}),
    # Elle en rapporte deux ; les suivantes ne font que se remplacer.
    "Night's Whisper": (False, {"hand-positive", "pure draw"}, {"pioche"}),
    "Mind Stone": (False, {"hand-neutral", "pure draw", "utility mana rock"}, {"acceleration"}),
    "Ketria Triome": (True, {"activate from hand", "fetchable", "hand-neutral", "pure draw"},
                      set()),
    # Une main plus grande n'est pas une pioche.
    "Thought Vessel": (False, {"hand size increase", "refund", "utility mana rock"},
                       {"acceleration"}),
    # Elles donnent du mana sans être des pierres ni des créatures à mana.
    "Birgi, God of Storytelling": (False, {"mana producer", "non mana ability mana",
                                           "repeatable impulsive draw"},
                                   {"acceleration", "pioche"}),
    "Savage Ventmaw": (False, {"adds multiple mana", "combat ramp", "non mana ability mana"},
                       {"acceleration"}),
    "Tinder Wall": (False, {"burn creature", "mana dork egg", "spot removal"},
                    {"acceleration", "cible", "interaction"}),
    # Vous choisissez à qui va le terrain.
    "Fertilid": (False, {"donate rampant growth", "land ramp", "tutor-land-basic",
                         "tutor-land-to-battlefield"}, {"acceleration"}),
    # Le terrain va à l'adversaire.
    "Path to Exile": (
        False, {"donate rampant growth", "land ramp", "removal-creature", "removal-exile",
                "spot removal", "swap removal", "tutor-land-basic"}, {"cible", "interaction"}),
    # Sa cible devient un terrain, ou un Trésor, que l'adversaire garde.
    "Imprisoned in the Moon": (
        False, {"deanimate", "gives mana ability", "land ramp", "removal-creature",
                "removal-land", "spot removal"}, {"cible", "interaction"}),
    "Vraska, Betrayal's Sting": (False, {"deanimate", "draw engine", "ramp", "removal-creature"},
                                 {"cible", "interaction", "pioche"}),
    # Chercher un terrain, c'est accélérer, pas aller chercher une carte.
    "Cultivate": (False, {"card advantage (no-draw)", "land ramp", "tutor-land-basic",
                          "tutor-land-to-battlefield", "tutor-to-hand"}, {"acceleration"}),
    "Growth Spiral": (False, {"cantrip", "hand-neutral", "land ramp", "sneak-land"},
                      {"acceleration"}),
    # Elle ramène aussi bien un terrain qu'autre chose : ce n'est pas accélérer.
    "Sun Titan": (False, {"land ramp", "mana value matters", "reanimate-permanent"},
                  {"recursion"}),
    "Broodcaller Scourge": (False, {"combat ramp", "land ramp", "sneak-permanent"}, set()),
    # Il ne devient un terrain qu'en mourant.
    "Ojer Taq, Deepest Foundation": (False, {"cheat death-self", "land ramp", "token doubler"},
                                     set()),
    # Un sort qui rembourse son mana n'en donne pas.
    "Snap": (False, {"full refund", "removal-bounce", "removal-creature", "ritual-untap",
                     "spot removal"}, {"cible", "interaction"}),
    "Regrowth": (False, {"hand-neutral", "regrowth-any"}, {"recursion"}),
    # Reprendre une carte au cimetière n'est pas en piocher une.
    "Phyrexian Reclamation": (False, {"card advantage (no-draw)", "regrowth-creature",
                                      "repeatable card advantage"}, {"recursion"}),
    "Herald's Horn": (False, {"cost-reducer-creature", "repeatable card advantage",
                              "typal-choose"}, {"pioche"}),
    # Elle gagne la partie, et ne tient aucun de ces rôles.
    "Craterhoof Behemoth": (False, {"creature count matters", "overrun", "toughness boost to all",
                                    "triggered ability"}, set()),
    "Counterspell": (False, {"counterspell", "interrupt"}, {"contresort", "interaction"}),
    "Swan Song": (False, {"counterspell-instant", "counterspell-sorcery", "donate token",
                          "swap removal"}, {"contresort", "interaction"}),
    "Mana Leak": (False, {"interrupt", "mana leak series", "single target instant/sorcery"},
                  {"contresort", "interaction"}),
    # Il reprend vos propres sorts, pas ceux des autres.
    "Krark, the Thumbless": (False, {"coin flip", "copy-spell", "remove-from-stack"}, set()),
    "Wrath of God": (False, {"removal-creature", "removal-destroy", "sweeper"},
                     {"interaction", "masse"}),
    # Ciblée au départ, elle vide la table : elle ne compte qu'une fois.
    "Cyclonic Rift": (False, {"removal-bounce", "removal-nonland", "spot removal",
                              "sweeper-one-sided"}, {"interaction", "masse"}),
    "Blasphemous Edict": (False, {"multi removal", "removal-creature", "removal-sacrifice",
                                  "sweeper"}, {"interaction", "masse"}),
    # Seul le nom de leur famille dit qu'elles détruisent.
    "Go for the Throat": (False, {"doom blade", "single target instant/sorcery"},
                          {"cible", "interaction"}),
    "Ram Through": (False, {"burn player", "one-sided fight", "synergy-trample"},
                    {"cible", "interaction"}),
    "Consuming Corruption": (False, {"burn planeswalker", "drain creature", "land count swamp"},
                             {"cible", "interaction"}),
    # Deux cibles ne vident pas la table.
    "Force of Vigor": (False, {"disenchant/naturalize", "multi removal", "removal-destroy",
                               "spot removal"}, {"cible", "interaction"}),
    "Decimate": (False, {"multi removal", "removal-artifact", "removal-creature",
                         "removal-destroy", "removal-enchantment", "removal-land"},
                 {"cible", "interaction"}),
    "Gravitational Shift": (False, {"mass shrink", "power boost to all", "power reduction"},
                            set()),
    # Détruire un terrain ne répond pas à une menace.
    "Strip Mine": (True, {"removal-destroy", "removal-land", "spot removal"}, set()),
    "Acidic Slime": (False, {"disenchant/naturalize", "removal-destroy", "removal-land",
                             "spot removal"}, {"cible", "interaction"}),
    "Assassin's Trophy": (False, {"donate rampant growth", "removal-destroy", "removal-permanent",
                                  "spot removal", "swap removal"}, {"cible", "interaction"}),
    "Demonic Tutor": (False, {"tutor-card", "tutor-to-hand"}, {"tuteur"}),
    # Elle cherche une créature ou un terrain : les deux comptent.
    "Archdruid's Charm": (
        False, {"land ramp", "removal-exile", "spot removal", "tutor-creature", "tutor-land-any",
                "tutor-land-to-battlefield", "tutor-to-hand"},
        {"acceleration", "cible", "interaction", "tuteur"}),
    # Intuition cherche, elle ne pioche pas.
    "Intuition": (False, {"card advantage", "tutor-card", "tutor-to-graveyard",
                          "tutor-to-hand"}, {"tuteur"}),
    # Pour le cimetière, mais la carte de votre choix.
    "Unmarked Grave": (False, {"tutor-to-graveyard"}, {"tuteur"}),
    # Un terrain, un partenaire nommé d'avance, son propre double : aucun choix.
    "Expedition Map": (False, {"egg", "tutor-land-any", "tutor-to-hand"}, set()),
    "Sam, Loyal Attendant": (False, {"repeatable food", "tutor-to-hand", "tutored by name",
                                     "tutors by name"}, set()),
    "Elvish Clancaller": (False, {"anthem", "tutor-self", "tutor-to-battlefield", "typal-elf"},
                          set()),
    # Elle détourne les recherches des autres.
    "Opposition Agent": (False, {"hate-tutor", "theft-cast", "tutor-from-opponent",
                                 "tutor-interaction", "tutor-to-exile"}, set()),
    "Phyrexian Arena": (False, {"draw engine", "phyrexian arena draw", "repeatable pure draw"},
                        {"pioche"}),
    "Heroic Intervention": (False, {"gives hexproof", "protects-all", "protects-permanent"},
                            {"protection"}),
    "The Walls of Ba Sing Se": (False, {"gives indestructible", "keyword anthem"},
                                {"protection"}),
    "Bedrock Tortoise": (False, {"buttstrike", "gives hexproof", "keyword anthem"},
                         {"protection"}),
    # Elle neutralise la créature qu'elle rend indestructible.
    "Darksteel Mutation": (False, {"gives indestructible", "humble", "removal-creature",
                                   "spot removal", "type change"}, {"cible", "interaction"}),
    "Praetor's Counsel": (False, {"burst draw", "hand-positive", "regrowth"},
                          {"pioche", "recursion"}),
    # Elle cherche Command Tower dans la bibliothèque ou au cimetière, et rien d'autre.
    "Tower Winder": (False, {"hand-neutral", "regrowth", "tutor-land-specific", "tutor-to-hand",
                             "tutors by name"}, set()),
    # Elles ne rendent rien au reste du deck.
    "Reassembling Skeleton": (False, {"activate from graveyard", "reanimate-self"}, set()),
    "Gravecrawler": (False, {"castable from graveyard", "reanimate-cast", "reanimate-self",
                             "typal-zombie"}, set()),
    "Emry, Lurker of the Loch": (False, {"mill-self", "reanimate-artifact", "reanimate-cast"},
                                 {"recursion"}),
    # Tout terrain donne du mana : les compter viderait le mot de son sens.
    "Ancient Tomb": (True, {"adds multiple mana", "burn-you", "ramp", "sol land"}, set()),
}


@pytest.mark.parametrize("carte", CARTES)
def test_roles_de_cartes_connues(carte):
    terrain, tags, attendus = CARTES[carte]
    assert roles(tags, terrain) == attendus


def test_un_tag_inconnu_ne_donne_aucun_role():
    assert roles({"slush art", "single english word name"}, False) == frozenset()


def test_chaque_role_se_nomme_et_se_compte():
    assert set(NOMS) == set(ROLES)
    assert set(REPONSES) < set(ROLES)
    assert denombrer("pioche", 0) == "aucune carte de pioche"
    assert denombrer("tuteur", 0) == "aucun tuteur"
    assert denombrer("contresort", 1) == "1 contresort"
    assert denombrer("masse", 9) == "9 destructions de masse"
    assert denombrer("acceleration", 4) == "4 cartes d’accélération"


# ── Les thèmes ───────────────────────────────────────────────────────────────

def test_un_theme_se_lit_des_deux_cotes():
    # Une carte peut porter un type et le récompenser.
    type_line, tags = "Creature — Elf Druid", {"mana dork", "typal-elf"}
    assert themes_portes(tags, type_line) == {"elf", "druid"}
    assert themes_recompenses(tags) == {"elf"}
    assert themes_portes((), "Legendary Creature — Human Wizard") == {
        "human", "wizard", "legendaires"}
    assert themes_portes((), "Legendary Artifact") == {"artifact"}


def test_seule_la_face_avant_porte_un_type():
    assert themes_portes((), "Enchantment — Saga // Enchantment Creature — Goblin Shaman") == {
        "enchantment", "saga"}


def test_un_jeton_offert_ne_nourrit_pas_le_deck():
    assert "jetons" in themes_portes({"repeatable creature tokens"}, "Creature")
    assert "jetons" not in themes_portes({"token generator", "donate token"}, "Instant")


def test_un_type_sans_nom_francais_ne_s_explique_pas():
    assert themes_portes((), "Creature — Brushwagg") == frozenset()
    assert themes_recompenses({"typal-brushwagg", "synergy-flicker"}) == frozenset()


def test_les_phrases_de_theme_portent_leur_compte():
    assert phrase_theme("elf", 38, recompense=True) == "Profite de vos 38 Elfes."
    assert phrase_theme("elf", 26, recompense=False) == (
        "Elfe : 26 cartes de votre deck en profitent.")
    assert phrase_theme("sorts", 12, recompense=True) == "Profite de vos 12 éphémères et rituels."


# ── Terrains de base, coûts et mana ──────────────────────────────────────────

@pytest.mark.parametrize("nom", ["Forest", "island", " Snow-Covered Swamp ", "Wastes"])
def test_terrains_de_base(nom):
    assert is_basic_land(nom)


@pytest.mark.parametrize("nom", ["Breeding Pool", "Forest Bear", "Command Tower", "", None])
def test_les_autres_cartes_ne_sont_pas_des_terrains_de_base(nom):
    assert not is_basic_land(nom)


def test_symboles_d_un_cout():
    assert symboles("{2}{W}{W}") == "WW"
    # Un hybride compte pour chacune de ses couleurs, un symbole phyrexian pour la sienne.
    assert symboles("{W/U}{G/P}") == "WUG"
    assert symboles("{1}{B} // {4}{R}{R}") == "B"
    assert symboles(None) == ""


def test_sources_de_mana():
    assert sources("{T}: Add {G} or {W}.", "Land") == {"G", "W"}
    assert sources("{T}: Add one mana of any color in your commander’s color identity.",
                   "Land") == {TOUTES}
    assert sources("Search your library for a Forest or Island card, put it onto the battlefield, "
                   "then shuffle.", "Land") == {"G", "U"}
    assert sources("Search your library for a basic land card, put it onto the battlefield tapped, "
                   "then shuffle.", "Land") == {TOUTES}
    # Chercher un terrain avec un sort n'est pas en être un, ni payer un coût additionnel.
    assert sources("Search your library for a basic land card.", "Sorcery") == frozenset()
    assert sources("You may pay an additional {1}{B} as you cast this spell.",
                   "Instant") == frozenset()
    assert sources("Whenever you tap a land for mana, that player adds {G}.", "Artifact") == {"G"}
    assert sources(None, "Creature — Elf") == frozenset()


# ── La fiche d'une carte ─────────────────────────────────────────────────────

def _fiche(nom, type_line="Creature", cout=2.0, tags=()):
    return decrire(nom=nom, type_line=type_line, cout=cout, mana=None, texte=None, identite=None,
                   tags=tags)


def test_noms_d_une_carte():
    carte = _fiche("Esika, God of the Tree // The Prismatic Bridge")
    assert carte.face == "Esika, God of the Tree"
    assert carte.usuel == "Esika"


def test_un_sort_dont_le_verso_est_un_terrain_reste_un_sort():
    verso = _fiche("Bala Ged Recovery // Bala Ged Sanctuary", "Sorcery // Land", 3,
                   {"regrowth-any"})
    assert not verso.terrain
    # Il quitte pourtant la courbe, comme dans la moyenne à laquelle elle se compare.
    assert not verso.sort
    assert verso.roles == {"recursion"}
    assert _fiche("Command Tower", "Land", 0).terrain
    assert _fiche("Sol Ring", "Artifact", 1).sort


def test_une_carte_sans_cout_connu_reste_hors_de_la_courbe():
    assert not _fiche("Carte", cout=None).sort
