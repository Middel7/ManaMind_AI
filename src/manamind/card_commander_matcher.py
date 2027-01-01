"""Quels commandants jouent ces cartes ? Le calcul commun aux trois façons de chercher.

On part d'une carte, de sa collection, ou d'un deck dont on veut changer le
commandant (`commander_swap`) : la réponse tient chaque fois aux taux
d'inclusion, la part des decks d'un commandant qui jouent une carte. Le
`Referentiel` garde en mémoire ceux qui comptent. Relus en base à chaque visite,
ils faisaient attendre de dix à trente secondes.

Un commandant a plusieurs écritures : une paire dans un ordre ou dans l'autre,
une carte recto verso avec ou sans son verso, des guillemets devenus tirets bas.
`cle_commandant` les ramène à une seule.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from array import array
from collections.abc import Container, Iterable
from dataclasses import dataclass
from itertools import islice
from typing import NamedTuple

from mtgdb.db.models.card import normalize_card_name
from sqlalchemy import bindparam, text

from .commanders import join_commanders, split_commanders
from .db.engine import SessionLocal
from .deck_import.catalogue import fold
from .disponibilite import SUPPOSEE, Inventaire, cle
from .nouveautes import compacte

logger = logging.getLogger(__name__)

# Sous ce taux, en %, un commandant ne joue la carte qu'à la marge : le
# référentiel l'ignore. Ses cent cartes les plus jouées passent toutes ce seuil.
PLANCHER = 10.0
# Cartes d'un commandant qu'une collection peut couvrir.
PALMARES = 100
# Au-delà de ce % de tous les decks, une carte ne distingue aucun commandant.
SEUIL_COURANTE = 40.0
# Cartes à acheter montrées pour un commandant, les plus jouées d'abord.
MANQUANTES = 20

COULEURS = "WUBRG"


# ── Noms ─────────────────────────────────────────────────────────────────────

def cle_commandant(nom: str | None) -> str:
    """Une seule clé pour toutes les écritures d'un commandant, ou d'une paire."""
    return "&".join(sorted({compacte(partie) for partie in split_commanders(nom)} - {""}))


def card_lookup_names(card_name: str) -> list[str]:
    """Les écritures sous lesquelles une carte peut figurer dans les statistiques.

    Les decks scrapés nomment une carte recto-verso par sa seule face avant
    (« Wandering Archaic »), alors que le catalogue et l'autocomplétion donnent
    le nom complet (« Wandering Archaic // Explore the Vastlands »). Chercher
    l'un sans l'autre ne trouvait rien pour près de 2 800 cartes.
    """
    name = card_name.strip()
    front = name.split(" // ")[0].strip()
    return [name] if front == name else [name, front]


# ── Référentiel ──────────────────────────────────────────────────────────────

class Carte(NamedTuple):
    """Ce que les calculs ont besoin de savoir d'une carte."""

    nom: str
    couleurs: frozenset[str] = frozenset()
    prix: float | None = None           # l'édition la moins chère ; None sans cote
    frequence: float = 0.0              # % des decks qui pourraient la jouer
    terrain_de_base: bool = False
    au_catalogue: bool = True
    game_changer: bool = False

    def courante(self, seuil: float) -> bool:
        """Jouée partout : elle ne distingue aucun commandant."""
        return self.terrain_de_base or self.frequence > seuil


@dataclass(frozen=True, slots=True)
class Commandant:
    """Un commandant, ou une paire, et les cartes que jouent ses decks."""

    cle: str
    nom: str
    cite: str                           # tel que l'écrivent les statistiques
    decks: int
    cartes: tuple[str, ...]             # une, ou deux pour une paire
    game_changers: tuple[bool, ...]     # ceux d'entre elles, dans le même ordre
    siennes: frozenset[int]             # leurs positions dans `Referentiel.cartes`
    couleurs: frozenset[str]
    positions: array                    # ses cartes, de la plus à la moins jouée
    taux: array                         # la part de ses decks qui les jouent, en %

    def jouees(self, limite: int | None = None) -> Iterable[tuple[int, float]]:
        """(position dans `Referentiel.cartes`, %) de ses cartes les plus jouées."""
        return islice(zip(self.positions, self.taux), limite)


class Referentiel:
    """Le catalogue et les commandants, croisés une fois pour toutes les requêtes.

    Les lignes sont celles que rend la base. Le catalogue vient trié : de deux
    lignes du même nom, une carte et son jeton, la première est la bonne.
    """

    def __init__(self, catalogue: Iterable, frequences: Iterable, palmares: Iterable,
                 traductions: Iterable = ()) -> None:
        catalogue = list(catalogue)
        # Par carte, ses noms français : tel que `fold` l'écrit, puis tel qu'imprimé.
        self.francais: dict[str, list[tuple[str, str]]] = {}
        for ligne in traductions:
            self.francais.setdefault(ligne.name, []).append(
                (fold(ligne.printed_name), ligne.printed_name))
        self._positions: dict[str, int] = {}
        # Le nom entier d'abord, la face avant ensuite : « Bind » n'est pas
        # « Bind // Liberate », ni « Waste Land » « Wasteland ».
        for ecriture in (str, cle):
            for position, ligne in enumerate(catalogue):
                self._positions.setdefault(ecriture(ligne.normalized_name), position)
        self._positions.pop("", None)
        # À part, sans espace ni ponctuation, pour ce que les statistiques écrivent
        # « Summon:Fenrir » : « _____ Goblin » s'y confond avec le jeton « Goblin »,
        # et le catalogue donne la carte avant lui.
        self._compactes: dict[str, int] = {}
        for position, ligne in enumerate(catalogue):
            self._compactes.setdefault(compacte(ligne.normalized_name), position)
        self._compactes.pop("", None)

        self.cartes = [Carte(
            nom=ligne.name, couleurs=frozenset(ligne.color_identity or ()),
            prix=float(ligne.price) if ligne.price else None,
            terrain_de_base=(ligne.type_line or "").startswith("Basic "),
            game_changer=bool(ligne.game_changer),
        ) for ligne in catalogue]

        self._citees: dict[str, int] = {}
        self._variantes: dict[int, list[str]] = {}
        # {nom mal écrit, tel quel ou en clé : le nom au catalogue}. Près de quatre
        # cents cartes ont perdu une espace dans les statistiques : « Atraxa,
        # Praetors'Voice » passait pour absente du deck qu'elle mène.
        self.corrections: dict[str, str] = {}
        for ligne in frequences:
            position = self._situer(ligne.card_name)
            carte = self.cartes[position]
            self.cartes[position] = carte._replace(
                frequence=max(carte.frequence, ligne.global_frequency))
            if ligne.card_name not in card_lookup_names(carte.nom):
                self._variantes.setdefault(position, []).append(ligne.card_name)
                if cle(ligne.card_name) != cle(carte.nom):
                    self.corrections[ligne.card_name] = carte.nom
                    self.corrections[cle(ligne.card_name)] = carte.nom

        # « Minsc & Boo, Timeless Heroes » est une seule carte, que l'ordre
        # alphabétique des paires a pu écrire « Boo, Timeless Heroes & Minsc ».
        doubles = {cle_commandant(carte.nom): carte
                   for carte in self.cartes if carte.au_catalogue and "&" in carte.nom}
        self.commandants: dict[str, Commandant] = {}
        for ligne in palmares:
            cartes = self._cartes_du_commandant(ligne.commander, doubles)
            # Des titres de decks, « B3 » ou « EDH », se glissent parmi les
            # commandants des statistiques : aucune carte ne porte ce nom.
            if not cartes:
                continue
            nom, decks = join_commanders(c.nom for c in cartes), int(ligne.decks or 0)
            connu = self.commandants.get(cle_commandant(nom))
            if connu and connu.decks >= decks:
                continue
            jouees: dict[int, float] = {}
            for citee, taux in zip(ligne.cartes.split("\n"), ligne.taux.split()):
                # Une carte citée sous deux écritures ne compte qu'une fois.
                jouees.setdefault(self._situer(citee), float(taux))
            self.commandants[cle_commandant(nom)] = Commandant(
                cle=cle_commandant(nom), nom=nom, cite=ligne.commander, decks=decks,
                cartes=tuple(c.nom for c in cartes),
                game_changers=tuple(c.game_changer for c in cartes),
                siennes=frozenset(self.position(c.nom) for c in cartes),
                couleurs=frozenset().union(*(c.couleurs for c in cartes)),
                positions=array("i", jouees), taux=array("f", jouees.values()))

    def position(self, nom: str | None) -> int | None:
        """La place d'une carte dans `cartes`, sous l'une ou l'autre de ses écritures."""
        entier = normalize_card_name(nom or "").strip()
        # « Wear //Tear » a ses deux faces : l'une d'elles peut être une autre carte.
        for ecriture in (entier, re.sub(r"\s*//\s*", " // ", entier), cle(entier)):
            if ecriture in self._positions:
                return self._positions[ecriture]
        return self._compactes.get(compacte(entier))

    def carte(self, nom: str | None) -> Carte | None:
        """Une carte du catalogue."""
        position = self.position(nom)
        carte = None if position is None else self.cartes[position]
        return carte if carte and carte.au_catalogue else None

    def commandant(self, nom: str | None) -> Commandant | None:
        """Un commandant connu des statistiques, quelle que soit son écriture."""
        return self.commandants.get(cle_commandant(nom))

    def ecritures(self, nom: str) -> list[str]:
        """Tous les noms sous lesquels chercher cette carte dans les statistiques."""
        carte = self.carte(nom)
        position = self.position(nom)
        return card_lookup_names(carte.nom if carte else nom) + self._variantes.get(position, [])

    def _situer(self, nom: str) -> int:
        """La place d'une carte que citent les statistiques.

        Quelques centaines portent le nom d'une édition spéciale, que le
        catalogue ne connaît pas : elles gardent celui-là.
        """
        position = self._citees.get(nom)
        if position is None:
            position = self.position(nom)
            if position is None:
                position = len(self.cartes)
                self.cartes.append(Carte(nom, au_catalogue=False))
                self._positions[normalize_card_name(nom).strip()] = position
            self._citees[nom] = position
        return position

    def _cartes_du_commandant(self, nom: str, doubles: dict[str, Carte]) -> list[Carte]:
        """Les cartes que désigne un nom de commandant, ou rien si l'une est inconnue."""
        double = doubles.get(cle_commandant(nom))
        cartes = [double] if double else [self.carte(p) for p in split_commanders(nom)]
        return [] if None in cartes else list(dict.fromkeys(cartes))


_CATALOGUE_SQL = text("""
    SELECT c.name, c.normalized_name, c.type_line, c.color_identity, c.game_changer, p.price
    FROM scryfall_cards c
    LEFT JOIN card_min_price p ON p.card_id = c.id
    -- Cartes d'art (« Card // Card ») : hors du projet.
    WHERE c.type_line NOT LIKE 'Card%'
    ORDER BY (c.type_line NOT ILIKE '%Token%') DESC, (p.price IS NOT NULL) DESC, c.id
""")

_FREQUENCES_SQL = text("SELECT card_name, global_frequency FROM deck_stat_global")

# Tout se lit dans l'index (commander, inclusion_rate, card_name), un saut par
# commandant : un DISTINCT parcourait les six millions de lignes. Une ligne par
# commandant, et non par carte, divise par six le temps de transfert.
_PALMARES_SQL = text("""
    WITH RECURSIVE noms AS (
        (SELECT commander FROM deck_stat_commander ORDER BY commander LIMIT 1)
        UNION ALL
        SELECT (SELECT s.commander FROM deck_stat_commander s
                WHERE s.commander > n.commander ORDER BY s.commander LIMIT 1)
        FROM noms n WHERE n.commander IS NOT NULL
    )
    SELECT n.commander, h.cartes, h.taux,
           (SELECT s.total_decks FROM deck_stat_commander s
            WHERE s.commander = n.commander LIMIT 1) AS decks
    FROM noms n
    CROSS JOIN LATERAL (
        SELECT string_agg(p.card_name, chr(10)) AS cartes,
               string_agg(CAST(p.inclusion_rate AS text), ' ') AS taux
        FROM (
            SELECT s.card_name, s.inclusion_rate
            FROM deck_stat_commander s
            WHERE s.commander = n.commander AND s.inclusion_rate >= :plancher
            ORDER BY s.inclusion_rate DESC, s.card_name
        ) p
    ) h
    WHERE n.commander IS NOT NULL AND h.cartes IS NOT NULL
""")

_TRADUCTIONS_SQL = text("""
    SELECT DISTINCT c.name, p.printed_name
    FROM scryfall_card_printings p
    JOIN scryfall_cards c ON c.id = p.card_id
    WHERE p.lang = 'fr' AND p.printed_name IS NOT NULL AND c.type_line LIKE 'Legendary%'
    ORDER BY c.name, p.printed_name
""")

# Les prix et les statistiques bougent au plus deux fois par jour.
_DUREE = 3600.0
_garde: tuple[float, Referentiel] | None = None
_verrou = threading.Lock()


def _lire() -> Referentiel:
    with SessionLocal() as session:
        return Referentiel(
            session.execute(_CATALOGUE_SQL).fetchall(),
            session.execute(_FREQUENCES_SQL).fetchall(),
            session.execute(_PALMARES_SQL, {"plancher": PLANCHER}).fetchall(),
            session.execute(_TRADUCTIONS_SQL).fetchall())


def referentiel() -> Referentiel:
    """Le référentiel, relu une fois par heure.

    Passé ce délai, l'ancien sert encore pendant que le nouveau se lit à part :
    personne n'attend. La toute première lecture prend une à deux secondes ; les
    requêtes arrivées pendant ce temps l'attendent au lieu de la refaire.
    """
    global _garde
    garde = _garde
    if garde is None:
        with _verrou:
            if _garde is None:
                lu = _lire()
                # Une base encore vide n'est pas retenue : ses statistiques
                # peuvent arriver d'un instant à l'autre.
                if not lu.commandants:
                    return lu
                _garde = (time.monotonic(), lu)
            return _garde[1]
    if time.monotonic() - garde[0] > _DUREE and _verrou.acquire(blocking=False):
        threading.Thread(target=_relire, name="commandants", daemon=True).start()
    return garde[1]


def _relire() -> None:
    """Remplace le référentiel. Attend que `referentiel` ait pris le verrou."""
    global _garde
    try:
        lu = _lire()
        # Une base que l'on est en train de remplir ne chasse pas l'ancien.
        if lu.commandants:
            _garde = (time.monotonic(), lu)
    except Exception:
        # L'ancien reste servi ; la prochaine requête réessaiera.
        logger.exception("Référentiel des commandants non relu")
    finally:
        _verrou.release()


# ── Ce que les trois modes disent d'un commandant ────────────────────────────

_ILLUSTRATIONS_SQL = text("""
    SELECT n.nom, art.image_normal
    FROM unnest(CAST(:noms AS text[]), CAST(:cles AS text[])) AS n(nom, cle)
    CROSS JOIN LATERAL (
        SELECT p.image_normal
        FROM scryfall_cards c
        JOIN scryfall_card_printings p ON p.card_id = c.id
        LEFT JOIN scryfall_mtg_sets ms ON LOWER(ms.code) = LOWER(p.set_code)
        LEFT JOIN user_preferred_printings choix
               ON choix.user_id = :uid AND choix.scryfall_id = p.scryfall_id
              AND choix.card_key = split_part(c.normalized_name, ' // ', 1)
        WHERE c.normalized_name = n.cle AND c.type_line NOT LIKE 'Card%'
          AND p.lang = 'en' AND p.image_normal IS NOT NULL
        -- L'édition que l'utilisateur a choisie, puis le même défaut que sur
        -- toutes les vignettes : la dernière parue, hors éditions spéciales.
        -- Départager en plus deux éditions du même jour montrait une autre
        -- image que la fiche de la carte.
        ORDER BY (c.type_line NOT ILIKE '%Token%') DESC,
                 (choix.scryfall_id IS NOT NULL) DESC,
                 (p.set_code NOT ILIKE 'sl%'
                  AND LOWER(p.set_code) NOT IN ('mar', 'lmar', 'pza', 'tle')) DESC,
                 (p.digital IS NOT TRUE) DESC,
                 (p.promo IS NOT TRUE) DESC,
                 (COALESCE(ms.set_type, '') NOT IN ('promo', 'memorabilia')) DESC,
                 p.released_at DESC NULLS LAST
        LIMIT 1
    ) art
""")


def illustrations(session, user_id: int, noms: Iterable[str]) -> dict[str, str]:
    """{nom officiel: illustration}, sans les cartes qui n'en ont pas."""
    noms = sorted(set(noms))
    if not noms:
        return {}
    return {ligne.nom: ligne.image_normal for ligne in session.execute(_ILLUSTRATIONS_SQL, {
        "noms": noms, "cles": [normalize_card_name(nom) for nom in noms], "uid": user_id})}


def decks_par_commandant(session, user_id: int) -> dict[str, list[dict]]:
    """{clé de commandant: decks du compte}. Ceux qui n'en ont pas sont sous « »."""
    decks: dict[str, list[dict]] = {}
    for ligne in session.execute(text("""
        SELECT deck_id, name, commander FROM user_moxfield_decks
        WHERE user_id = :uid ORDER BY name, deck_id
    """), {"uid": user_id}):
        commandant = (ligne.commander or "").strip()
        # Un import qui n'a pas reconnu le commandant l'enregistre « Unknown ».
        sans = commandant.lower() in ("", "unknown")
        decks.setdefault("" if sans else cle_commandant(commandant), []).append({
            "deck_id": ligne.deck_id, "name": ligne.name or commandant or "Deck sans nom"})
    return decks


def fiche(commandant: Commandant, images: dict[str, str],
          mes_decks: dict[str, list[dict]]) -> dict:
    """Les champs d'un commandant, communs à toutes les réponses."""
    visuels = [images.get(nom) for nom in commandant.cartes]
    return {
        "commander": commandant.nom,
        "commander_cards": list(commandant.cartes),
        "commander_image": next(filter(None, visuels), None),
        "commander_images": visuels,            # une par carte, None sans illustration
        "commander_game_changers": list(commandant.game_changers),      # un par carte
        "color_identity": [c for c in COULEURS if c in commandant.couleurs],
        "total_decks": commandant.decks,
        "decks": mes_decks.get(commandant.cle, []),
    }


# ── Pour une carte ───────────────────────────────────────────────────────────

_JOUEE_PAR_SQL = text("""
    SELECT commander, inclusion_rate, decks_with_card
    FROM deck_stat_commander
    WHERE card_name IN :noms
""").bindparams(bindparam("noms", expanding=True))


def suggest_commanders(session, user_id: int, card_name: str, mode: str = "mine",
                       top: int = 10, min_decks: int = 0) -> dict:
    """Les commandants qui jouent le plus cette carte.

    Parmi ceux du compte (`mine`), un commandant reste proposé tant qu'un de ses
    decks n'a pas la carte ; `already` nomme ceux qui l'ont déjà, `unknown_decks`
    ceux dont le commandant n'a pas de statistiques. Parmi tous (`all`),
    `min_decks` écarte ceux que l'on ne connaît que par une poignée de decks :
    les premières places leur revenaient toujours, un seul deck à 100 %.
    """
    ref = referentiel()
    mes_decks = decks_par_commandant(session, user_id)
    dans = Inventaire.charger(session, user_id).decks(card_name)

    joueurs: dict[str, tuple[Commandant, object]] = {}
    for ligne in session.execute(_JOUEE_PAR_SQL, {"noms": ref.ecritures(card_name)}):
        commandant = ref.commandant(ligne.commander)
        if commandant is None:
            continue
        connu = joueurs.get(commandant.cle)
        if connu is None or ligne.decks_with_card > connu[1].decks_with_card:
            joueurs[commandant.cle] = (commandant, ligne)

    if mode == "mine":
        retenus = [joueurs[cle_] for cle_, decks in mes_decks.items()
                   if cle_ in joueurs and any(d["deck_id"] not in dans for d in decks)]
    else:
        retenus = [joueur for joueur in joueurs.values() if joueur[0].decks >= min_decks]
    retenus.sort(key=lambda j: (-j[1].inclusion_rate, -j[0].decks, j[0].nom))

    images = illustrations(session, user_id, (n for c, _ in retenus[:top] for n in c.cartes))
    tous = [deck for decks in mes_decks.values() for deck in decks]
    return {
        "card": card_name,
        "mode": mode,
        "total": len(retenus),
        "suggestions": [{
            **fiche(commandant, images, mes_decks),
            "inclusion_rate": round(ligne.inclusion_rate, 2),
            "decks_with_card": ligne.decks_with_card,
            "decks": [{**deck, "deck_quantity": dans.get(deck["deck_id"], 0)}
                      for deck in mes_decks.get(commandant.cle, [])],
        } for commandant, ligne in retenus[:top]],
        "my_decks": len(tous),
        "already": [deck for deck in tous if deck["deck_id"] in dans],
        "unknown_decks": [deck for cle_, decks in mes_decks.items()
                          if cle_ not in ref.commandants for deck in decks],
    }


# ── Avec une collection ──────────────────────────────────────────────────────

class Couverture(NamedTuple):
    """Ce qu'une collection couvre des cartes d'un commandant."""

    commandant: Commandant
    valeur: float                       # des seules cartes possédées
    avec_supposees: float
    cartes: list[tuple[int, float]]     # (position, %), de la plus à la moins jouée


def a_portee(ref: Referentiel, inventaire: Inventaire, mode: str) -> dict[int, str]:
    """{position: clé dans l'inventaire} des cartes à compter.

    Par défaut, les seules cartes qu'aucun deck ne cite. Ce ne sont pas toutes
    les cartes disponibles : le second exemplaire d'une carte déjà jouée est
    libre, mais ne fonde pas un nouveau deck. En mode « all », toute la
    collection compte.

    Une carte supposée, tirée d'une extension ouverte, compte à part : elle
    n'est pas possédée, elle reste à vérifier.
    """
    possedees = inventaire.possedees()
    libres = possedees if mode == "all" else inventaire.cles_en_deck(False)
    supposees = [k for k in inventaire.supposees()
                 if k not in possedees and (mode == "all" or not inventaire.decks(k))]
    trouvees = {ref.position(k): k for k in (*supposees, *libres)}
    trouvees.pop(None, None)
    return trouvees


def classer_par_collection(ref: Referentiel, portee: dict[int, str], possedees: Container[str],
                           seuil: float = SEUIL_COURANTE, min_decks: int = 0) -> list[Couverture]:
    """Les commandants, du mieux couvert au moins bien, en valeur de cartes possédées.

    Les cartes supposées ne font que départager : elles restent à vérifier, et
    ne portent pas un commandant devant un autre. Terrains de base et cartes
    jouées partout sont écartés : ils gonflaient le total de tous les
    commandants sans en distinguer aucun.
    """
    prix = {i: ref.cartes[i].prix or 0.0 for i in portee if not ref.cartes[i].courante(seuil)}
    sures = {i for i in prix if portee[i] in possedees}
    classes = []
    for commandant in ref.commandants.values():
        if commandant.decks < min_decks:
            continue
        cartes = [(i, taux) for i, taux in commandant.jouees(PALMARES) if i in prix]
        if cartes:
            classes.append(Couverture(
                commandant, sum(prix[i] for i, _ in cartes if i in sures),
                sum(prix[i] for i, _ in cartes), cartes))
    classes.sort(key=lambda c: (-round(c.valeur, 2), -round(c.avec_supposees, 2), -len(c.cartes),
                                -c.commandant.decks, c.commandant.nom))
    return classes


def _compte(lignes: list[dict]) -> dict:
    """Les totaux d'une liste de cartes à portée, supposées comptées à part."""
    supposees = [ligne for ligne in lignes if ligne["status"] == SUPPOSEE]
    sures = [ligne for ligne in lignes if ligne["status"] != SUPPOSEE]
    return {
        "confirmed_count": len(sures), "confirmed_value": _valeur(sures),
        "assumed_count": len(supposees), "assumed_value": _valeur(supposees),
    }


def _valeur(lignes: Iterable[dict]) -> float:
    return round(sum(ligne["low_price"] or 0 for ligne in lignes), 2)


def commandants_de_la_collection(session, user_id: int, mode: str = "available", top: int = 10,
                                 seuil: float = SEUIL_COURANTE, min_decks: int = 0) -> dict:
    """Les commandants dont la collection couvre la plus grande valeur."""
    ref = referentiel()
    inventaire = Inventaire.charger(session, user_id)
    portee = a_portee(ref, inventaire, mode)
    retenus = classer_par_collection(ref, portee, inventaire.possedees(), seuil, min_decks)[:top]
    images = illustrations(session, user_id,
                           (nom for r in retenus for nom in r.commandant.cartes))
    mes_decks = decks_par_commandant(session, user_id)

    commandants = []
    for retenu in retenus:
        lignes = []
        for position, _ in retenu.cartes:
            carte, faits = ref.cartes[position], inventaire.champs(portee[position])
            lignes.append({"card_name": carte.nom, "low_price": carte.prix,
                           "owned": faits["owned"], "status": faits["status"]})
        lignes.sort(key=lambda ligne: (-(ligne["low_price"] or 0), ligne["card_name"]))
        commandants.append({
            **fiche(retenu.commandant, images, mes_decks),
            "total_value": round(retenu.avec_supposees, 2),
            "card_count": len(lignes),
            **_compte(lignes),
            "cards": lignes,
        })
    return {"mode": mode, "collection_known": inventaire.renseignee, "commanders": commandants}


def composition(session, user_id: int, commander: str, mode: str = "available",
                seuil: float = SEUIL_COURANTE, deck_id: str = "") -> dict | None:
    """Les cartes les plus jouées d'un commandant, selon ce que la collection en a.

    `owned` reprend exactement le compte de la liste d'où l'on vient. Une carte
    possédée ou supposée, mais jouée dans un deck, va dans `elsewhere` : ni à
    portée, ni à acheter. `missing` ne contient que des cartes sans aucun
    exemplaire. None si le commandant n'a pas de statistiques.

    Avec `deck_id`, les cartes de ce deck sont passées : retirées après coup des
    vingt premières, elles n'en laissaient bientôt plus aucune.
    """
    ref = referentiel()
    commandant = ref.commandant(commander)
    if commandant is None:
        return None
    inventaire = Inventaire.charger(session, user_id)
    portee = a_portee(ref, inventaire, mode)
    deja = {ref.position(k) for k in inventaire.cartes_du_deck(deck_id)} if deck_id else ()

    owned: list[dict] = []
    elsewhere: list[dict] = []
    missing: list[dict] = []
    for position, taux in commandant.jouees(PALMARES):
        carte = ref.cartes[position]
        if carte.courante(seuil) or position in deja:
            continue
        faits = inventaire.champs(portee.get(position, carte.nom))
        ligne = {"card_name": carte.nom, "inclusion_rate": round(taux, 1),
                 "low_price": carte.prix, "game_changer": carte.game_changer, **faits}
        if position in portee:
            owned.append(ligne)
        elif faits["owned"] or faits["status"] == SUPPOSEE:
            elsewhere.append(ligne)
        else:
            missing.append(ligne)

    montrees = owned + elsewhere + missing[:MANQUANTES]
    images = illustrations(session, user_id,
                           [*commandant.cartes, *(ligne["card_name"] for ligne in montrees)])
    for ligne in montrees:
        ligne["image_url"] = images.get(ligne["card_name"])

    return {
        **fiche(commandant, images, decks_par_commandant(session, user_id)),
        "mode": mode,
        "collection_known": inventaire.renseignee,
        "owned": owned, "owned_value": _valeur(owned), **_compte(owned),
        "elsewhere": elsewhere,
        "missing": missing[:MANQUANTES], "missing_value": _valeur(missing[:MANQUANTES]),
        "missing_count": len(missing),
    }


# ── Par son nom ──────────────────────────────────────────────────────────────

def chercher_commandants(session, user_id: int, saisie: str, limite: int = 12) -> list[dict]:
    """Les commandants dont le nom, anglais ou français, contient la saisie.

    Accents, ligatures et apostrophes ne comptent pas : « wohlrajh » trouve
    « Wöhlrajh », et « coeur » trouve « Cœur ».
    """
    ref, nom = referentiel(), fold(saisie)
    if len(nom) < 2:
        return []
    trouves = []
    for commandant in ref.commandants.values():
        anglais = fold(commandant.nom)
        ecrit, traduit = next((noms for carte in commandant.cartes
                               for noms in ref.francais.get(carte, ())
                               if nom in noms[0]), ("", None))
        if nom in anglais or traduit:
            debut = anglais.startswith(nom) or ecrit.startswith(nom)
            trouves.append((not debut, -commandant.decks, commandant.nom, commandant, traduit))
    trouves.sort(key=lambda t: t[:3])

    retenus = [(commandant, traduit) for *_, commandant, traduit in trouves[:limite]]
    images = illustrations(session, user_id, (nom for c, _ in retenus for nom in c.cartes))
    mes_decks = decks_par_commandant(session, user_id)
    return [{**fiche(commandant, images, mes_decks), "printed_name": traduit}
            for commandant, traduit in retenus]
