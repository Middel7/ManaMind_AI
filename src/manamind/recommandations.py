"""recommandations.py — Que jouer de plus dans un deck, que retirer, et pourquoi.

Quatre composantes classent les ajouts : ce que jouent les decks du même
commandant, ce qui accompagne les cartes déjà choisies, ce qui est propre à ce
commandant, ce qui manque au deck. Les retraits suivent la même logique à
l'envers : une carte peu jouée n'est pas mauvaise, et n'est désignée que si
plusieurs raisons convergent.

La disponibilité et le prix n'entrent dans aucun calcul : ils accompagnent
chaque carte, et l'utilisateur en fait ce qu'il veut. Aucune note n'est
renvoyée non plus : elle prêterait à l'ordre une précision qu'il n'a pas.

Chaque phrase sort du calcul qu'elle explique. Une donnée absente se dit, elle
ne se remplace pas : une carte sortie hier n'est pas « rarement jouée ».

Tout ce qui précède la partie « Lecture » se calcule sans base.
"""

from __future__ import annotations

import logging
import math
import threading
from collections import Counter, defaultdict
from collections.abc import Callable, Container, Iterable, Mapping
from dataclasses import dataclass, field, replace

from sqlalchemy import bindparam, text

from manamind import nouveautes
from manamind.combos import deck_combos
from manamind.commanders import SEPARATOR, split_commanders
from manamind.db.engine import SessionLocal
from manamind.diagnostic_deck import (
    DECKS_BON,
    DECKS_MIN,
    DECKS_MOYEN,
    ECART_COUT,
    Fiche,
    Role,
    comparer_roles,
    cout_moyen,
    diagnostiquer,
    environ,
    est_complet,
    pluriel,
    repere_terrains,
)
from manamind.disponibilite import ABSENTE, INCONNUE, Inventaire, cle as cle_inventaire
from manamind.nouveautes import compacte
from manamind.roles_deck import ROLES, Carte, decrire, denombrer, is_basic_land, phrase_theme

log = logging.getLogger(__name__)

# ── Réglages ──────────────────────────────────────────────────────────────────

# Le poids de chaque composante dans l'ordre des ajouts. Mesuré en cachant dix
# cartes à 1 200 decks publics, puis en comptant celles que rendent les 42
# premières propositions : 44 %, contre 43 % pour la popularité seule, avec cinq
# fois plus de cartes peu répandues et des listes plus propres à chaque deck.
# Donner 30 % au besoin et 15 % à la popularité n'en rendait plus que 32 % : les
# joueurs s'écartent volontiers de la moyenne.
POIDS = {"popularite": .60, "synergie": .25, "specificite": .10, "besoin": .05}

# Présence minimale d'une carte proposée, en % des decks du commandant.
TAUX_MIN = 1.0
# À partir de ce taux, une carte est toujours dans la liste : l'accueil compte
# les cartes libres qui l'atteignent, et y renvoie.
TAUX_FREQUENT = 20.0
# Puis à partir de celui-ci, tant qu'il reste des places : la page filtre dessus,
# et une vingtaine de cartes par deck y manquaient sans que rien ne le dise.
TAUX_NOTABLE = 10.0
# Au-delà de ce nombre, ne restent que les cartes fréquentes et celles du joueur.
AJOUTS_MAX = 250

# À partir de quatre cartes du deck liées à elle, une carte y a sa place. Deux
# cartes sont liées quand elles se jouent dans le même genre de decks : c'est une
# ressemblance entre leurs contextes, pas un compte de parties partagées, et les
# phrases ne disent rien de plus.
VOISINES_PLEIN = 4
# Trente-deux fois plus jouée qu'ailleurs : une signature du commandant.
LIFT_PLEIN = 32
# Jouée par plus d'un quart des decks de ses couleurs, une carte accompagne
# tout et n'explique rien.
PART_PARTOUT = .25
# Decks fictifs au taux général : sans eux, deux decks suffisent à faire passer
# une carte pour une signature.
LISSAGE = 20

# Le quart le mieux noté des 42 premières propositions de ces decks, et les trois
# quarts.
NOTE_FORTE, NOTE_BONNE = .57, .43

# Les rôles qu'une carte peut combler. Les tuteurs et la récupération servent
# un plan de jeu : leur absence n'est pas un besoin.
ROLES_DU_BESOIN = ("pioche", "acceleration", "cible", "masse", "contresort", "protection")

# Une carte rare chez les autres.
TAUX_RARE = 5.0
# Assez jouée, ou assez liée au deck, pour y rester sans discussion : 20 % des
# decks sans aucun lien, ou 4 % avec deux (voir `tenue`).
TENUE_SOLIDE = -1.4
# Part de cartes rares au-delà de laquelle un deck suit sa propre voie : ses
# choix n'ont plus à se justifier devant ceux des autres. Un deck public sur cinq.
PART_ATYPIQUE = .50
COUT_ELEVE = 6

# Un thème se remarque quand dix cartes le portent, ou que trois le récompensent.
THEME_PORTE, THEME_RECOMPENSE = 10, 3

CARTES_CITEES = 6
LIGNE_MAX = 70


# ── Calculs ───────────────────────────────────────────────────────────────────

def lift(taux: float, decks_carte: int, potentiels: int, total: int) -> float | None:
    """Combien de fois la carte est plus jouée ici que dans les decks de ses couleurs."""
    ailleurs = decks_carte / max(potentiels, decks_carte, 1)
    if not ailleurs:
        return None
    return ((taux / 100 * total + LISSAGE * ailleurs) / (total + LISSAGE)) / ailleurs


def specificite(valeur: float | None) -> float | None:
    if valeur is None:
        return None
    return max(0.0, min(math.log2(max(valeur, 1e-9)) / math.log2(LIFT_PLEIN), 1.0))


def synergie(voisines: int) -> float:
    return min(voisines / VOISINES_PLEIN, 1.0)


def besoin(manques: Iterable[Role]) -> float:
    """1 quand un rôle de la carte manque nettement au deck, 0 quand aucun ne manque."""
    return max((min(-role.z / 2, 1.0) for role in manques), default=0.0)


def score(composantes: Mapping[str, float | None], poids: Mapping[str, float] = POIDS) -> float:
    """Moyenne pondérée des composantes connues : une donnée absente ne vaut pas zéro."""
    connues = {nom: valeur for nom, valeur in composantes.items() if valeur is not None}
    total = sum(poids[nom] for nom in connues)
    return sum(poids[nom] * valeur for nom, valeur in connues.items()) / total if total else 0.0


def tenue(taux: float, total: int, voisines: int) -> float:
    """Ce qui retient une carte dans un deck : son succès ailleurs, et ses liens ici.

    Les cartes les plus basses se retirent d'abord. À taux égal, une carte rare
    que d'autres du deck accompagnent est presque toujours un choix : chez les
    decks publics, une sur deux a au moins deux voisines, contre une sur neuf
    pour une carte rare prise au hasard.
    """
    p = taux / 100
    return (math.log((p * total + .5) / ((1 - p) * total + .5))
            + .8 * min(voisines, VOISINES_PLEIN))


def confiance(decks: int) -> str:
    if decks >= DECKS_BON:
        return "good"
    if decks >= DECKS_MOYEN:
        return "medium"
    return "low" if decks >= DECKS_MIN else "none"


def adequation(note: float) -> str:
    """Un mot plutôt qu'une note."""
    return "strong" if note >= NOTE_FORTE else "good" if note >= NOTE_BONNE else "fair"


def lier(voisines: Iterable[tuple[str, str, float]],
         presentes: Iterable[str]) -> dict[str, list[str]]:
    """{carte: cartes présentes qui lui sont liées}, de la plus liée à la moins liée.

    Chaque carte n'est décrite que par ses vingt plus proches : un lien vaut
    dans les deux sens, quelle que soit celle qui cite l'autre.
    """
    presentes = set(presentes)
    forces: dict[str, dict[str, float]] = defaultdict(dict)
    for a, b, force in voisines:
        if a == b:
            continue
        if b in presentes:
            forces[a][b] = max(force, forces[a].get(b, 0.0))
        if a in presentes:
            forces[b][a] = max(force, forces[b].get(a, 0.0))
    return {cle: sorted(liees, key=lambda autre: (-liees[autre], autre))
            for cle, liees in forces.items()}


def arrondi(taux: float) -> float:
    """Le taux qui s'affiche et sur lequel la page filtre, à une décimale.

    Arrondi d'abord au centième, comme le fait l'accueil : les deux comptent
    alors les mêmes cartes au-dessus d'un seuil. Un taux infime reste
    au-dessus de zéro, qui se lirait « dans aucun deck ».
    """
    return max(round(round(taux, 2), 1), .1) if taux > 0 else 0.0


# ── Les decks auxquels on compare ─────────────────────────────────────────────

@dataclass(frozen=True)
class Commandant:
    """Un commandant, ou une paire, tel que les statistiques le connaissent."""

    nom: str
    decks: int
    cout_moyen: float | None = None
    paire: bool = False


@dataclass(frozen=True)
class Reference:
    """Les decks publics auxquels un deck se compare, et pourquoi ceux-là."""

    commandant: Commandant | None = None
    # Ce qui remplace le commandant enregistré, quand il n'a pas ses propres
    # decks : la « paire » que complète une carte de la liste, ou une « moitié ».
    substitut: str = ""
    sans_commandant: bool = False

    @property
    def decks(self) -> int:
        return self.commandant.decks if self.commandant else 0

    @property
    def fiable(self) -> bool:
        return self.decks >= DECKS_MIN

    @property
    def designation(self) -> str:
        """« ce commandant », ou « ces commandants » pour une paire."""
        return "ces commandants" if self.commandant and self.commandant.paire else "ce commandant"

    @property
    def texte(self) -> str:
        if self.sans_commandant:
            return "Ce deck n’a pas de commandant : indiquez-le pour le comparer à d’autres."
        if not self.decks:
            return ("Aucun deck public de ce commandant n’est connu : il n’y a rien à quoi "
                    "comparer le vôtre.")
        if not self.fiable:
            return (f"Seulement {pluriel(self.decks, 'deck public', 'decks publics')} de "
                    f"{self.designation} : trop peu pour comparer le vôtre.")
        decks = f"{grouper(self.decks)} decks"
        if self.substitut == "paire":
            texte = (f"Comparé à {decks} de la paire {self.commandant.nom} : les deux cartes sont "
                     "dans votre deck.")
        elif self.substitut:
            texte = (f"Trop peu de decks jouent cette paire : comparé à {decks} menés par "
                     f"{self.commandant.nom} seul.")
        else:
            texte = f"Comparé à {decks} de {self.designation}."
        reserves = {"medium": " C’est peu : à lire comme une indication.",
                    "low": " C’est trop peu pour trancher : à lire comme des idées."}
        return texte + reserves.get(confiance(self.decks), "")


def grouper(nombre: int) -> str:
    """Un nombre groupé par milliers, comme dans les pages."""
    return f"{nombre:,}".replace(",", "\u202f")


def parties(nom: str | None) -> frozenset[str]:
    """Les clés du ou des commandants, quel que soit l'ordre où ils s'écrivent.

    « Unknown » est ce qu'enregistre un import qui n'a pas reconnu le commandant.
    """
    return frozenset(compacte(partie) for partie in split_commanders(nom)) - {"", "unknown"}


def meneurs(commandant: str | None, cartes: Container[str]) -> frozenset[str]:
    """Les clés des cartes qui mènent le deck.

    « Minsc & Boo, Timeless Heroes » est une seule carte, que les statistiques
    ont prise pour une paire et rangée sous « Boo, Timeless Heroes & Minsc ».
    """
    noms = split_commanders(commandant)
    for ordre in (noms, noms[::-1]):
        entier = compacte(SEPARATOR.join(ordre))
        if entier in cartes:
            return frozenset((entier,))
    return parties(commandant)


def choisir_reference(commandant: str | None, cartes: set[str],
                      connus: Mapping[frozenset[str], Commandant]) -> Reference:
    """Les decks auxquels comparer un deck dont `cartes` donne les clés.

    Près de 300 commandants n'ont de statistiques qu'en paire. Quand un deck
    n'annonce que l'un des deux et que l'autre figure dans sa liste, la paire
    est sûre. Sinon on ne devine pas.
    """
    demandes = parties(commandant)
    if not demandes:
        return Reference(sans_commandant=True)
    exact = connus.get(demandes)
    if exact and exact.decks >= DECKS_MIN:
        return Reference(exact)

    paires = [c for cles, c in connus.items()
              if len(cles) == 2 and demandes < cles and cles - demandes <= cartes]
    moities = [connus[seul] for seul in (frozenset((cle,)) for cle in demandes)
               if len(demandes) > 1 and seul in connus]
    suppleant = max((c for c in paires or moities if c.decks >= DECKS_MIN),
                    key=lambda c: (c.decks, c.nom), default=None)
    if suppleant is None:
        return Reference(exact)
    return Reference(suppleant, "paire" if paires else "moitié")


def nom_des_statistiques(commandant: str, cartes: set[str],
                         connus: Mapping[frozenset[str], Commandant]) -> str:
    """Le nom sous lequel lire les statistiques d'un deck : celui de son commandant,
    ou de la paire que sa liste complète quand elle seule a des decks."""
    reference = choisir_reference(commandant, cartes, connus)
    return reference.commandant.nom if reference.substitut == "paire" else commandant


# ── Ce que l'on sait d'un deck ────────────────────────────────────────────────

@dataclass(frozen=True)
class Stat:
    """La place d'une carte dans les decks d'un commandant."""

    decks: int                  # ceux qui la jouent
    taux: float                 # en %, corrigé du poids des préconstruits
    partout: int                # decks qui la jouent, tous commandants confondus
    noms: tuple[str, ...]       # ses écritures dans les statistiques


@dataclass(frozen=True)
class Ligne:
    nom: str                    # tel que le deck l'écrit
    quantite: int


@dataclass(frozen=True)
class Referentiel:
    """Ce qui ne change qu'avec le catalogue ou les statistiques."""

    cartes: Mapping[str, Carte]
    commandants: Mapping[frozenset[str], Commandant] = field(default_factory=dict)
    # Decks de tous les commandants dont les couleurs admettent celles d'une carte.
    potentiels: Mapping[frozenset[str], int] = field(default_factory=dict)
    recentes: frozenset[str] = frozenset()
    # Cartes dont les voisines ont été calculées : pour les autres, on ignore
    # avec quoi elles se jouent, ce n'est pas qu'elles se jouent seules.
    decrites: frozenset[str] = frozenset()
    # {nom cité par les statistiques: (clé de sa carte, decks qui la jouent, tous
    # commandants confondus)}. Calculer cinq mille clés à chaque analyse prenait
    # plus de temps que de lire les statistiques.
    citations: Mapping[str, tuple[str, int]] = field(default_factory=dict)
    # Les écritures qui diffèrent du nom officiel.
    ecritures: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    def cle(self, nom: str) -> str:
        """La clé d'une carte citée par les statistiques."""
        connue = self.citations.get(nom)
        return connue[0] if connue else compacte(nom)

    def part_partout(self, cle: str, stat: Stat | None) -> float | None:
        """Part des decks de ses couleurs qui jouent la carte, de 0 à 1."""
        carte = self.cartes.get(cle)
        if carte is None or stat is None or not stat.partout:
            return None
        return stat.partout / max(self.potentiels.get(carte.identite, 0), stat.partout)


def cle_de_liste(nom: str) -> str:
    """La clé d'une carte telle qu'un deck l'écrit, « A / B » compris."""
    return compacte(cle_inventaire(nom))


class Deck:
    """Un deck situé parmi ceux du même commandant : ce dont toutes les listes se tirent."""

    def __init__(self, cartes: Iterable[tuple[str, int]], commandant: str | None,
                 reference: Reference, referentiel: Referentiel,
                 stats: Mapping[str, Stat] | None = None,
                 voisines: Iterable[tuple[str, str, float]] = (),
                 combos: Mapping[str, list[tuple[str, bool]]] | None = None) -> None:
        self.reference = reference
        self.referentiel = referentiel
        # {carte: (l'autre carte du combo, vrai s'il ne demande rien d'autre)}.
        self.combos = combos or {}

        # Le second membre d'une paire retrouvée mène le deck, lui aussi.
        siens = meneurs(commandant, referentiel.cartes)
        self.commandants = siens | meneurs(
            reference.commandant.nom if reference.commandant else None, referentiel.cartes)
        self.stats = {cle: stat for cle, stat in (stats or {}).items()
                      if cle not in self.commandants} if reference.fiable else {}

        self.lignes: dict[str, Ligne] = {}
        self.taille = 0
        listes: set[str] = set()
        for nom, quantite in cartes:
            quantite = int(quantite or 0)
            self.taille += quantite
            cle = cle_de_liste(nom)
            if cle in self.commandants:
                listes.add(cle)
                continue
            # Une même carte citée sous ses deux écritures n'y est qu'une fois.
            deja = self.lignes.get(cle)
            self.lignes[cle] = Ligne(deja.nom if deja else nom,
                                     max(quantite, deja.quantite if deja else 0))
        # Le commandant n'est pas toujours dans la liste : il compte quand même.
        self.taille += len(siens - listes)
        self.choisies = {cle: ligne for cle, ligne in self.lignes.items()
                         if not is_basic_land(ligne.nom)}
        self.complet = est_complet(self.taille, len(self.choisies))

        self.identite = frozenset().union(*(
            carte.identite for carte in map(referentiel.cartes.get, self.commandants) if carte))
        # Ni terrains, ni cartes jouées partout : elles accompagnent tout.
        self.actives = {
            cle for cle in self.choisies if not self.est_terrain(cle)
            and (referentiel.part_partout(cle, self.stats.get(cle)) or 0) < PART_PARTOUT}
        voisines = list(voisines)
        # Les liens que l'on explique, et tous ceux que l'on connaît.
        self.liens = lier(voisines, self.actives)
        self.tous_liens = lier(voisines, self.choisies)

        self.fiches = [
            Fiche(ligne.nom, referentiel.cartes.get(cle), ligne.quantite, self.taux(cle))
            for cle, ligne in self.lignes.items()]
        self.roles = comparer_roles(
            [fiche for fiche in self.fiches if not is_basic_land(fiche.nom)],
            ((referentiel.cartes.get(cle), min(stat.decks / reference.decks, 1.0))
             for cle, stat in self.stats.items()), self.taille)

        siennes = [carte for carte in map(referentiel.cartes.get, {*self.lignes, *self.commandants})
                   if carte]
        self.portes = Counter(theme for carte in siennes for theme in carte.porte)
        self.recompenses = Counter(theme for carte in siennes for theme in carte.recompense)

    def est_terrain(self, cle: str) -> bool:
        carte = self.referentiel.cartes.get(cle)
        return carte is not None and carte.terrain

    def nom(self, cle: str) -> str:
        """Le nom officiel d'une carte, ou à défaut celui que le deck lui donne."""
        carte = self.referentiel.cartes.get(cle)
        if carte:
            return carte.face
        ligne = self.lignes.get(cle)
        return ligne.nom if ligne else self.stats[cle].noms[0]

    def citer(self, cles: list[str], sujet: str) -> list[str]:
        """Les noms de ces cartes dans une phrase sur la carte `sujet`.

        « Danitha » suffit tant qu'aucune autre n'y prétend, ni parmi elles, ni le
        sujet, ni la carte qui mène le deck. Sinon le nom est entier.
        """
        cartes = self.referentiel.cartes
        courts = [cartes[cle].usuel if cle in cartes else self.nom(cle) for cle in cles]
        pris = [cartes[cle].usuel for cle in (*self.commandants, sujet) if cle in cartes]
        noms = []
        for i, nom in enumerate(courts):
            autres = [*pris, *courts[:i], *courts[i + 1:]]
            if any(autre.startswith(nom) or nom.startswith(autre) for autre in autres):
                nom = self.nom(cles[i])
            noms.append(_citation(nom))
        return noms

    def taux(self, cle: str) -> float | None:
        """% des decks comparés qui jouent la carte ; None s'il n'y a rien à dire.

        Une carte absente des statistiques n'est jouée par aucun deck, sauf si
        le catalogue l'ignore : son nom est alors sans doute mal écrit.
        """
        if not self.stats:
            return None
        stat = self.stats.get(cle)
        if stat:
            return arrondi(stat.taux)
        return 0.0 if cle in self.referentiel.cartes else None

    def admet(self, cle: str) -> bool:
        """La carte est connue, autorisée dans le format et dans les couleurs du deck."""
        carte = self.referentiel.cartes.get(cle)
        return (carte is not None and carte.legale
                and (not self.identite or carte.identite <= self.identite))

    def interdit(self, cle: str) -> bool:
        """Le format refuse la carte. Celle qui n'est pas encore sortie n'y est pas admise
        non plus, mais n'a rien d'interdit."""
        carte = self.referentiel.cartes.get(cle)
        return (carte is not None and not carte.legale
                and cle not in self.referentiel.recentes)

    @property
    def atypique(self) -> bool:
        """La plupart des sorts sont rares chez les autres : une voie à part."""
        sorts = [cle for cle in self.choisies
                 if not self.est_terrain(cle) and cle not in self.referentiel.recentes]
        rares = sum((self.taux(cle) or 0) < TAUX_RARE for cle in sorts)
        return bool(self.stats and sorts) and rares >= PART_ATYPIQUE * len(sorts)


# ── Les raisons ───────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Raison:
    """Une raison, telle qu'elle s'explique et telle qu'elle tient sur une vignette."""

    code: str
    texte: str
    court: str
    cartes: tuple[str, ...] = ()

    def api(self) -> dict:
        return {"code": self.code, "text": self.texte, "cards": list(self.cartes)}


def pourcentage(taux: float) -> str:
    """« 68 % », « moins de 1 % » : ce que la page affiche à côté (MM.fmt.rate).

    Elle part du taux déjà arrondi : 12,46 y devient 12,5, puis 13.
    """
    taux = arrondi(taux)
    return "moins de 1 %" if taux < 1 else f"{math.floor(taux + .5)} %"


def _citation(nom: str) -> str:
    """Un nom de carte dans une phrase, dont sa virgule ne doit pas être une.

    Insécables : sur une vignette étroite, le guillemet restait seul en bout de ligne.
    """
    return f"«\u00a0{nom}\u00a0»" if "," in nom else nom


def enumerer(noms: list[str]) -> str:
    return noms[0] if len(noms) == 1 else f"{', '.join(noms[:-1])} et {noms[-1]}"


def _une_ligne(*variantes: str) -> str:
    """La première variante qui tient sur une vignette, sinon la dernière."""
    return next((v for v in variantes if len(v) <= LIGNE_MAX), variantes[-1])


def _phrase(texte: str) -> str:
    return f"{texte[0].upper()}{texte[1:].rstrip('.')}."


def _autres(nombre: int) -> str:
    return "une autre" if nombre == 1 else f"{nombre} autres"


# Ce que « liée » veut dire, partout où une phrase l'emploie en entier.
_LIEN = "elles se jouent dans le même type de decks"


def _voisines(deck: Deck, cle: str) -> tuple[list[str], int]:
    """Les cartes du deck liées à celle-ci, telles qu'une phrase les cite, et leur nombre."""
    liees = deck.liens.get(cle, [])
    return deck.citer(liees[:3], cle), len(liees)


def _popularite(deck: Deck, taux: float) -> Raison:
    lui = deck.reference.designation
    court = (f"Parmi les cartes les plus jouées avec {lui}." if taux >= 50
             else f"Courante avec {lui}." if taux >= TAUX_FREQUENT
             else f"Jouée par une partie des decks de {lui}." if taux >= TAUX_RARE
             else f"Un choix peu répandu avec {lui}.")
    return Raison("popularity", f"Présente dans {pourcentage(taux)} des decks de {lui}.", court)


def _theme(deck: Deck, cle: str, carte: Carte) -> Raison | None:
    """Ce que la carte partage avec le deck, quand cela fait nombre."""
    dedans = cle in deck.lignes
    options = []
    for theme in carte.recompense:
        nombre = deck.portes[theme] - (dedans and theme in carte.porte)
        if nombre >= THEME_PORTE:
            options.append((True, nombre, theme))
    for theme in carte.porte:
        nombre = deck.recompenses[theme] - (dedans and theme in carte.recompense)
        if nombre >= THEME_RECOMPENSE:
            options.append((False, nombre, theme))
    if not options:
        return None
    recompense, nombre, theme = max(options)
    phrase = phrase_theme(theme, nombre, recompense)
    return Raison("theme", phrase, phrase)


# ── Les ajouts ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Proposition:
    cle: str
    note: float
    stat: Stat
    lift: float | None
    manques: tuple[str, ...]


def proposer(deck: Deck) -> list[Proposition]:
    """Les cartes que le deck pourrait jouer, de la mieux à la moins bien placée."""
    referentiel = deck.referentiel
    propositions = []
    for cle, stat in deck.stats.items():
        if (stat.taux < TAUX_MIN or cle in deck.lignes or not deck.admet(cle)
                or (stat.decks < 2 and arrondi(stat.taux) < TAUX_FREQUENT)):
            continue
        carte = referentiel.cartes[cle]
        # Le compte général n'est refait que de loin en loin : une carte neuve y
        # paraît absente, et passerait pour une signature.
        specifique = None if cle in referentiel.recentes else lift(
            stat.taux, stat.partout, referentiel.potentiels.get(carte.identite, 0),
            deck.reference.decks)
        # Un terrain a pour voisines d'autres terrains : sans eux il paraîtrait
        # toujours isolé, et les bases de mana quitteraient la tête de liste.
        voisines = len((deck.tous_liens if carte.terrain else deck.liens).get(cle, ()))
        manques = tuple(sorted(
            (role for role in ROLES_DU_BESOIN if role in carte.roles and deck.roles[role].manque),
            key=lambda role: deck.roles[role].z))
        note = score({
            "popularite": stat.taux / 100,
            "synergie": (synergie(voisines) if deck.actives and (
                voisines or cle in referentiel.decrites) else None),
            "specificite": specificite(specifique),
            "besoin": besoin(deck.roles[role] for role in manques),
        })
        propositions.append(Proposition(cle, note, stat, specifique, manques))
    return sorted(propositions, key=lambda p: (-p.note, -p.stat.taux, p.cle))


def retenir(propositions: list[Proposition],
            siennes: Container[str] = frozenset()) -> list[Proposition]:
    """Les mieux placées, sans jamais écarter une carte fréquente ni une des `siennes`.

    `siennes` : les clés des cartes que le joueur possède, ou suppose posséder.
    La page les filtre à part, et « Disponibles » en taisait deux sur trois.
    """
    def palier(proposition: Proposition) -> int:
        taux = arrondi(proposition.stat.taux)
        return (taux < TAUX_FREQUENT) + (taux < TAUX_NOTABLE)

    places = max(AJOUTS_MAX, sum(not palier(p) for p in propositions))
    gardees = {p.cle for p in sorted(propositions, key=palier)[:places]}
    return [p for p in propositions if p.cle in gardees or p.cle in siennes]


def raisons_d_ajout(deck: Deck, proposition: Proposition) -> list[Raison]:
    """Pourquoi cette carte, de la raison la plus propre au deck à la plus générale."""
    cle, stat, lui = proposition.cle, proposition.stat, deck.reference.designation
    raisons = []
    if proposition.manques:
        cle_role = proposition.manques[0]
        role = deck.roles[cle_role]
        autres = f"{'à taille égale, ' if role.a_proportion else ''}les autres decks de {lui}"
        raisons.append(Raison(
            "need",
            f"Votre deck {'compte' if role.deck else 'ne compte'} {denombrer(cle_role, role.deck)}"
            f" ; {autres} en comptent {environ(role.reference)}.",
            f"{ROLES[cle_role]} : votre deck en a moins que les autres."))

    citees, nombre = _voisines(deck, cle)
    if nombre >= 2:
        liees = (f"{enumerer(citees)}, déjà dans votre deck" if nombre <= 3 else
                 f"{citees[0]}, {citees[1]} et {nombre - 2} autres cartes de votre deck")
        raisons.append(Raison(
            "partners", f"Liée à {liees} : {_LIEN}.",
            _une_ligne(f"Liée à {citees[0]} et {_autres(nombre - 1)} de vos cartes.",
                       f"Liée à {nombre} cartes de votre deck."),
            tuple(map(deck.nom, deck.liens[cle][:CARTES_CITEES]))))

    theme = _theme(deck, cle, deck.referentiel.cartes[cle])
    if theme:
        raisons.append(theme)

    if proposition.lift and proposition.lift >= 3:
        fois = "Beaucoup" if proposition.lift > 20 else f"{proposition.lift:.0f} fois"
        raisons.append(Raison(
            "signature",
            f"{fois} plus jouée avec {lui} que dans l’ensemble des decks de ses couleurs.",
            f"{fois} plus jouée avec {lui} qu’ailleurs."))
    if cle in deck.referentiel.recentes:
        raisons.append(Raison(
            "recent", "Carte récente : sa place parmi les autres peut encore bouger.",
            f"Carte récente, déjà jouée avec {lui}."))
    raisons.append(_popularite(deck, stat.taux))
    return raisons


def ajouts(deck: Deck, propositions: list[Proposition]) -> list[dict]:
    """Les cartes à ajouter, telles que l'API les rend."""
    lignes = []
    for proposition in propositions:
        cle, stat = proposition.cle, proposition.stat
        carte = deck.referentiel.cartes[cle]
        recente = cle in deck.referentiel.recentes
        partout = None if recente else deck.referentiel.part_partout(cle, stat)
        raisons = raisons_d_ajout(deck, proposition)
        lignes.append({
            "card_name": carte.nom,
            "inclusion_rate": arrondi(stat.taux),
            "decks": stat.decks,
            "overall_rate": None if partout is None else arrondi(100 * partout),
            "fit": adequation(proposition.note),
            "roles": [role for role in ROLES if role in carte.roles],
            "land": carte.terrain,
            "recent": recente,
            "reason": raisons[0].court,
            "reasons": [raison.api() for raison in raisons],
        })
    return lignes


# ── Les retraits ──────────────────────────────────────────────────────────────

VERDICTS = ("candidate", "uncertain", "keep")


def retraits(deck: Deck) -> list[dict]:
    """Toutes les cartes du deck, de la plus facile à retirer à la plus solide.

    Commandants et terrains de base mis à part. Sans deck auquel comparer, il
    n'y a pas d'ordre à proposer, et la liste est vide.
    """
    if not deck.stats:
        return []
    # Rien n'est de trop dans une liste en chantier.
    exces = _exces(deck) if deck.complet else {}
    # Elle ne se juge pas carte par carte, pas plus qu'un deck qui suit sa propre
    # voie ou que l'on compare à trop peu d'autres.
    jugeable = deck.complet and not deck.atypique and deck.reference.decks >= DECKS_MOYEN

    lignes = []
    for cle, ligne in deck.choisies.items():
        carte = deck.referentiel.cartes.get(cle)
        stat = deck.stats.get(cle)
        taux = stat.taux if stat else 0.0
        contre = _raisons_de_retirer(deck, cle, carte, exces)
        pour = _raisons_de_garder(deck, cle, carte)
        solidite = tenue(taux, deck.reference.decks, len(deck.liens.get(cle, ())))
        if deck.interdit(cle):
            # Une règle du format, et non un indice : elle passe avant les autres.
            verdict, solidite = "candidate", -math.inf
        # Un combo qui demande autre chose se signale, sans suffire à la retenir.
        elif solidite >= TENUE_SOLIDE or any(complet for _, complet in deck.combos.get(cle, ())):
            verdict = "keep"
        elif (jugeable and contre and not pour and taux < TAUX_RARE and carte is not None
              and cle not in deck.referentiel.recentes):
            verdict = "candidate"
        else:
            verdict = "uncertain"
        place = _place(deck, cle, carte, verdict)
        resume = _resume(verdict, place, contre, pour)
        # Être récente ne plaide pas contre une carte, et un taux honorable
        # plaide pour celle que tout le reste retient.
        if place.code == "recent":
            pour.insert(0, place)
        elif place.code == "popularity" and verdict == "keep":
            pour.append(place)
        else:
            contre.insert(0, place)
        lignes.append((VERDICTS.index(verdict), solidite, ligne.nom, {
            "card_name": ligne.nom,
            "quantity": ligne.quantite,
            "inclusion_rate": deck.taux(cle),
            "decks": stat.decks if stat else 0,
            "in_stats": stat is not None,
            "roles": [role for role in ROLES if carte and role in carte.roles],
            "land": deck.est_terrain(cle),
            "recent": cle in deck.referentiel.recentes,
            "verdict": verdict,
            "reason": resume,
            "reasons": [raison.api() for raison in contre],
            "keep_reasons": [raison.api() for raison in pour],
        }))
    return [ligne for *_, ligne in sorted(lignes, key=lambda x: x[:3])]


def _exces(deck: Deck) -> dict[str, Raison]:
    """Ce dont le deck a plus que les autres, hors rôles : terrains, cartes chères."""
    exces = {}
    moyen = cout_moyen(deck.fiches)
    repere = repere_terrains(moyen, deck.taille)
    terrains = sum(ligne.quantite for cle, ligne in deck.lignes.items() if deck.est_terrain(cle))
    if repere and terrains > repere[1]:
        exces["terrains"] = Raison(
            "surplus", f"Votre deck compte déjà {terrains} terrains, quand la plupart en jouent de "
                       f"{repere[0]} à {repere[1]}.",
            f"votre deck compte déjà {terrains} terrains")
    reference = deck.reference.commandant.cout_moyen
    if moyen is not None and reference is not None and moyen - reference >= ECART_COUT:
        exces["cout"] = Raison(
            "curve", "Coûte cher, quand vos sorts coûtent déjà plus que ceux des autres decks de "
                     f"{deck.reference.designation}.",
            "vos sorts coûtent déjà cher")
    return exces


def _place(deck: Deck, cle: str, carte: Carte | None, verdict: str) -> Raison:
    """La place de la carte chez les autres, première chose à dire d'elle."""
    lui = deck.reference.designation
    stat = deck.stats.get(cle)
    if carte is None and stat is None:
        return Raison("unknown", "Le catalogue ne connaît pas cette carte : vérifiez son nom.",
                      "Nom inconnu du catalogue, à vérifier.")
    if deck.interdit(cle):
        phrase = "Cette carte n’est pas autorisée en Commander."
        return Raison("banned", phrase, phrase)
    if cle in deck.referentiel.recentes and (stat is None or stat.taux < TAUX_RARE):
        phrase = "Carte récente : trop peu de decks pour juger."
        return Raison("recent", phrase, phrase)
    if stat is None:
        return Raison("never", f"Aucun des {grouper(deck.reference.decks)} decks publics de {lui} "
                               "ne la joue. C’est peut-être votre choix.",
                      "Absente des decks comparés")
    if stat.taux < TAUX_RARE:
        return Raison("rare", f"Présente dans {pourcentage(stat.taux)} des decks de {lui}. "
                              "Peu jouée ne veut pas dire mauvaise.",
                      f"Peu jouée avec {lui}")
    courante = _popularite(deck, stat.taux)
    return courante if verdict == "keep" else replace(
        courante, texte=f"Présente dans {pourcentage(stat.taux)} seulement des decks de {lui}.")


def _raisons_de_retirer(deck: Deck, cle: str, carte: Carte | None,
                        exces: dict[str, Raison]) -> list[Raison]:
    if carte is None:
        return []
    raisons = []
    en_trop = max((role for role in ROLES_DU_BESOIN
                   if role in carte.roles and deck.roles[role].surplus),
                  key=lambda role: deck.roles[role].z, default=None)
    if en_trop:
        role = deck.roles[en_trop]
        compte = denombrer(en_trop, role.deck)
        # Les autres cartes du deck qui tiennent ce rôle, des plus jouées aux
        # moins jouées : ce qui resterait sans elle.
        autres = sorted((autre for autre in deck.choisies if autre != cle and (
                         fiche := deck.referentiel.cartes.get(autre)) and en_trop in fiche.roles),
                        key=lambda autre: (-(deck.taux(autre) or 0), autre))
        taille = " à taille égale" if role.a_proportion else ""
        raisons.append(Raison(
            "surplus",
            f"Votre deck compte déjà {compte}, contre {environ(role.reference)} ailleurs{taille}.",
            f"votre deck compte déjà {compte}", tuple(map(deck.nom, autres))))
    if carte.terrain and "terrains" in exces:
        raisons.append(exces["terrains"])
    if carte.sort and carte.cout >= COUT_ELEVE and "cout" in exces:
        raisons.append(exces["cout"])
    # Une carte jouée partout a pour voisines d'autres cartes jouées partout :
    # dire qu'elle ne va avec rien serait faux. Celle dont les voisines n'ont
    # pas été calculées ne se juge pas non plus, ni celle qu'un combo rattache
    # à une autre carte du deck.
    if (not carte.terrain and cle not in deck.tous_liens and cle not in deck.combos
            and cle in deck.referentiel.decrites
            and len(deck.actives) >= THEME_PORTE and (deck.taux(cle) or 0) < TAUX_FREQUENT):
        raisons.append(Raison(
            "isolated", "Les cartes qui lui sont le plus liées ne sont pas dans votre deck.",
            "sans lien fort avec le reste du deck"))
    return raisons


def _raisons_de_garder(deck: Deck, cle: str, carte: Carte | None) -> list[Raison]:
    raisons = []
    if cle in deck.combos:
        # Un combo qui ne demande rien d'autre passe devant une possibilité.
        autres = sorted(deck.combos[cle], key=lambda combo: not combo[1])
        noms = tuple(nom for nom, _ in autres)
        verbe = "Forme" if autres[0][1] else "Peut former"
        autre = _citation(noms[0])
        phrase = f"{verbe} un combo avec {autre}, aussi dans votre deck."
        raisons.append(Raison("combo", phrase, _une_ligne(
            phrase, f"{verbe} un combo avec {autre}.",
            f"{verbe} un combo avec une autre carte de votre deck."), noms))

    citees, nombre = _voisines(deck, cle)
    if nombre >= 2:
        liees = (enumerer(citees) if nombre <= 3
                 else f"{citees[0]}, {citees[1]} et {nombre - 2} autres")
        raisons.append(Raison(
            "partners", f"Liée à {liees} : {_LIEN}. À garder si c’est votre plan.",
            _une_ligne(f"liée à {citees[0]} et {_autres(nombre - 1)} de vos cartes",
                       f"liée à {nombre} cartes de votre deck"),
            tuple(map(deck.nom, deck.liens[cle][:CARTES_CITEES]))))
    if carte is None:
        return raisons
    theme = _theme(deck, cle, carte)
    if theme:
        raisons.append(theme)
    manques = [role for role in ROLES_DU_BESOIN if role in carte.roles and deck.roles[role].manque]
    if manques:
        role = min(manques, key=lambda r: deck.roles[r].z)
        phrase = f"{ROLES[role]} : votre deck en a déjà moins que les autres."
        raisons.append(Raison("need", phrase, phrase))
    return raisons


def _resume(verdict: str, place: Raison, contre: list[Raison], pour: list[Raison]) -> str:
    """La ligne de la vignette : ce qui a décidé, et la nuance qui l'accompagne."""
    if verdict == "keep":
        return _phrase(pour[0].court if pour else place.court)
    if place.code in ("unknown", "banned", "recent"):
        return place.court
    if verdict == "candidate":
        return _une_ligne(f"{place.court}, et {contre[0].court}.",
                          f"Peu jouée, et {contre[0].court}.", f"{place.court}.")
    if pour and pour[0].code == "partners":
        return _une_ligne(f"{place.court.rstrip('.')}, mais {pour[0].court}.",
                          f"Peu jouée, mais {pour[0].court}.", _phrase(pour[0].court))
    if pour:
        return _phrase(pour[0].court)
    return place.court if place.code == "popularity" else f"{place.court} : peut-être votre choix."


# ── Lecture ───────────────────────────────────────────────────────────────────

_CARTES_SQL = text("""
    SELECT id, name, type_line, mana_value, mana_cost, oracle_text, color_identity, legal_commander
    FROM scryfall_cards
    -- Cartes d'art (« Card // Card ») : hors du projet.
    WHERE type_line NOT LIKE 'Card%'
    ORDER BY id
""")
_TAGS_SQL = text("SELECT card_id, tag_name FROM scryfall_card_tags")
_COMMANDANTS_SQL = text("SELECT commander, decks, avg_mana_value FROM deck_stat_commander_curve")
_CITATIONS_SQL = text("SELECT card_name, decks_count FROM deck_stat_global")
_STATS_SQL = text("""
    SELECT card_name, decks_with_card, total_decks, inclusion_rate
    FROM deck_stat_commander
    WHERE commander = :commandant
""")
# Une carte cite ses vingt plus proches, du deck ou non : ne lire que les lignes
# qui touchent le deck divise le transfert par six.
_VOISINES_SQL = text("""
    SELECT card_name, neighbor, similarity FROM card_neighbors
    WHERE card_name IN :noms AND (neighbor IN :deck OR card_name IN :deck)
""").bindparams(bindparam("noms", expanding=True), bindparam("deck", expanding=True))


def _lire_referentiel(session) -> Referentiel:
    tags: dict[int, list[str]] = defaultdict(list)
    for ligne in session.execute(_TAGS_SQL):
        tags[ligne.card_id].append(ligne.tag_name)

    cartes: dict[str, Carte] = {}
    lignes = session.execute(_CARTES_SQL).fetchall()
    # Un jeton porte parfois le nom d'une carte : la carte jouable d'abord.
    lignes.sort(key=lambda r: (not r.legal_commander, "Token" in (r.type_line or "")))
    for r in lignes:
        cle = compacte(r.name)
        if cle and cle not in cartes:
            cartes[cle] = decrire(
                nom=r.name, type_line=r.type_line, cout=r.mana_value, mana=r.mana_cost,
                texte=r.oracle_text, identite=r.color_identity, tags=tags.get(r.id, ()),
                legale=r.legal_commander)

    commandants: dict[frozenset[str], Commandant] = {}
    for r in session.execute(_COMMANDANTS_SQL):
        cles = parties(r.commander)
        connu = Commandant(r.commander, int(r.decks or 0),
                           None if r.avg_mana_value is None else float(r.avg_mana_value),
                           paire=len(meneurs(r.commander, cartes)) > 1)
        # Un nom écrit de deux façons : la plus jouée est la bonne.
        if cles and (cles not in commandants or commandants[cles].decks < connu.decks):
            commandants[cles] = connu

    citations = {r.card_name: (compacte(r.card_name), int(r.decks_count or 0))
                 for r in session.execute(_CITATIONS_SQL)}
    ecritures: dict[str, tuple[str, ...]] = {}
    for nom, (cle, _) in citations.items():
        if cle in cartes and nom != cartes[cle].face:
            ecritures[cle] = (*ecritures.get(cle, ()), nom)

    par_identite = nouveautes._decks_par_identite(session)
    return Referentiel(
        cartes=cartes, commandants=commandants, citations=citations, ecritures=ecritures,
        potentiels={identite: nouveautes.decks_potentiels(par_identite, set(identite))
                    for identite in {carte.identite for carte in cartes.values()}},
        recentes=frozenset(nouveautes._cartes_recentes(session)),
        decrites=frozenset(compacte(r.card_name) for r in session.execute(
            text("SELECT DISTINCT card_name FROM card_neighbors"))))


_verrou = threading.Lock()


def referentiel(session) -> Referentiel:
    """Le catalogue et les statistiques générales, relus une fois par jour.

    Sous verrou : une page ouverte pendant la toute première lecture l'attend,
    au lieu de la refaire de son côté.
    """
    with _verrou:
        return nouveautes._du_jour(session, "recommandations", _lire_referentiel)


def precharger(*autres: Callable[[], object]) -> None:
    """Lit le référentiel dès le démarrage, sans le retarder, puis ceux des `autres` pages.

    La première page ouverte payait sinon sa lecture : une à deux secondes, bien
    plus sur une base froide. Dans un seul fil à part, l'une après l'autre, et un
    échec est sans suite : la page ferait alors la lecture elle-même.
    """
    def lire() -> None:
        with SessionLocal() as session:
            referentiel(session)

    def tout_lire() -> None:
        for lecture in (lire, *autres):
            try:
                lecture()
            except Exception:
                log.warning("Référentiel non préchargé", exc_info=True)

    threading.Thread(target=tout_lire, name="recommandations", daemon=True).start()


def _lire_stats(session, base: Referentiel, commandant: str) -> tuple[dict[str, Stat], int]:
    """Les cartes que jouent les decks d'un commandant, hors terrains de base, et leur nombre."""
    stats: dict[str, Stat] = {}
    total = 0
    for nom, decks, sur, taux in session.execute(_STATS_SQL, {"commandant": commandant}):
        total = max(total, int(sur or 0))
        if is_basic_land(nom):
            continue
        cle, partout = base.citations.get(nom) or (compacte(nom), 0)
        decks = int(decks or 0)
        stat = Stat(decks, float(taux or 0), max(partout, decks), (nom,))
        deja = stats.get(cle)
        if deja:
            # Une carte écrite de deux façons : la plus jouée fait foi, comme sur
            # l'accueil, qui doit annoncer le même nombre de cartes.
            stat = replace(max(deja, stat, key=lambda s: s.taux), noms=(*deja.noms, nom))
        stats[cle] = stat
    return stats, total


def _lire_voisines(session, base: Referentiel, stats: Mapping[str, Stat],
                   cles: set[str]) -> list[tuple[str, str, float]]:
    """Les liens entre les cartes du deck et celles qu'il pourrait jouer.

    La table porte l'écriture des statistiques, pas le nom officiel : demander
    « Summon: Fenrir » ne rendait rien.
    """
    deck: set[str] = set()
    for cle in cles:
        deck.update(base.ecritures.get(cle, ()))
        deck.update(stats[cle].noms if cle in stats else ())
        if cle in base.cartes:
            deck.add(base.cartes[cle].face)
    if not deck:
        return []
    candidates = {nom for stat in stats.values() if stat.taux >= TAUX_MIN for nom in stat.noms}
    return [(base.cle(nom), base.cle(voisine), float(force))
            for nom, voisine, force in session.execute(_VOISINES_SQL, {
                "noms": sorted(deck | candidates), "deck": sorted(deck)})]


def _lire_combos(session, user_id: int, deck_id: str) -> dict[str, list[tuple[str, bool]]]:
    """{carte: (l'autre carte, vrai si le combo ne demande rien d'autre)}."""
    trouves = deck_combos(session, user_id, deck_id)[deck_id]
    combos: dict[str, list[tuple[str, bool]]] = defaultdict(list)
    for complet, cle in ((True, "detected"), (False, "potential")):
        for combo in trouves[cle]:
            a, b = combo["cards"]
            combos[cle_de_liste(a)].append((b, complet))
            combos[cle_de_liste(b)].append((a, complet))
    return combos


def situer(session, commandant: str | None, cartes: list[tuple[str, int]],
           combos: Mapping[str, list[tuple[str, bool]]] | None = None) -> Deck:
    """Un deck, parmi ceux auxquels il se compare."""
    base = referentiel(session)
    reference = choisir_reference(commandant, {cle_de_liste(nom) for nom, _ in cartes},
                                  base.commandants)
    stats: dict[str, Stat] = {}
    voisines: list[tuple[str, str, float]] = []
    if reference.fiable:
        stats, total = _lire_stats(session, base, reference.commandant.nom)
        # Les deux tables ne sont pas toujours refaites ensemble : le nombre de
        # decks annoncé est celui dont les taux sont tirés.
        reference = replace(reference, commandant=replace(reference.commandant, decks=total))
        voisines = _lire_voisines(session, base, stats, {
            cle_de_liste(nom) for nom, _ in cartes if not is_basic_land(nom)})
    return Deck(cartes, commandant, reference, base, stats, voisines, combos)


def lire_deck(session, user_id: int, deck_id: str) -> tuple | None:
    """(deck, ses cartes) s'il appartient au compte, sinon None."""
    deck = session.execute(text("""
        SELECT deck_id, name, commander FROM user_moxfield_decks
        WHERE user_id = :uid AND deck_id = :did
    """), {"uid": user_id, "did": deck_id}).fetchone()
    if deck is None:
        return None
    return deck, [(r.card_name, r.quantity) for r in session.execute(text("""
        SELECT card_name, quantity FROM user_deck_cards
        WHERE user_id = :uid AND deck_id = :did ORDER BY card_name
    """), {"uid": user_id, "did": deck_id})]


def analyser(session, user_id: int, deck_id: str) -> tuple | None:
    """(deck, sa place parmi les autres) s'il appartient au compte, sinon None."""
    lu = lire_deck(session, user_id, deck_id)
    if lu is None:
        return None
    ligne, cartes = lu
    return ligne, situer(session, ligne.commander, cartes, _lire_combos(session, user_id, deck_id))


def recommander(session, user_id: int, deck_id: str) -> dict | None:
    """L'analyse complète d'un deck du compte, ou None s'il n'est pas à lui."""
    lu = analyser(session, user_id, deck_id)
    if lu is None:
        return None
    ligne, deck = lu
    propositions = proposer(deck)
    connues = deck.referentiel.cartes

    inventaire = Inventaire.charger(session, user_id)
    siennes = {p.cle for p in propositions
               if inventaire.faits(connues[p.cle].nom).statut not in (ABSENTE, INCONNUE)}
    a_ajouter = inventaire.completer(
        ajouts(deck, retenir(propositions, siennes)), deck_id=deck_id)
    for carte in a_ajouter:
        if carte["free"]:
            libres = ("un exemplaire libre" if carte["free"] == 1
                      else f"{carte['free']} exemplaires libres")
            carte["reasons"].append(
                {"code": "available", "text": f"Vous en avez {libres}.", "cards": []})

    diagnostic = diagnostiquer(
        deck.fiches, deck.roles,
        absentes=[Fiche(connues[p.cle].nom, connues[p.cle], taux=arrondi(p.stat.taux))
                  for p in propositions] if deck.stats else None,
        cartes=deck.taille, identite=deck.identite, decks=deck.reference.decks,
        cout_reference=deck.reference.commandant.cout_moyen if deck.stats else None,
        designation=deck.reference.designation, sans_commandant=not deck.commandants,
        atypique=deck.atypique)
    return {
        "deck": {
            "deck_id": ligne.deck_id,
            "name": ligne.name or ligne.commander or "Deck sans nom",
            "commander": ligne.commander if parties(ligne.commander) else None,
        },
        "reference": {
            "commander": deck.reference.commandant.nom if deck.reference.fiable else None,
            "substitute": bool(deck.reference.substitut),
            "decks": deck.reference.decks,
            "confidence": confiance(deck.reference.decks),
            "text": deck.reference.texte,
        },
        "collection_known": inventaire.renseignee,
        "additions": a_ajouter,
        "cuts": inventaire.completer(retraits(deck), deck_id=deck_id),
        "roles": ROLES,
        "diagnostic": diagnostic,
    }
