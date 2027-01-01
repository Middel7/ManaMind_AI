"""roles_deck.py — Ce que fait une carte dans un deck.

Les recommandations écrivent des phrases : « Votre deck compte 4 cartes de
pioche ». Les 50 catégories de deck_categories.py ne le permettent pas : elles
reconnaissent les tags par motif, et rangent Krark, the Thumbless dans les
contresorts ou Path to Exile dans la recherche de terrains. Sans gravité dans un
tableau de cinquante lignes, l'erreur saute aux yeux dans une phrase.

Les neuf rôles d'ici reposent donc sur des listes de tags explicites, contrôlées
sur des cartes connues. Un tag absent de ces listes ne donne aucun rôle : un
compte un peu court vaut mieux qu'un compte faux.

Rien ne lit la base : tout se calcule depuis la fiche d'une carte et ses tags.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cache

# ── Les rôles ─────────────────────────────────────────────────────────────────

# Dans l'ordre d'une partie : trouver ses cartes, les payer, répondre, tenir.
ROLES = {
    "pioche": "Pioche",
    "acceleration": "Accélération",
    "interaction": "Interaction",
    "cible": "Destruction ciblée",
    "masse": "Destruction de masse",
    "contresort": "Contresorts",
    "protection": "Protection",
    "tuteur": "Tuteurs",
    "recursion": "Récupération du cimetière",
}

# Réunies sous « interaction » : un même fait ne se signale pas trois fois.
REPONSES = ("cible", "masse", "contresort")

# Singulier et pluriel, pour compter dans une phrase.
NOMS = {
    "pioche": ("carte de pioche", "cartes de pioche"),
    "acceleration": ("carte d’accélération", "cartes d’accélération"),
    "interaction": ("carte d’interaction", "cartes d’interaction"),
    "cible": ("destruction ciblée", "destructions ciblées"),
    "masse": ("destruction de masse", "destructions de masse"),
    "contresort": ("contresort", "contresorts"),
    "protection": ("carte de protection", "cartes de protection"),
    "tuteur": ("tuteur", "tuteurs"),
    "recursion": ("carte de récupération", "cartes de récupération"),
}
_MASCULINS = {"contresort", "tuteur"}

# « pure draw » n'y est pas : Mind Stone et les terrains à recyclage le portent aussi,
# pour la carte qui les remplace une fois sacrifiés ou défaussés.
_PIOCHE = {
    "draw engine", "repeatable pure draw", "burst draw", "phyrexian arena draw",
    "fact or fiction", "divination", "repeatable loot", "wheel", "wheel-one-sided",
    "wheel-symmetrical", "miniwheel", "impulsive draw", "repeatable impulsive draw",
    "long term impulsive draw", "repeatable plunder", "plunder",
}
# Une carte qui en rapporte plus qu'elle n'en coûte, sans dire d'où. Reprises au
# cimetière ou cherchées dans la bibliothèque, elles ne sont pas piochées.
_AVANTAGE = {"hand-positive", "repeatable card advantage", "card advantage"}
_ACCELERATION = {
    "ramp", "mana rock", "utility mana rock", "mana rock with set's mechanic",
    "mana dork", "mana dork egg", "mana producer", "land ramp", "multi land ramp",
    "play additional land", "combat ramp", "repeatable treasures", "ritual", "fast mana",
    "mana increaser", "ramp with set's mechanic",
}
# Path to Exile donne un terrain à celui qu'elle vise, Imprisoned in the Moon change sa
# cible en terrain : elles n'accélèrent que l'adversaire. Hors des réponses, la table
# entière en profite, vous compris.
_ACCELERATION_ADVERSE = {"donate rampant growth", "swap removal", "deanimate"}
# Sun Titan ramène un terrain comme il ramènerait autre chose, Ojer Taq en devient un en
# mourant : ces tags le disent, mais personne ne les joue pour accélérer.
_TERRAIN_ACCESSOIRE = {"land ramp", "multi land ramp", "combat ramp"}
_SANS_ACCELERER = {"cheat death-self", "copy-permanent", "impulse-permanent",
                   "reanimate-permanent", "sneak-permanent", "theft-permanent"}
# « multi removal » n'y est pas : détruire deux ou trois cibles ne vide pas la table.
_MASSE = {"sweeper", "sweeper-one-sided"}
_CONTRESORT = {"modal counterspell", "gold counterspell", "mana leak series"}
# Les trois derniers nomment une famille de destructions sans redire « spot removal ».
_CIBLE = {"spot removal", "doom blade", "one-sided fight", "drain creature"}
# Détruire un terrain, et rien d'autre, ne répond pas à une menace.
_RETRAIT_UTILE = {"removal-permanent", "removal-nonland", "removal-creature",
                  "removal-artifact", "removal-enchantment", "disenchant/naturalize"}
_PROTECTION = {"gives indestructible", "gives hexproof"}
# Un tuteur trouve la carte de votre choix, pas un terrain ni son propre double.
# Les autres tags disent où va la carte ou d'où elle vient, sans dire laquelle, ou
# gênent les recherches des adversaires.
_PAS_UN_TUTEUR = ("tutor-land", "tutor-self", "tutor-to-", "tutor-from-", "tutor-interaction")


def roles(tags: Iterable[str], terrain: bool) -> frozenset[str]:
    """Les rôles d'une carte, d'après ses tags de fonction."""
    t = set(tags)
    trouves: set[str] = set()

    if t & _PIOCHE or t & _AVANTAGE and not any(
            tag.startswith(("regrowth", "tutor-")) for tag in t):
        trouves.add("pioche")

    retraits = {tag for tag in t if tag.startswith("removal-")}
    if any(tag.startswith("counterspell") for tag in t) or t & _CONTRESORT:
        trouves.add("contresort")
    if t & _MASSE:
        trouves.add("masse")
    elif "contresort" not in trouves and (
            t & _CIBLE or retraits - {"removal-land"}) and (
            "removal-land" not in t or t & _RETRAIT_UTILE):
        trouves.add("cible")
    if trouves & set(REPONSES):
        trouves.add("interaction")

    acceleration = t & _ACCELERATION
    if t & _SANS_ACCELERER:
        acceleration -= _TERRAIN_ACCESSOIRE
    if "interaction" in trouves and t & _ACCELERATION_ADVERSE:
        acceleration = set()
    # Tout terrain donne du mana : les compter viderait le mot de son sens.
    if acceleration and not terrain:
        trouves.add("acceleration")

    # Darksteel Mutation rend indestructible la créature qu'elle neutralise.
    if any(tag.startswith("protects-") for tag in t) or (
            t & _PROTECTION and "cible" not in trouves):
        trouves.add("protection")
    recherches = {tag for tag in t if tag.startswith("tutor-")}
    # Rien d'autre qu'une mise au cimetière : vous y envoyez la carte de votre choix.
    if recherches == {"tutor-to-graveyard"} or any(
            not tag.startswith(_PAS_UN_TUTEUR) for tag in recherches):
        trouves.add("tuteur")
    # Une carte qui ne ramène qu'elle-même ne rend rien au reste du deck, et
    # « reanimate-cast » dit comment elle revient, pas laquelle. « regrowth » tout
    # court se dit aussi d'une recherche qui regarde au cimetière.
    if any((tag.startswith(("regrowth-", "reanimate-")) and not tag.endswith(("-self", "-cast")))
           or tag == "mass reanimation" for tag in t) or "regrowth" in t and not recherches:
        trouves.add("recursion")
    return frozenset(trouves)


def denombrer(role: str, nombre: int) -> str:
    """« aucune carte de pioche », « 1 contresort », « 4 tuteurs »."""
    singulier, pluriel = NOMS[role]
    if not nombre:
        return f"{'aucun' if role in _MASCULINS else 'aucune'} {singulier}"
    return f"{nombre} {pluriel if nombre > 1 else singulier}"


# ── Les thèmes ────────────────────────────────────────────────────────────────

# Un type que des cartes portent et que d'autres récompensent. Les tags
# « typal-elf » et « synergy-artifact » disent qui récompense, la ligne de type
# dit qui porte : l'explication se vérifie des deux côtés. Un type absent d'ici
# n'est pas expliqué, faute de nom français sûr.
_TYPES = {
    "artifact": ("Artefact", "artefacts"),
    "aura": ("Aura", "auras"),
    "enchantment": ("Enchantement", "enchantements"),
    "equipment": ("Équipement", "équipements"),
    "planeswalker": ("Planeswalker", "planeswalkers"),
    "saga": ("Saga", "sagas"),
    "vehicle": ("Véhicule", "véhicules"),
    "ally": ("Allié", "Alliés"), "angel": ("Ange", "Anges"),
    "artificer": ("Artificier", "Artificiers"), "assassin": ("Assassin", "Assassins"),
    "beast": ("Bête", "Bêtes"), "bird": ("Oiseau", "Oiseaux"), "cat": ("Chat", "Chats"),
    "cleric": ("Clerc", "Clercs"), "demon": ("Démon", "Démons"),
    "dinosaur": ("Dinosaure", "Dinosaures"), "dog": ("Chien", "Chiens"),
    "dragon": ("Dragon", "Dragons"), "druid": ("Druide", "Druides"),
    "dwarf": ("Nain", "Nains"), "eldrazi": ("Eldrazi", "Eldrazi"),
    "elemental": ("Élémental", "Élémentaux"), "elf": ("Elfe", "Elfes"),
    "giant": ("Géant", "Géants"), "goblin": ("Gobelin", "Gobelins"),
    "golem": ("Golem", "Golems"), "horror": ("Horreur", "Horreurs"),
    "human": ("Humain", "Humains"), "hydra": ("Hydre", "Hydres"),
    "insect": ("Insecte", "Insectes"), "knight": ("Chevalier", "Chevaliers"),
    "merfolk": ("Ondin", "Ondins"), "minotaur": ("Minotaure", "Minotaures"),
    "mutant": ("Mutant", "Mutants"), "myr": ("Myr", "Myrs"), "ninja": ("Ninja", "Ninjas"),
    "phyrexian": ("Phyrexian", "Phyrexians"), "pirate": ("Pirate", "Pirates"),
    "rat": ("Rat", "Rats"), "rogue": ("Gredin", "Gredins"),
    "samurai": ("Samouraï", "Samouraïs"), "shaman": ("Shamane", "Shamanes"),
    "shrine": ("Sanctuaire", "Sanctuaires"), "skeleton": ("Squelette", "Squelettes"),
    "sliver": ("Slivoïde", "Slivoïdes"), "snake": ("Serpent", "Serpents"),
    "soldier": ("Soldat", "Soldats"), "spider": ("Araignée", "Araignées"),
    "spirit": ("Esprit", "Esprits"), "squirrel": ("Écureuil", "Écureuils"),
    "treefolk": ("Sylvin", "Sylvins"), "vampire": ("Vampire", "Vampires"),
    "warrior": ("Guerrier", "Guerriers"), "wizard": ("Sorcier", "Sorciers"),
    "wolf": ("Loup", "Loups"), "zombie": ("Zombie", "Zombies"),
}

# Les thèmes qu'une ligne de type ne dit pas, ou pas seule : (la carte profite
# des autres, les autres profitent de la carte).
_PHRASES = {
    "legendaires": ("Profite de vos {n} créatures légendaires.",
                    "Créature légendaire : {n} cartes de votre deck en profitent."),
    "sorts": ("Profite de vos {n} éphémères et rituels.",
              "Éphémère ou rituel : {n} cartes de votre deck en profitent."),
    "marqueurs": ("Profite des marqueurs +1/+1 que posent {n} de vos cartes.",
                  "Pose des marqueurs +1/+1, dont {n} de vos cartes profitent."),
    "jetons": ("Profite des jetons que créent {n} de vos cartes.",
               "Crée des jetons, dont {n} de vos cartes profitent."),
} | {
    cle: (f"Profite de vos {{n}} {pluriel}.",
          f"{singulier} : {{n}} cartes de votre deck en profitent.")
    for cle, (singulier, pluriel) in _TYPES.items()
}

_PORTENT = {
    "marqueurs": {"gives pp counters", "gives pp counters to all",
                  "repeatable pp counters", "gains pp counters"},
    "jetons": {"repeatable creature tokens", "token generator"},
}
_RECOMPENSENT = {
    "legendaires": {"synergy-legendary"},
    "sorts": {"synergy-instant", "synergy-sorcery"},
    "marqueurs": {"pp counters matter", "counter doubler"},
    "jetons": {"synergy-token", "synergy-token-creature"},
}


def _face_avant(texte: str | None) -> str:
    return (texte or "").split("//")[0]


def _mots(type_line: str | None) -> set[str]:
    return set(re.findall(r"[a-z]+", _face_avant(type_line).lower()))


def themes_portes(tags: Iterable[str], type_line: str | None) -> frozenset[str]:
    """Ce que la carte est ou apporte, et que d'autres récompensent."""
    t, mots = set(tags), _mots(type_line)
    portes = mots & _TYPES.keys()
    if {"legendary", "creature"} <= mots:
        portes.add("legendaires")
    if mots & {"instant", "sorcery"}:
        portes.add("sorts")
    # Un jeton offert à l'adversaire ne nourrit pas votre deck.
    portes |= {theme for theme, voulus in _PORTENT.items()
               if t & voulus and not (theme == "jetons" and "donate token" in t)}
    return frozenset(portes)


def themes_recompenses(tags: Iterable[str]) -> frozenset[str]:
    """Ce que la carte récompense chez les autres."""
    t = set(tags)
    types = {tag.split("-", 1)[1] for tag in t if tag.startswith(("typal-", "synergy-"))}
    return frozenset((types & _TYPES.keys())
                     | {theme for theme, voulus in _RECOMPENSENT.items() if t & voulus})


def phrase_theme(theme: str, nombre: int, recompense: bool) -> str:
    """« Profite de vos 38 Elfes. » si la carte récompense le thème, sinon
    « Elfe : 26 cartes de votre deck en profitent. »"""
    return _PHRASES[theme][0 if recompense else 1].format(n=nombre)


# ── La fiche d'une carte ──────────────────────────────────────────────────────

COULEURS = "WUBRG"
_BASES = {"plains": "W", "island": "U", "swamp": "B", "mountain": "R", "forest": "G"}
TOUTES = "*"

_TERRAINS_DE_BASE = {f"{neige}{base}" for base in (*_BASES, "wastes")
                     for neige in ("", "snow-covered ")}


def is_basic_land(name: str | None) -> bool:
    """Terrain de base : la seule carte qu'un deck joue par dizaines.

    Les statistiques comptent des decks, pas des exemplaires : toute comparaison
    le laisse de côté.
    """
    return (name or "").strip().lower() in _TERRAINS_DE_BASE


def symboles(cout: str | None) -> str:
    """Les symboles colorés d'un coût, un par lettre : « {2}{W}{W/U} » → « WWU ».

    Un symbole hybride compte pour chacune de ses couleurs, comme dans les
    pages : on ignore laquelle sera payée.
    """
    lus = re.findall(r"\{[^}]+\}", _face_avant(cout))
    return "".join(c for c in COULEURS for symbole in lus if c in symbole)


def sources(texte: str | None, type_line: str | None) -> frozenset[str]:
    """Les couleurs de mana qu'une carte peut donner ; `TOUTES` si elle n'en choisit pas.

    Un terrain de recherche vaut pour ce qu'il rapporte : sans lui, un deck de
    trois couleurs paraissait à court de tout.
    """
    texte = texte or ""
    vues: set[str] = set()
    # Le mot entier : un coût « additional {1}{B} » n'ajoute rien.
    for phrase in re.findall(r"\b[Aa]dds?\b[^.]*", texte):
        if re.search(r"any (one )?color|any type|chosen color", phrase, re.I):
            vues.add(TOUTES)
        vues |= {c for c in COULEURS if f"{{{c}}}" in phrase}
    minuscules = texte.lower()
    if not vues and "land" in _mots(type_line) and "search your library" in minuscules:
        vues = {c for base, c in _BASES.items()
                if re.search(rf"\b{base}\b", minuscules)} or {TOUTES}
    return frozenset(vues)


@dataclass(frozen=True, slots=True)
class Carte:
    """Ce que les calculs ont besoin de savoir d'une carte du catalogue."""

    nom: str
    type_line: str = ""
    cout: float | None = None
    identite: frozenset[str] = frozenset()
    roles: frozenset[str] = frozenset()
    porte: frozenset[str] = frozenset()
    recompense: frozenset[str] = frozenset()
    symboles: str = ""
    sources: frozenset[str] = frozenset()
    legale: bool = True

    @property
    def face(self) -> str:
        """Le nom de la face avant, celui que citent les statistiques."""
        return _face_avant(self.nom).strip()

    @property
    def usuel(self) -> str:
        """Le nom sous lequel une phrase la cite : « Kolvori » pour « Kolvori, God of Kinship ».

        Entier, sa virgule se confondrait avec celles de l'énumération.
        """
        return self.face.split(", ")[0]

    @property
    def terrain(self) -> bool:
        """Terrain d'emblée ; un sort dont seul le verso en est un reste un sort."""
        return "land" in _mots(self.type_line)

    @property
    def sort(self) -> bool:
        """Entre dans la courbe : aucune face n'est un terrain, et le coût est connu.

        Même règle que la courbe des pages et que la moyenne à laquelle elle se
        compare (commander_curve.py).
        """
        return self.cout is not None and "land" not in self.type_line.lower()


@cache
def _partage(ensemble: frozenset[str]) -> frozenset[str]:
    """Un seul objet par ensemble : 36 000 cartes en ont moins de deux mille différents,
    et un par carte faisait passer le catalogue en mémoire de 25 à 69 Mo."""
    return ensemble


def decrire(*, nom: str, type_line: str | None, cout: float | None, mana: str | None,
            texte: str | None, identite: Iterable[str] | None, tags: Iterable[str],
            legale: bool = True) -> Carte:
    """La fiche d'une carte, depuis sa ligne de catalogue et ses tags."""
    tags = set(tags)
    terrain = "land" in _mots(type_line)
    return Carte(
        nom=nom, type_line=sys.intern(type_line or ""),
        cout=None if cout is None else float(cout),
        identite=_partage(frozenset(identite or ())), roles=_partage(roles(tags, terrain)),
        porte=_partage(themes_portes(tags, type_line)),
        recompense=_partage(themes_recompenses(tags)), symboles=sys.intern(symboles(mana)),
        sources=_partage(sources(texte, type_line)), legale=bool(legale))
