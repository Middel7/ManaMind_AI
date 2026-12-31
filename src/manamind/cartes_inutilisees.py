"""Les cartes que l'on possède et qu'aucun deck ne cite : où pourraient-elles servir ?

Une ligne par carte, et non par édition : la question est « que jouer ? », pas
« lequel de mes exemplaires ? ». La carte se montre sous l'exemplaire dont on
connaît l'édition, celui que l'on a en plus grand nombre, avec sa cote, comme dans
la collection.

Deux nombres annoncés ailleurs se retrouvent ici : le total est celui de l'accueil
et du profil (`Inventaire.cles_en_deck`), et les cartes qui iraient à un deck sont
celles que compte l'accueil (`accueil.cartes_utiles`).
"""
from __future__ import annotations

from collections.abc import Collection, Iterable
from typing import NamedTuple

from sqlalchemy import text

from .accueil import SEUIL_INUTILISEE, cartes_utiles
from .collection_store import _ENRICH_SQL, _UNIT_PRICE_SQL, _iso
from .disponibilite import Inventaire, cle_sql
from .nouveautes import compacte
from .recommandations import Referentiel, arrondi, referentiel
from .roles_deck import Carte

# Part minimale des decks d'un commandant, en %, pour le citer à propos d'une
# carte. En dessous, elle se situe parmi tous les decks de ses couleurs.
PART_CITEE = 1.0


# ── Calculs purs ─────────────────────────────────────────────────────────────

class Place(NamedTuple):
    """Où se joue une carte inutilisée."""

    cle: str                    # celle de l'inventaire
    carte: Carte | None         # None pour un nom que le catalogue ignore
    popularite: float | None    # % des decks de ses couleurs ; None sans statistique
    meilleur: dict | None       # le deck du compte dont le commandant la joue le plus

    @property
    def part(self) -> float:
        """Le pourcentage que montre sa vignette, et sur lequel la liste se classe."""
        return self.meilleur["inclusion_rate"] if self.meilleur else self.popularite or 0.0

    @property
    def utile(self) -> bool:
        """L'accueil l'annonce : un commandant du compte la joue assez souvent."""
        return bool(self.meilleur) and self.meilleur["inclusion_rate"] >= SEUIL_INUTILISEE


def popularite(base: Referentiel, cle: str) -> float | None:
    """Part des decks de ses couleurs qui jouent la carte, en %."""
    carte = base.cartes.get(cle)
    if carte is None:
        return None
    # Les statistiques citent parfois une carte sous deux écritures : la plus jouée fait foi.
    decks = max((base.citations[nom][1] for nom in (carte.face, *base.ecritures.get(cle, ()))
                 if nom in base.citations), default=0)
    if not decks:
        return None
    return arrondi(100 * decks / max(base.potentiels.get(carte.identite, 0), decks))


def classer(cles: Iterable[str], utiles: Iterable[dict], base: Referentiel) -> list[Place]:
    """Les cartes inutilisées, de la plus jouée à la moins jouée.

    `utiles` vient de `accueil.cartes_utiles` : les cartes qu'il cite gardent
    entre elles l'ordre de l'accueil.
    """
    meilleurs = {compacte(carte["card_name"]): carte for carte in utiles}
    places = [Place(cle, base.cartes.get(compacte(cle)), popularite(base, compacte(cle)),
                    meilleurs.get(compacte(cle))) for cle in cles]
    return sorted(places, key=lambda p: (-p.part, p.carte.nom if p.carte else p.cle))


def repond(carte: Carte | None, couleurs: Collection[str], types: Collection[str]) -> bool:
    """La carte a l'une de ces couleurs et l'un de ces types. « C » : incolore."""
    if carte is None:
        return not couleurs and not types
    return ((not couleurs or not carte.identite.isdisjoint(couleurs)
             or ("C" in couleurs and not carte.identite))
            and (not types or any(un.lower() in carte.type_line.lower() for un in types)))


# ── Lecture ──────────────────────────────────────────────────────────────────

_TRIS = {
    "popularity": "uc.rang",
    "price": f"{_UNIT_PRICE_SQL} DESC NULLS LAST, uc.rang",
    "recent": "uc.ajoutee DESC NULLS LAST, uc.rang",
    "name": "COALESCE(sc.name, uc.card_name), uc.rang",
}


def _requete(tri: str, conditions: Iterable[str], jointures: str) -> str:
    """Choisit d'abord les cartes de la page, puis n'enrichit qu'elles.

    Illustrer et coter les milliers de cartes d'une grosse collection pour en
    montrer soixante prenait l'essentiel du temps.
    """
    return f"""
        WITH retenues(cle, rang) AS MATERIALIZED (
            SELECT * FROM unnest(CAST(:cles AS text[])) WITH ORDINALITY
        ),
        miennes AS (
            SELECT DISTINCT ON (r.rang) r.cle, r.rang, uc.*,
                   MAX(uc.added_at) OVER (PARTITION BY r.rang) AS ajoutee
            FROM user_collection uc
            JOIN retenues r ON r.cle = {cle_sql("uc.card_name")}
            WHERE uc.user_id = :uid
            ORDER BY r.rang, (uc.printing_id IS NULL), uc.quantity DESC, uc.id DESC
        ),
        choisies AS (
            SELECT uc.*, COUNT(*) OVER () AS total, ROW_NUMBER() OVER (ORDER BY {tri}) AS ordre
            FROM miennes uc
            {jointures}
            WHERE {" AND ".join(conditions) or "TRUE"}
            ORDER BY ordre
            LIMIT :limit OFFSET :offset
        )
        SELECT uc.cle, uc.total, uc.ajoutee, uc.finish,
               COALESCE(sc.name, uc.card_name) AS card_name,
               (uc.printing_id IS NULL) AS printing_unknown,
               COALESCE(pd.scryfall_id, pf.scryfall_id) AS scryfall_id,
               UPPER(COALESCE(pd.set_code, pf.set_code, uc.set_code)) AS set_code,
               COALESCE(pd.rarity, pf.rarity) AS rarity,
               COALESCE(pd.image_small, pp.image_small, pf.image_small) AS image_small,
               COALESCE(pd.image_normal, pp.image_normal, pf.image_normal) AS image_normal,
               sc.type_line, sc.mana_cost, sc.mana_value, sc.color_identity,
               COALESCE(sc.game_changer, false) AS game_changer,
               {_UNIT_PRICE_SQL} AS unit_price
        FROM choisies uc
        {_ENRICH_SQL}
        ORDER BY uc.ordre
    """


def lister(session, user_id: int, *, nom: str = "", motif: str = "",
           couleurs: Collection[str] = (), types: Collection[str] = (),
           raretes: Collection[str] = (), pour_mes_decks: bool = False,
           tri: str = "popularity", limit: int = 60, offset: int = 0) -> dict:
    """Une page de cartes inutilisées, et les nombres qui la situent.

    `nom` et `motif` sont les deux formes d'une recherche : le nom normalisé du
    catalogue, et l'expression qui reconnaît un nom imprimé dans une autre langue.
    """
    inventaire = Inventaire.charger(session, user_id)
    places = classer(inventaire.cles_en_deck(False),
                     cartes_utiles(session, user_id, PART_CITEE), referentiel(session))
    retenues = {place.cle: place for place in places
                if (place.utile or not pour_mes_decks) and repond(place.carte, couleurs, types)}

    conditions = []
    if nom:
        conditions.append("""(strpos(COALESCE(sc.normalized_name, uc.cle), :nom) > 0 OR EXISTS (
            SELECT 1 FROM scryfall_card_printings imprimee
            WHERE imprimee.card_id = uc.card_id AND imprimee.printed_name ~* :motif))""")
    if raretes:
        conditions.append("COALESCE(pd.rarity, pf.rarity) = ANY(CAST(:raretes AS text[]))")
    # Coter ou situer l'édition de toutes les cartes ne sert qu'à ce tri et à ce filtre.
    jointures = (_ENRICH_SQL if tri == "price" or raretes
                 else "LEFT JOIN scryfall_cards sc ON sc.id = uc.card_id")
    lignes = session.execute(
        text(_requete(_TRIS.get(tri, _TRIS["popularity"]), conditions, jointures)),
        {"uid": user_id, "cles": list(retenues), "nom": nom, "motif": motif,
         "raretes": list(raretes), "limit": limit, "offset": offset}).fetchall() if retenues else []

    return {
        "items": [_carte(ligne, retenues[ligne.cle], inventaire) for ligne in lignes],
        "total": lignes[0].total if lignes else 0,
        "unused_total": len(places),
        "fit_total": sum(place.utile for place in places),
        # Part à partir de laquelle une carte va à un deck : son lien l'emporte.
        "fit_min": SEUIL_INUTILISEE,
        "collection_known": inventaire.renseignee,
    }


def _carte(ligne, place: Place, inventaire: Inventaire) -> dict:
    return {
        "card_name": ligne.card_name,
        "scryfall_id": ligne.scryfall_id,
        "set_code": ligne.set_code,
        "finish": ligne.finish,
        "printing_unknown": ligne.printing_unknown,
        "rarity": ligne.rarity,
        "image_small": ligne.image_small,
        "image_normal": ligne.image_normal,
        "type_line": ligne.type_line or "",
        "mana_cost": ligne.mana_cost or "",
        "mana_value": ligne.mana_value,
        "color_identity": list(ligne.color_identity or []),
        "game_changer": ligne.game_changer,
        "unit_price": None if ligne.unit_price is None else float(ligne.unit_price),
        "added_at": _iso(ligne.ajoutee),
        "popularity": place.popularite,
        "fit": place.utile,
        "best": place.meilleur and {
            "deck_id": place.meilleur["deck_id"],
            "deck_name": place.meilleur["deck_name"],
            "commander": place.meilleur["commander"],
            "rate": place.meilleur["inclusion_rate"],
        },
        **inventaire.champs(ligne.cle),
    }
