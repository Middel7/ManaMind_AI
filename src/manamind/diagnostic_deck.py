"""diagnostic_deck.py — Ce que joue un deck, face à ceux du même commandant.

Le compte de chaque rôle, les terrains, les sources de chaque couleur, et ce à quoi
ils se comparent. La moyenne des autres decks situe, elle ne prescrit pas : un écart
est peut-être un choix, et rien ici n'en fait une faute.

Les rôles se comparent aux decks du même commandant. Le nombre de terrains et les
sources de chaque couleur se situent sur des repères généraux, relevés sur des decks
complets de tous les commandants : les statistiques par commandant ne disent pas
combien de terrains de base joue un deck.

Rien ne lit la base : recommandations.py apporte les cartes et les taux.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

from manamind.roles_deck import COULEURS, ROLES, TOUTES, Carte, is_basic_land

# ── Réglages ──────────────────────────────────────────────────────────────────

# Un écart compte à partir d'un écart-type, et de deux cartes : en dessous, il ne
# dit rien du deck.
ECART_Z, ECART_CARTES = 1.0, 2.0
# La dispersion réelle des decks vaut une fois et demie celle qu'annoncent les
# taux de leurs cartes prises une à une : les joueurs les choisissent ensemble.
DISPERSION = 1.5
ECART_COUT = 0.4

# Cartes absentes proposées pour un rôle.
ABSENTES_MAX = 30

# Sous ce nombre de cartes hors terrains de base, une liste est en chantier.
CARTES_MIN = 60
FORMAT = 100
# Les sorts d'une liste de cent cartes, commandant à part : de 62 à 66 chez huit
# commandants sur dix.
SORTS = 64
# Les repères valent pour un deck de cent cartes, à quelques-unes près.
TAILLE_COMPARABLE = (95, 110)

# Decks nécessaires pour dire quoi que ce soit, et pour l'affirmer.
DECKS_MIN, DECKS_MOYEN, DECKS_BON = 5, 20, 100

# Terrains de 14 647 decks complets, du 10e au 90e centile, selon le coût moyen
# des sorts : (coût inférieur à, de, à).
REPERES_TERRAINS = (
    (2.0, 25, 35), (2.5, 26, 37), (3.0, 30, 38), (3.5, 32, 38), (4.0, 32, 40),
    (math.inf, 32, 39),
)
# Sources d'une couleur dans les decks complets de plusieurs couleurs, selon sa
# part des symboles de mana : (part inférieure à, 10e centile, médiane).
REPERES_SOURCES = (
    (10, 8, 22), (20, 17, 23), (30, 19, 25), (40, 20, 25), (50, 21, 26), (60, 22, 27),
    (80, 23, 28), (math.inf, 24, 29),
)
# Une couleur d'appoint se contente de quelques sources : elle ne se signale pas.
PART_MIN = 10


# ── Mots et nombres ───────────────────────────────────────────────────────────

_ROND = {10: "une dizaine", 12: "une douzaine", 15: "une quinzaine", 20: "une vingtaine",
         30: "une trentaine"}


def environ(nombre: float) -> str:
    """Une moyenne, sans la précision qu'elle n'a pas : « une dizaine », « 4 environ »."""
    rond = round(nombre)
    return _ROND.get(rond) or f"{rond} environ"


def pluriel(nombre: int, singulier: str, plusieurs: str | None = None) -> str:
    return f"{nombre} {(plusieurs or f'{singulier}s') if nombre > 1 else singulier}"


# ── Les rôles ─────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Fiche:
    """Une carte, telle que le diagnostic la compte et la montre."""

    nom: str
    carte: Carte | None = None      # None : inconnue du catalogue
    quantite: int = 0
    taux: float | None = None       # % des decks comparés qui la jouent

    def tient(self, role: str) -> bool:
        return self.carte is not None and role in self.carte.roles


@dataclass(frozen=True)
class Role:
    """Le compte d'un rôle dans un deck, face à celui des decks comparés."""

    deck: int
    reference: float | None = None
    variance: float = 0.0
    # Une liste en chantier n'a rien de trop : elle a commencé par là.
    en_chantier: bool = False
    # La référence est celle d'un deck de cette taille, et non de cent cartes.
    a_proportion: bool = False

    @property
    def ecart(self) -> float:
        return 0.0 if self.reference is None else self.deck - self.reference

    @property
    def z(self) -> float:
        return self.ecart / (DISPERSION * math.sqrt(self.variance) + .5)

    @property
    def notable(self) -> bool:
        return (abs(self.z) >= ECART_Z and abs(self.ecart) >= ECART_CARTES
                and not (self.en_chantier and self.ecart > 0))

    @property
    def manque(self) -> bool:
        return self.notable and self.ecart < 0

    @property
    def surplus(self) -> bool:
        return self.notable and self.ecart > 0


def est_complet(cartes: int, choisies: int) -> bool:
    """Le deck est assez fourni pour être jugé, et non en chantier.

    `cartes` : sa taille, commandants compris ; `choisies` : ses cartes hors
    commandants et terrains de base.
    """
    return cartes >= FORMAT or choisies >= CARTES_MIN


def _est_sort(carte: Carte | None) -> bool:
    """Une carte inconnue du catalogue passe pour un sort : c'est le plus fréquent."""
    return carte is None or not carte.terrain


def est_a_proportion(cartes: int) -> bool:
    """Un deck de cette taille est trop loin de cent cartes pour s'y comparer."""
    return not TAILLE_COMPARABLE[0] <= cartes <= TAILLE_COMPARABLE[1]


def echelle(deck: list[Fiche], ailleurs: Iterable[tuple[Carte | None, float]],
            cartes: int = FORMAT) -> float | None:
    """Ce qui ramène une moyenne des decks comparés à la taille de celui-ci.

    Une liste publique sur cinq dépasse les cent cartes : la moyenne est ramenée
    aux sorts d'un deck de cent, ce qui la place à 3 % près de celle des listes de
    cette taille, contre 7 % quand elle suivait le nombre de cartes du deck. Jamais
    agrandie : un commandant de terrains joue moins de sorts que les autres, et ses
    moyennes en gonflaient d'un cinquième. Un deck en chantier, ou bien plus grand,
    se compare à proportion de ses sorts, sans quoi toute liste courte paraîtrait
    manquer de tout. None s'il n'y a rien à comparer.
    """
    total = sum(part for carte, part in ailleurs if _est_sort(carte))
    sorts = (sum(_est_sort(fiche.carte) for fiche in deck) if est_a_proportion(cartes)
             else min(SORTS, total))
    return sorts / total if deck and total else None


def comparer_roles(deck: list[Fiche], ailleurs: Iterable[tuple[Carte | None, float]],
                   cartes: int = FORMAT) -> dict[str, Role]:
    """Le compte de chaque rôle, et ce qu'il est en moyenne ailleurs, à taille égale.

    `ailleurs` donne les cartes des decks comparés et la part, de 0 à 1, de ceux
    qui les jouent. Des deux côtés, commandants et terrains de base sont laissés
    à part. `cartes` : la taille du deck, commandants et terrains de base compris.
    """
    ailleurs = list(ailleurs)
    sommes = dict.fromkeys(ROLES, 0.0)
    variances = dict.fromkeys(ROLES, 0.0)
    for carte, part in ailleurs:
        for role in carte.roles if carte else ():
            sommes[role] += part
            variances[role] += part * (1 - part)
    rapport = echelle(deck, ailleurs, cartes)
    en_chantier = not est_complet(cartes, len(deck))
    return {
        role: Role(
            deck=sum(fiche.tient(role) for fiche in deck),
            reference=None if rapport is None else sommes[role] * rapport,
            variance=variances[role], en_chantier=en_chantier,
            a_proportion=est_a_proportion(cartes))
        for role in ROLES
    }


# ── Le mana ───────────────────────────────────────────────────────────────────

def cout_moyen(deck: Iterable[Fiche]) -> float | None:
    """Coût moyen des sorts, chaque exemplaire comptant pour un."""
    somme = exemplaires = 0
    for fiche in deck:
        if fiche.carte and fiche.carte.sort:
            somme += fiche.carte.cout * fiche.quantite
            exemplaires += fiche.quantite
    return somme / exemplaires if exemplaires else None


def _repere(table: tuple, valeur: float) -> tuple[int, int]:
    return next((a, b) for seuil, a, b in table if valeur < seuil)


def repere_terrains(moyen: float | None, cartes: int) -> tuple[int, int] | None:
    """De combien à combien de terrains jouent les decks complets de ce coût moyen."""
    if moyen is None or est_a_proportion(cartes):
        return None
    return _repere(REPERES_TERRAINS, moyen)


def couleurs(deck: list[Fiche], identite: Iterable[str], comparable: bool) -> list[dict]:
    """Pour chaque couleur, ses sources, et celles des decks qui en demandent autant.

    Une source polyvalente compte pour chaque couleur du commandant : c'est la
    règle sous laquelle les repères ont été relevés.
    """
    demande = dict.fromkeys(COULEURS, 0)
    offre = dict.fromkeys(COULEURS, 0)
    for fiche in deck:
        if fiche.carte is None:
            continue
        for couleur in fiche.carte.symboles:
            demande[couleur] += fiche.quantite
        for couleur in COULEURS:
            if couleur in fiche.carte.sources or TOUTES in fiche.carte.sources:
                offre[couleur] += fiche.quantite
    total = sum(demande.values())
    # Sans commandant, les couleurs du deck sont celles qu'il demande.
    visees = set(identite) or {c for c in COULEURS if demande[c]}
    comparable = comparable and len(visees) > 1 and total > 0

    lignes = []
    for couleur in (c for c in COULEURS if c in visees):
        part = 100 * demande[couleur] / total if total else 0.0
        bas, habituel = _repere(REPERES_SOURCES, part) if comparable else (None, None)
        lignes.append({
            "color": couleur,
            "sources": offre[couleur],
            "low": bas,
            "typical": habituel,
            "notable": bool(comparable and part >= PART_MIN and offre[couleur] < bas),
        })
    return lignes


# ── Le diagnostic ─────────────────────────────────────────────────────────────

def _texte_taille(cartes: int, sans_commandant: bool) -> str | None:
    """Ce qui manque ou dépasse, None quand le deck a la taille du format."""
    if not cartes or cartes == FORMAT:
        return None
    sujet = "Ce deck" if sans_commandant else "Commandant compris, ce deck"
    if cartes < FORMAT:
        return (f"{sujet} compte {pluriel(cartes, 'carte')} : il en manque {FORMAT - cartes} pour "
                f"atteindre les {FORMAT} du format.")
    return (f"{sujet} compte {cartes} cartes, soit {cartes - FORMAT} de plus que les {FORMAT} "
            "du format.")


def _details_de_role(cle: str, role: Role, deck: list[Fiche],
                     absentes: list[Fiche] | None) -> dict:
    """Une ligne du tableau des rôles, et les cartes qu'elle ouvre."""
    siennes = sorted((f for f in deck if f.tient(cle)),
                     key=lambda f: (f.taux or 0.0, f.nom))
    autres = sorted((f for f in absentes or () if f.tient(cle)),
                    key=lambda f: (-(f.taux or 0.0), f.nom))
    return {
        # Les exemplaires, comme les catégories rangées dans le même tableau.
        "key": cle, "label": ROLES[cle], "deck": sum(f.quantite for f in siennes),
        "reference": None if role.reference is None else round(role.reference, 1),
        "cards": [{"card_name": f.nom, "rate": f.taux} for f in siennes],
        # Une liste vide se lirait « il ne vous manque rien » : sans comparaison, on l'ignore.
        "missing": None if absentes is None else [
            {"card_name": f.nom, "rate": f.taux} for f in autres[:ABSENTES_MAX]],
    }


def diagnostiquer(deck: list[Fiche], roles: dict[str, Role], *, absentes: list[Fiche] | None,
                  cartes: int, identite: Iterable[str], designation: str = "ce commandant",
                  sans_commandant: bool = False, atypique: bool = False) -> dict:
    """Ce que montre l'analyse d'un deck, à côté de ses catégories.

    `deck` : les cartes hors commandants, terrains de base compris.
    `roles` : le résultat de `comparer_roles`.
    `absentes` : les cartes que le deck pourrait jouer et ne joue pas ; None si
    aucun deck ne permet de le dire.
    `cartes` : la taille du deck, commandants compris s'il en a.
    `atypique` : la plupart de ses cartes sont rares dans les decks comparés.
    """
    choisies = [f for f in deck if not is_basic_land(f.nom)]
    repere = repere_terrains(cout_moyen(deck), cartes)
    # Une liste en chantier n'a pas encore de voie : trois cartes rares n'en font pas une.
    a_part = atypique and est_complet(cartes, len(choisies))
    return {
        "size": {"cards": cartes, "spells": sum(_est_sort(f.carte) for f in choisies),
                 "text": _texte_taille(cartes, sans_commandant)},
        # Les moyennes sont celles d'un deck de cette taille : la page le dit.
        "scaled": any(role.a_proportion and role.reference is not None
                      for role in roles.values()),
        "note": (f"La plupart de vos cartes sont rares dans les autres decks de {designation} : ce "
                 "deck suit sa propre voie, et la moyenne le situe mal.") if a_part else None,
        "roles": [_details_de_role(cle, role, choisies, absentes) for cle, role in roles.items()],
        "lands": {"low": repere[0], "high": repere[1]} if repere else None,
        "colors": couleurs(deck, identite, comparable=repere is not None),
    }
