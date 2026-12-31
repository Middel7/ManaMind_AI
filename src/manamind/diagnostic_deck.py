"""diagnostic_deck.py — Ce qui distingue un deck de ceux du même commandant.

Chaque constat porte sa valeur, celle à laquelle il se compare, l'écart et une
explication. La moyenne des autres decks situe, elle ne prescrit pas : un écart
est peut-être un choix, et aucune phrase n'en fait une faute.

Les rôles et le coût moyen se comparent aux decks du même commandant. Le nombre
de terrains et les sources de chaque couleur se situent sur des repères généraux,
relevés sur des decks complets de tous les commandants : les statistiques par
commandant ne disent pas combien de terrains de base joue un deck.

Rien ne lit la base : recommandations.py apporte les cartes et les taux.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

from manamind.roles_deck import COULEURS, NOMS, REPONSES, ROLES, TOUTES, Carte, is_basic_land

# ── Réglages ──────────────────────────────────────────────────────────────────

# Un écart se signale à partir d'un écart-type, et de deux cartes : en dessous,
# il ne dit rien du deck. À partir d'un et demi, il est net.
ECART_Z, ECART_NET, ECART_CARTES = 1.0, 1.5, 2.0
# La dispersion réelle des decks vaut une fois et demie celle qu'annoncent les
# taux de leurs cartes prises une à une : les joueurs les choisissent ensemble.
DISPERSION = 1.5
ECART_COUT = 0.4

CONSTATS_MAX, APPUIS_MAX = 5, 3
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

_ADJECTIFS = {"W": "blanc", "U": "bleu", "B": "noir", "R": "rouge", "G": "vert"}

# Ce que l'écart peut expliquer en partie, au manque puis au surplus.
_PISTES = {
    "pioche": (
        "si le deck s’essouffle en cours de partie, c’est la première piste",
        "si votre main reste pleine sans que la partie avance, des places peuvent se "
        "libérer ici"),
    "acceleration": (
        "si vos premiers tours sont lents, c’est la première piste",
        "si vous piochez du mana quand il vous faudrait des menaces, des places peuvent "
        "se libérer ici"),
    "interaction": (
        "si les adversaires déroulent leur jeu sans que vous puissiez répondre, c’est la "
        "première piste",
        "si vous répondez à tout sans parvenir à conclure, des places peuvent se libérer "
        "ici"),
    "cible": (
        "si une seule carte adverse suffit à vous bloquer, c’est la première piste",
        "si ces cartes attendent en main faute de cible, des places peuvent se libérer ici"),
    "masse": (
        "si la table vous déborde souvent, c’est une piste",
        "si vos propres créatures en font les frais, des places peuvent se libérer ici"),
    "contresort": (
        "si un sort adverse décide souvent de la partie, c’est une piste",
        "si vous gardez du mana sans vous en servir, des places peuvent se libérer ici"),
    "protection": (
        "si votre commandant ou vos pièces maîtresses tombent trop vite, c’est la "
        "première piste",
        "si ces cartes attendent en main, des places peuvent se libérer ici"),
    "tuteur": (
        "si vous attendez souvent la même carte, c’est une piste",
        "vos parties seront plus régulières, et plus semblables entre elles"),
    "recursion": (
        "si une carte perdue vous manque jusqu’à la fin, c’est une piste",
        "si votre cimetière reste vide, des places peuvent se libérer ici"),
}

# Les rôles dont une bonne couverture se remarque, dans l'ordre où elle compte.
_APPUIS = {
    "interaction": "De quoi répondre aux adversaires",
    "pioche": "De quoi renouveler votre main",
    "acceleration": "De quoi prendre de l’avance en mana",
    "protection": "De quoi garder vos pièces maîtresses",
}
# Au-dessous de trois cartes ailleurs, être « au niveau » ne prouve rien.
_APPUI_MIN = 3


# ── Mots et nombres ───────────────────────────────────────────────────────────

_ROND = {10: "une dizaine", 12: "une douzaine", 15: "une quinzaine", 20: "une vingtaine",
         30: "une trentaine"}


def environ(nombre: float) -> str:
    """Une moyenne, sans la précision qu'elle n'a pas : « une dizaine », « 4 environ »."""
    rond = round(nombre)
    return _ROND.get(rond) or f"{rond} environ"


def decimal(nombre: float, chiffres: int = 2) -> str:
    return f"{nombre:.{chiffres}f}".replace(".", ",")


def pluriel(nombre: int, singulier: str, plusieurs: str | None = None) -> str:
    return f"{nombre} {(plusieurs or f'{singulier}s') if nombre > 1 else singulier}"


def _ecart(nombre: float, chiffres: int = 0) -> str | None:
    """« 6 de moins », « 0,42 de plus » ; None quand il n'y en a pas."""
    lu = decimal(abs(nombre), chiffres)
    if not float(lu.replace(",", ".")):
        return None
    return f"{lu} de {'plus' if nombre > 0 else 'moins'}"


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


def comparer_roles(deck: list[Fiche], ailleurs: Iterable[tuple[Carte | None, float]],
                   cartes: int = FORMAT) -> dict[str, Role]:
    """Le compte de chaque rôle, et ce qu'il est en moyenne ailleurs.

    `ailleurs` donne les cartes des decks comparés et la part, de 0 à 1, de ceux
    qui les jouent. Des deux côtés, commandants et terrains de base sont laissés
    à part. Une liste publique sur cinq dépasse les cent cartes : la moyenne est
    ramenée aux sorts d'un deck de cent, ce qui la place à 3 % près de celle des
    listes de cette taille, contre 7 % quand elle suivait le nombre de cartes du
    deck. Un deck en chantier, ou bien plus grand, se compare à proportion de ses
    sorts, sans quoi toute liste courte paraîtrait manquer de tout.
    `cartes` : la taille du deck, commandants et terrains de base compris.
    """
    sommes = dict.fromkeys(ROLES, 0.0)
    variances = dict.fromkeys(ROLES, 0.0)
    total = 0.0
    for carte, part in ailleurs:
        total += part * _est_sort(carte)
        for role in carte.roles if carte else ():
            sommes[role] += part
            variances[role] += part * (1 - part)
    a_proportion = not TAILLE_COMPARABLE[0] <= cartes <= TAILLE_COMPARABLE[1]
    sorts = sum(_est_sort(fiche.carte) for fiche in deck) if a_proportion else SORTS
    echelle = sorts / total if deck and total else None
    en_chantier = not est_complet(cartes, len(deck))
    return {
        role: Role(
            deck=sum(fiche.tient(role) for fiche in deck),
            reference=None if echelle is None else sommes[role] * echelle,
            variance=variances[role], en_chantier=en_chantier, a_proportion=a_proportion)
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
    if moyen is None or not TAILLE_COMPARABLE[0] <= cartes <= TAILLE_COMPARABLE[1]:
        return None
    return _repere(REPERES_TERRAINS, moyen)


def couleurs(deck: list[Fiche], identite: Iterable[str], comparable: bool) -> list[dict]:
    """Pour chaque couleur, ce que le deck en demande et ce qu'il en produit.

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
            "symbols": demande[couleur],
            "share": round(part),
            "sources": offre[couleur],
            "low": bas,
            "typical": habituel,
            "notable": bool(comparable and part >= PART_MIN and offre[couleur] < bas),
        })
    return lignes


# ── Les constats ──────────────────────────────────────────────────────────────

def _constat(cle: str, genre: str, titre: str, sens: str, valeur: str,
             reference: str | None, ecart: str | None, texte: str,
             force: float = 0.0) -> dict:
    constat = {
        "key": cle, "kind": genre, "title": titre, "direction": sens,
        "marked": sens != "ok" and force >= ECART_NET,
        "value": valeur, "reference": reference, "gap": ecart, "text": texte,
        "_force": force,
    }
    if genre == "role":
        constat["role"] = cle
    return constat


def _cartes(nombre: int) -> str:
    return pluriel(nombre, "carte") if nombre else "aucune carte"


def _constats_de_role(roles: dict[str, Role]) -> list[dict]:
    constats = []
    for cle, role in roles.items():
        if not role.notable:
            continue
        if cle in REPONSES and roles["interaction"].notable:
            continue
        texte = f"Cela peut être voulu ; {_PISTES[cle][0 if role.manque else 1]}."
        if cle == "interaction":
            texte = _detail_interaction(roles, role.manque) + texte
        constats.append(_constat(
            cle, "role", ROLES[cle], "low" if role.manque else "high",
            _cartes(role.deck), environ(role.reference),
            _ecart(role.deck - round(role.reference)), texte, abs(role.z)))
    return constats


def _detail_interaction(roles: dict[str, Role], manque: bool) -> str:
    """À quoi tient l'écart, quand l'une des trois réponses l'explique."""
    sens = -1 if manque else 1
    cle = max(REPONSES, key=lambda r: sens * roles[r].z)
    role = roles[cle]
    if not role.notable or (role.ecart < 0) is not manque:
        return ""
    return (f"L’écart tient surtout aux {NOMS[cle][1]} : {role.deck}, contre "
            f"{environ(role.reference)}. ")


def _constat_de_cout(moyen: float, reference: float) -> dict | None:
    ecart = moyen - reference
    if abs(ecart) < ECART_COUT:
        return None
    piste = ("si vos premiers tours restent vides, c’est la première piste" if ecart > 0
             else "si le deck manque de poids en fin de partie, c’est la première piste")
    return _constat(
        "cout", "average_cost", "Coût moyen", "high" if ecart > 0 else "low",
        decimal(moyen), decimal(reference), _ecart(ecart, 2),
        f"Vos sorts coûtent {'plus' if ecart > 0 else 'moins'} cher en moyenne. "
        f"Cela peut être voulu ; {piste}.",
        abs(ecart) / ECART_COUT)


def _constat_de_terrains(terrains: int, bas: int, haut: int) -> dict | None:
    if bas <= terrains <= haut:
        return None
    ecart = terrains - (bas if terrains < bas else haut)
    piste = ("Vos accélérations peuvent compenser ; si vous manquez de mana, c’est la "
             "première piste" if ecart < 0 else
             "Si vous piochez trop de terrains, des places peuvent se libérer ici")
    return _constat(
        "terrains", "lands", "Terrains", "low" if ecart < 0 else "high",
        pluriel(terrains, "terrain"), f"{bas} à {haut}", _ecart(ecart),
        "Repère relevé tous commandants confondus, à un coût moyen proche du vôtre. "
        f"{piste}.",
        .9 + abs(ecart) / 5)


def _constat_de_couleurs(lignes: list[dict]) -> dict | None:
    courtes = sorted((ligne for ligne in lignes if ligne["notable"]),
                     key=lambda ligne: ligne["sources"] - ligne["low"])
    if not courtes:
        return None
    pire, *autres = courtes
    manque = pire["low"] - pire["sources"]
    texte = (f"{pire['share']} % des symboles de vos coûts demandent du "
             f"{_ADJECTIFS[pire['color']]}. Parmi les decks multicolores qui en demandent "
             f"autant, neuf sur dix ont au moins {pire['low']} sources.")
    if autres:
        suite = " et ".join(
            f"le {_ADJECTIFS[ligne['color']]} ({ligne['sources']} pour au moins {ligne['low']})"
            for ligne in autres[:2])
        texte += f" {suite[0].upper()}{suite[1:]} {'sont' if len(autres) > 1 else 'est'}" \
                 " dans le même cas."
    return _constat(
        "couleurs", "colors", f"Sources de mana {_ADJECTIFS[pire['color']]}", "low",
        pluriel(pire["sources"], "source"), f"{pire['low']} ou plus", _ecart(-manque),
        texte, .9 + manque / 5)


def _appuis(roles: dict[str, Role], decks: int, moyen: float | None,
            reference: float | None, terrains: int, repere: tuple[int, int] | None,
            lignes: list[dict], designation: str) -> list[dict]:
    """Ce qui va bien, prouvé de la même façon que ce qui se discute."""
    appuis = []
    if decks >= DECKS_MOYEN:
        for cle, phrase in _APPUIS.items():
            role = roles[cle]
            if (role.reference or 0) >= _APPUI_MIN and role.ecart >= -.5 and abs(role.z) < ECART_Z:
                autant = "au moins autant" if role.ecart >= 0 else "à peu près autant"
                taille = " à taille égale" if role.a_proportion else ""
                appuis.append(_constat(
                    cle, "role", ROLES[cle], "ok", _cartes(role.deck),
                    environ(role.reference), _ecart(role.deck - round(role.reference)),
                    f"{phrase}, {autant} que les autres decks de {designation}{taille}."))
    if repere and repere[0] <= terrains <= repere[1]:
        appuis.append(_constat(
            "terrains", "lands", "Terrains", "ok", pluriel(terrains, "terrain"),
            f"{repere[0]} à {repere[1]}", None,
            f"Un nombre habituel pour un coût moyen de {decimal(moyen)}."))
    if any(ligne["low"] for ligne in lignes) and not any(ligne["notable"] for ligne in lignes):
        appuis.append(_constat(
            "couleurs", "colors", "Base de mana", "ok",
            f"{min(ligne['sources'] for ligne in lignes)} sources ou plus par couleur", None, None,
            "Un nombre habituel pour ce que vos coûts demandent de chaque couleur."))
    if (decks >= DECKS_MOYEN and moyen is not None and reference is not None
            and abs(moyen - reference) < ECART_COUT / 2):
        appuis.append(_constat(
            "cout", "average_cost", "Coût moyen", "ok", decimal(moyen), decimal(reference),
            _ecart(moyen - reference, 2),
            f"Vos sorts coûtent à peu près autant que ceux des autres decks de {designation}."))
    return appuis[:APPUIS_MAX]


# ── Le diagnostic ─────────────────────────────────────────────────────────────

def _taille(cartes: int, terrains: int, choisies: int, sans_commandant: bool) -> dict:
    sujet = "Ce deck" if sans_commandant else "Commandant compris, ce deck"
    texte = None
    if cartes and cartes < FORMAT:
        texte = (f"{sujet} compte {pluriel(cartes, 'carte')} : il en manque {FORMAT - cartes} pour "
                 f"atteindre les {FORMAT} du format.")
    elif cartes > FORMAT:
        texte = (f"{sujet} compte {cartes} cartes, soit {cartes - FORMAT} de plus que les {FORMAT} "
                 "du format.")
    return {
        "cards": cartes, "spells": cartes - terrains, "lands": terrains,
        "complete": est_complet(cartes, choisies),
        "text": texte,
    }


def _details_de_role(cle: str, role: Role, deck: list[Fiche],
                     absentes: list[Fiche] | None) -> dict:
    """Une ligne du tableau des rôles, et les cartes qu'elle ouvre."""
    siennes = sorted((f for f in deck if f.tient(cle)),
                     key=lambda f: (f.taux or 0.0, f.nom))
    autres = sorted((f for f in absentes or () if f.tient(cle)),
                    key=lambda f: (-(f.taux or 0.0), f.nom))
    sens = "ok" if not role.notable else "low" if role.manque else "high"
    return {
        "key": cle, "label": ROLES[cle], "deck": role.deck,
        "reference": None if role.reference is None else round(role.reference, 1),
        "direction": sens, "notable": role.notable,
        "cards": [{"card_name": f.nom, "rate": f.taux} for f in siennes],
        # Une liste vide se lirait « il ne vous manque rien » : sans comparaison, on l'ignore.
        "missing": None if absentes is None else [
            {"card_name": f.nom, "rate": f.taux} for f in autres[:ABSENTES_MAX]],
    }


def diagnostiquer(deck: list[Fiche], roles: dict[str, Role], *, absentes: list[Fiche] | None,
                  cartes: int, identite: Iterable[str], decks: int,
                  cout_reference: float | None, designation: str = "ce commandant",
                  sans_commandant: bool = False, atypique: bool = False) -> dict:
    """Le diagnostic complet, tel que la page le lit.

    `deck` : les cartes hors commandants, terrains de base compris.
    `roles` : le résultat de `comparer_roles`.
    `absentes` : les cartes que le deck pourrait jouer et ne joue pas ; None si
    aucun deck ne permet de le dire.
    `cartes` : la taille du deck, commandants compris s'il en a.
    `decks` : le nombre de decks comparés.
    `atypique` : la plupart de ses cartes sont rares dans les decks comparés.
    """
    choisies = [f for f in deck if not is_basic_land(f.nom)]
    compare = any(role.reference is not None for role in roles.values())
    terrains = sum(f.quantite for f in deck if f.carte and f.carte.terrain)
    taille = _taille(cartes, terrains, len(choisies), sans_commandant)
    moyen = cout_moyen(deck)
    repere = repere_terrains(moyen, cartes)
    lignes = couleurs(deck, identite, comparable=repere is not None)

    constats = _constats_de_role(roles)
    if taille["complete"]:
        if moyen is not None and cout_reference is not None:
            constats.append(_constat_de_cout(moyen, cout_reference))
        if repere:
            constats.append(_constat_de_terrains(terrains, *repere))
        constats.append(_constat_de_couleurs(lignes))
    constats = sorted((c for c in constats if c), key=lambda c: -c["_force"])[:CONSTATS_MAX]
    appuis = [] if not taille["complete"] else _appuis(
        roles, decks, moyen, cout_reference, terrains, repere, lignes, designation)

    if not choisies:
        note = "Ajoutez des cartes à ce deck pour obtenir un diagnostic."
    elif not taille["complete"]:
        note = ("Liste en cours : seuls les manques sont signalés, à proportion de sa taille."
                if compare else
                "Liste en cours, et aucun deck auquel la comparer pour l’instant.")
    elif not compare:
        note = "Aucun deck auquel le comparer pour l’instant" + (
            " : seule sa base de mana est située, sur des repères tous commandants confondus."
            if repere else ".")
    elif atypique:
        note = (f"La plupart de vos cartes sont rares dans les autres decks de {designation} : ce "
                "deck suit sa propre voie, et la moyenne le situe mal.")
    elif not constats:
        note = f"Rien de net à signaler : ce deck est proche des autres decks de {designation}."
    else:
        note = None

    for constat in constats + appuis:
        del constat["_force"]
    return {
        "size": taille,
        # Les moyennes de rôles sont celles d'un deck de cette taille : la page le dit.
        "scaled": compare and any(role.a_proportion for role in roles.values()),
        "findings": constats,
        "strengths": appuis,
        "note": note,
        "roles": [_details_de_role(cle, role, choisies, absentes) for cle, role in roles.items()],
        "average_cost": {
            "deck": None if moyen is None else round(moyen, 2),
            "reference": None if cout_reference is None else round(cout_reference, 2),
        },
        "lands": {
            "deck": terrains,
            "low": repere[0] if repere else None,
            "high": repere[1] if repere else None,
            "text": _texte_terrains(terrains, moyen, repere),
        },
        "colors": lignes,
    }


def _texte_terrains(terrains: int, moyen: float | None, repere: tuple[int, int] | None) -> str:
    if repere is None or moyen is None:
        return "Le nombre de terrains se juge sur un deck d’une centaine de cartes."
    return (f"{pluriel(terrains, 'terrain')}, pour un coût moyen de {decimal(moyen)}. À ce coût, "
            f"la plupart des decks Commander en jouent de {repere[0]} à {repere[1]}.")
