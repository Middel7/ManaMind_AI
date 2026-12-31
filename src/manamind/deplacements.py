"""Cartes d'un deck qu'un autre deck du même joueur jouerait plus volontiers.

La comparaison porte sur une seule mesure : la part des decks publics de chaque
commandant qui jouent la carte. Elle ne sait rien du plan de jeu ; l'écran
propose donc, et ne déplace jamais rien de lui-même.

Trois sortes de cartes restent à leur place :
  - les commandants et les terrains, qui ne se prêtent pas ;
  - celles que les statistiques du deck d'origine ne connaissent pas : sans
    point de départ, il n'y a pas d'écart à mesurer ;
  - celles qui existent en commune ou en peu commune. Un second exemplaire se
    trouve sans peine : les déplacer d'un deck à l'autre n'a pas d'intérêt.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from .card_commander_matcher import referentiel
from .commanders import commander_spellings, is_commander, split_commanders
from .diagnostic_deck import DECKS_MIN
from .disponibilite import cle

# Réimpressions de collection et rééditions d'avant les raretés modernes : une
# commune qui n'existe que là ne rend pas la carte facile à trouver.
EDITIONS_A_PART = (
    "sld", "sis", "plst", "plist", "mb1", "fmb1", "prm", "pw21", "pw22", "ple", "p02",
    "pgpx", "pres", "tle", "anb", "ptc", "parl", "parl2", "parl3", "pbook", "pz1", "pz2",
    "wot", "conf", "tsp", "tsb", "sum", "rin", "chr", "4ed", "5ed", "6ed", "7ed", "8ed",
    "9ed", "10e",
)


@dataclass
class Deck:
    """Un deck du joueur. `cartes` : {clé: nom écrit dans le deck}."""
    deck_id: str
    name: str
    commander: str
    cartes: dict[str, str] = field(default_factory=dict)

    @property
    def comparable(self) -> bool:
        """Un deck importé sans commandant identifié n'a pas de statistiques."""
        return bool(self.cartes) and self.commander.strip().lower() not in ("", "unknown")


# ── Calcul pur ────────────────────────────────────────────────────────────────

def meilleurs_deplacements(decks: Iterable[Deck], taux: dict[str, dict[str, dict]],
                           deplacables: set[str],
                           ecartes: set[tuple[str, str, str]] = frozenset()
                         ) -> tuple[list[dict], int, int]:
    """Le meilleur déplacement de chaque carte, du plus grand gain au plus petit.

    :param taux: {commandant: {clé: ligne de statistiques}}
    :param deplacables: clés des cartes qui méritent un déplacement
    :param ecartes: (carte, origine, destination) déjà refusés, en clés
    :returns: les déplacements, le nombre de cartes comparées, et celui des
        déplacements que seul un refus retient
    """
    decks = [deck for deck in decks if deck.comparable]
    meilleurs: dict[str, dict] = {}
    comparees = 0

    meneurs = {deck.deck_id: {cle(nom) for nom in split_commanders(deck.commander)} for deck in decks}

    def mene(deck: Deck, carte: str, nom: str) -> bool:
        return carte in meneurs[deck.deck_id] or is_commander(deck.commander, nom)

    for origine in decks:
        for carte, nom in origine.cartes.items():
            if carte not in deplacables or mene(origine, carte, nom):
                continue
            ici = taux.get(origine.commander, {}).get(carte)
            if ici is None:
                continue
            comparees += 1

            choix = None
            for arrivee in decks:
                if arrivee is origine or carte in arrivee.cartes:
                    continue
                la_bas = taux.get(arrivee.commander, {}).get(carte)
                if la_bas is None or la_bas["inclusion_rate"] <= ici["inclusion_rate"]:
                    continue
                if (choix is None or la_bas["inclusion_rate"] > choix[1]["inclusion_rate"]) \
                        and not mene(arrivee, carte, nom):
                    choix = (arrivee, la_bas)
            if choix is None:
                continue

            arrivee, la_bas = choix
            gain = la_bas["inclusion_rate"] - ici["inclusion_rate"]
            if carte in meilleurs and gain <= meilleurs[carte]["gain"]:
                continue
            meilleurs[carte] = {
                "card_name": nom,
                "from_deck_id": origine.deck_id, "from_deck": origine.name,
                "from_commander": origine.commander,
                "from_rate": round(ici["inclusion_rate"], 2),
                "to_deck_id": arrivee.deck_id, "to_deck": arrivee.name,
                "to_commander": arrivee.commander,
                "to_rate": round(la_bas["inclusion_rate"], 2),
                "gain": gain,
                "decks_with_card": la_bas["decks_with_card"],
                "total_decks": la_bas["total_decks"],
            }

    # Un refus vaut pour ce trajet, et tait la carte tant qu'il reste le meilleur :
    # sans cela, elle reviendrait autant de fois que le joueur a de decks.
    gardes = [m for carte, m in meilleurs.items()
              if (carte, cle(m["from_commander"]), cle(m["to_commander"])) not in ecartes]
    ranges = sorted(gardes, key=lambda m: (-m["gain"], m["card_name"]))
    return [{"rank": rang, **m, "gain": round(m["gain"], 2)}
            for rang, m in enumerate(ranges, 1)], comparees, len(meilleurs) - len(gardes)


# ── Lectures ──────────────────────────────────────────────────────────────────

def _decks(session, user_id: int) -> list[Deck]:
    from sqlalchemy import text
    decks = {r.deck_id: Deck(r.deck_id, r.name or r.commander or "", r.commander or "")
             for r in session.execute(text("""
                 SELECT deck_id, name, commander FROM user_moxfield_decks
                 WHERE user_id = :uid ORDER BY commander, deck_id
             """), {"uid": user_id})}
    # Les cartes d'un deck supprimé portent encore son identifiant : elles
    # n'ont plus de deck où être rangées.
    corrections = referentiel().corrections
    for r in session.execute(text("""
        SELECT deck_id, card_name FROM user_deck_cards WHERE user_id = :uid
    """), {"uid": user_id}):
        if r.deck_id in decks:
            decks[r.deck_id].cartes[cle(corrections.get(r.card_name, r.card_name))] = r.card_name
    return list(decks.values())


def _taux(session, commandants: Iterable[str]) -> dict[str, dict[str, dict]]:
    """Les statistiques de chaque commandant. Une paire absente se lit sous celui
    des deux noms qui compte le plus de decks.

    Sous DECKS_MIN decks publics, il n'y en a pas, comme dans « Améliorer » : une
    carte s'annonçait à « +99 points » d'après un seul deck.
    """
    from sqlalchemy import text
    noms = {c: commander_spellings(c) for c in set(commandants) if c}
    corrections = referentiel().corrections
    par_nom: dict[str, dict[str, dict]] = {}
    for r in session.execute(text("""
        SELECT commander, card_name, inclusion_rate, decks_with_card, total_decks
        FROM deck_stat_commander WHERE commander = ANY(:noms)
    """), {"noms": sorted({n for liste in noms.values() for n in liste})}):
        cartes = par_nom.setdefault(r.commander, {})
        k = cle(corrections.get(r.card_name, r.card_name))
        # « Doomsday » et « DOOMSDAY » sont la même carte : le taux de la plus jouée.
        if k in cartes and cartes[k]["inclusion_rate"] >= (r.inclusion_rate or 0.0):
            continue
        cartes[k] = {
            "inclusion_rate": r.inclusion_rate or 0.0,
            "decks_with_card": r.decks_with_card, "total_decks": r.total_decks}

    def decks_connus(nom: str) -> int:
        lignes = par_nom.get(nom)
        return (next(iter(lignes.values()))["total_decks"] or 0) if lignes else -1
    meilleurs = {c: max(liste, key=decks_connus, default="") for c, liste in noms.items()}
    return {c: par_nom[nom] if decks_connus(nom) >= DECKS_MIN else {}
            for c, nom in meilleurs.items()}


def _deplacables(session, cles: Iterable[str]) -> set[str]:
    """Parmi ces cartes, celles qui n'existent qu'en rare ou en mythique."""
    from sqlalchemy import text
    rows = session.execute(text("""
        SELECT n.cle
        FROM unnest(CAST(:cles AS text[])) AS n(cle)
        JOIN scryfall_cards sc ON split_part(sc.normalized_name, ' // ', 1) = n.cle
        JOIN scryfall_card_printings p ON p.card_id = sc.id
        -- Un jeton porte parfois le nom de la carte dont il est la copie, en
        -- commune : jugée sur lui, une rare passait pour facile à racheter.
        WHERE sc.type_line NOT LIKE 'Card%' AND sc.type_line NOT ILIKE '%Token%'
          AND sc.type_line NOT ILIKE '%Land%'
        GROUP BY n.cle
        HAVING bool_or(p.rarity IN ('rare', 'mythic'))
           AND NOT bool_or(p.rarity IN ('common', 'uncommon')
                           AND p.set_code <> ALL(:a_part))
    """), {"cles": sorted(set(cles)), "a_part": list(EDITIONS_A_PART)})
    return {r.cle for r in rows}


def _ecartes(session, user_id: int) -> set[tuple[str, str, str]]:
    from sqlalchemy import text
    return {(cle(r.card_name), cle(r.from_commander), cle(r.to_commander))
            for r in session.execute(text("""
                SELECT card_name, from_commander, to_commander
                FROM user_hidden_moves WHERE user_id = :uid
            """), {"uid": user_id})}


def deplacements(user_id: int, top: int = 60) -> dict:
    """Réponse de /api/deck-moves : les `top` déplacements au plus grand gain."""
    from manamind.db.engine import SessionLocal
    with SessionLocal() as session:
        decks = _decks(session, user_id)
        trouves, comparees, retenus = meilleurs_deplacements(
            decks,
            _taux(session, (deck.commander for deck in decks)),
            _deplacables(session, (carte for deck in decks for carte in deck.cartes)),
            _ecartes(session, user_id))
    return {
        "results": trouves[:top],
        "total": len(trouves),
        "stats": {
            "decks_analyzed": sum(deck.comparable for deck in decks),
            "cards_scanned": comparees,
            # Sans ce compte, tout écarter se lisait « rien n'est mieux employé ailleurs ».
            "dismissed": retenus,
        },
    }
