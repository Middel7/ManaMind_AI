"""
commander_swap.py — Quel autre commandant tirerait le meilleur parti de ce deck ?

Prend une decklist existante de l'utilisateur et classe les commandants selon la
valeur en euros des cartes de la liste qu'ils conserveraient.

Une carte est :
  - « kept »      : son identité couleur est incluse dans celle du commandant
                    ET le commandant la joue dans au moins MIN_INCLUSION % de
                    ses decks, ou c'est lui : il en prend la tête ;
  - « color »     : perdue car hors identité couleur du commandant ;
  - « archetype » : jouable en couleur mais trop rare dans ses decks.

Les cartes « neutres » (terrains de base et cartes jouées dans plus de
STAPLE_THRESHOLD % de tous les decks) sont exclues du score : elles sont
conservées quel que soit le commandant et écraseraient le classement.

Prix, couleurs et taux viennent du référentiel que partagent les trois façons de
trouver un commandant (`card_commander_matcher`).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import NamedTuple

from sqlalchemy import bindparam, text

from manamind.card_commander_matcher import (
    PLANCHER, SEUIL_COURANTE, Carte, Commandant, Referentiel, cle_commandant,
    decks_par_commandant, fiche, illustrations, referentiel,
)
from manamind.commanders import is_commander, split_commanders
from manamind.db.engine import SessionLocal
from manamind.disponibilite import Inventaire, cle

# Seuil (en % de tous les decks) au-delà duquel une carte est considérée
# comme un « staple » neutre, exclu du score.
DEFAULT_STAPLE_THRESHOLD = SEUIL_COURANTE

# Taux d'inclusion minimal (en % des decks du commandant) pour qu'une carte
# compte comme conservée : en dessous, le commandant ne la joue qu'à la marge.
DEFAULT_MIN_INCLUSION = PLANCHER

# Au-delà de ce taux, une carte absente du deck fait partie du socle du
# commandant : elle mérite d'être ajoutée.
MISSING_MIN_INCLUSION = 50.0


# ── Le deck ──────────────────────────────────────────────────────────────────

def load_deck_cards(user_id: int, commander: str,
                    deck_id: str | None = None) -> list[tuple[str, int]]:
    """Cartes du deck de ce commandant, commandant lui-même exclu.

    Le `deck_id` prime quand l'appelant le connaît : deux decks peuvent porter
    le même commandant, et les chercher par nom mélangeait leurs cartes — celles
    qu'ils ont en commun revenaient deux fois dans l'analyse, une fois par deck.

    Le regroupement par nom normalisé ferme la seconde porte : l'unicité de
    `user_deck_cards` porte sur le nom brut, donc deux écritures d'une même
    carte — une importée, une ajoutée à la main — tiennent sur deux lignes.
    Les quantités s'additionnent, la carte reste une.
    """
    with SessionLocal() as sess:
        if deck_id:
            rows = sess.execute(text("""
                SELECT card_name, quantity
                FROM user_deck_cards
                WHERE user_id = :uid AND deck_id = :did
            """), {"uid": user_id, "did": deck_id}).fetchall()
        else:
            rows = sess.execute(text("""
                SELECT card_name, quantity
                FROM user_deck_cards
                WHERE user_id = :uid AND LOWER(TRIM(commander)) = LOWER(TRIM(:cmd))
            """), {"uid": user_id, "cmd": commander}).fetchall()

    # « Minsc & Boo, Timeless Heroes » est une seule carte, que le découpage des
    # paires ne reconnaît pas dans sa propre liste.
    actuel = cle_commandant(commander)
    groupees: dict[str, tuple[str, int]] = {}
    for row in rows:
        name = (row.card_name or "").strip()
        if not name or is_commander(commander, name) or cle_commandant(name) == actuel:
            continue
        affichage, quantite = groupees.get(cle(name), (name, 0))
        groupees[cle(name)] = (affichage, quantite + int(row.quantity or 1))
    return list(groupees.values())


class CarteDuDeck(NamedTuple):
    """Une carte du deck, telle que la connaît le référentiel."""

    nom: str                    # tel que l'écrit le deck : on ne l'y retrouve qu'ainsi
    position: int | None        # None : ni le catalogue ni les statistiques ne la citent
    carte: Carte


def reconnaitre(ref: Referentiel, noms: Iterable[str]) -> list[CarteDuDeck]:
    """Les cartes du deck, une seule fois chacune."""
    connues: dict[int, CarteDuDeck] = {}
    inconnues = []
    for nom in noms:
        position = ref.position(nom)
        if position is None:
            inconnues.append(CarteDuDeck(nom, None, Carte(nom, au_catalogue=False)))
        else:
            connues.setdefault(position, CarteDuDeck(nom, position, ref.cartes[position]))
    return [*connues.values(), *inconnues]


# ── Le classement ────────────────────────────────────────────────────────────

class Candidat(NamedTuple):
    """Ce qu'un commandant garderait des cartes notées du deck."""

    commandant: Commandant
    valeur: float
    affinite: float             # la même valeur, au prorata des taux d'inclusion
    gardees: dict[int, float]   # {position: % de ses decks}


def evaluer(commandant: Commandant, notees: Iterable[CarteDuDeck],
            min_inclusion: float = DEFAULT_MIN_INCLUSION) -> Candidat:
    """Ce que ce commandant garderait : ses couleurs, et assez de ses decks."""
    cartes = {c.position: c.carte for c in notees if c.carte.couleurs <= commandant.couleurs}
    gardees = {}
    for position, taux in commandant.jouees():
        if taux < min_inclusion:
            break
        if position in cartes:
            gardees[position] = taux
    # Un candidat que le deck joue déjà passait pour une perte.
    gardees |= dict.fromkeys(commandant.siennes & cartes.keys(), 100.0)
    prix = {position: cartes[position].prix or 0 for position in gardees}
    return Candidat(commandant, sum(prix.values()),
                    sum(prix[position] * taux / 100 for position, taux in gardees.items()), gardees)


def classer(ref: Referentiel, notees: list[CarteDuDeck], actuel: str | None = None,
            sort: str = "value", max_colors: int = 5,
            min_inclusion: float = DEFAULT_MIN_INCLUSION, min_decks: int = 0) -> list[Candidat]:
    """Les commandants qui garderaient une autre carte qu'eux, du meilleur au moins bon."""
    ecarte = cle_commandant(actuel)
    trouves = [evaluer(commandant, notees, min_inclusion)
               for commandant in ref.commandants.values()
               if commandant.cle != ecarte and len(commandant.couleurs) <= max_colors
               and commandant.decks >= min_decks]

    def rang(c: Candidat) -> tuple:
        note = c.affinite if sort == "affinity" else c.valeur
        return -round(note, 2), -len(c.gardees), -c.commandant.decks, c.commandant.nom
    return sorted((c for c in trouves if c.gardees.keys() - c.commandant.siennes), key=rang)


def manquantes(ref: Referentiel, commandant: Commandant, deck: set[int],
               min_inclusion: float = MISSING_MIN_INCLUSION) -> list[tuple[int, float]]:
    """(position, %) des cartes du socle de ce commandant que le deck n'a pas.

    Les plus chères d'abord : ce sont elles qui pèsent dans la décision. Le
    commandant lui-même et les terrains de base n'en font pas partie.
    """
    presentes = deck | commandant.siennes
    absentes = [(position, taux) for position, taux in commandant.jouees()
                if taux > min_inclusion and position not in presentes
                and not ref.cartes[position].terrain_de_base]
    return sorted(absentes, key=lambda c: (-(ref.cartes[c[0]].prix or 0), -c[1],
                                           ref.cartes[c[0]].nom))


_TAUX_SQL = text("""
    SELECT card_name, inclusion_rate FROM deck_stat_commander
    WHERE commander = :commandant AND card_name IN :noms
""").bindparams(bindparam("noms", expanding=True))


def _taux_exacts(session, ref: Referentiel, commandant: Commandant,
                 positions: Iterable[int]) -> dict[int, float]:
    """{position: %} des cartes jouées à la marge, que le référentiel ne garde pas."""
    noms = {nom: position for position in positions
            for nom in ref.ecritures(ref.cartes[position].nom)}
    if not noms:
        return {}
    taux: dict[int, float] = {}
    for ligne in session.execute(_TAUX_SQL, {"commandant": commandant.cite, "noms": list(noms)}):
        position = noms[ligne.card_name]
        taux[position] = max(taux.get(position, 0.0), ligne.inclusion_rate)
    return taux


# ── La réponse ───────────────────────────────────────────────────────────────

def _valeur(cartes: Iterable[Carte]) -> float:
    return round(sum(carte.prix or 0 for carte in cartes), 2)


def suggest_swaps(
    user_id: int,
    commander: str | None,
    top: int = 10,
    staple_threshold: float = DEFAULT_STAPLE_THRESHOLD,
    sort: str = "value",
    max_colors: int = 5,
    min_inclusion: float = DEFAULT_MIN_INCLUSION,
    missing_min_inclusion: float = MISSING_MIN_INCLUSION,
    deck_id: str | None = None,
    min_decks: int = 0,
    candidate: str | None = None,
) -> dict:
    """
    Classe les commandants alternatifs pour le deck de `commander`.

    sort="value"    : valeur EUR conservée (les identités 5 couleurs dominent,
                      puisqu'elles ne perdent aucune carte pour raison de couleur) ;
    sort="affinity" : même valeur pondérée par le taux d'inclusion réel, ce qui
                      remonte les commandants qui jouent vraiment ces cartes.
    max_colors      : nombre maximum de couleurs de l'identité du candidat ;
    min_inclusion   : taux d'inclusion minimal (%) pour qu'une carte compte
                      comme conservée, PLANCHER au moins ;
    missing_min_inclusion : taux d'inclusion au-delà duquel une carte absente
                      du deck fait partie de ce qu'il faudrait y ajouter ;
    min_decks       : écarter les commandants connus par moins de decks. Un seul
                      deck donne 100 % à toutes ses cartes, et neuf premières
                      places sur dix au classement par affinité ;
    candidate       : ne rendre que ce commandant, hors classement, avec le
                      détail de ses cartes : gardées, perdues, à ajouter.

    Retourne un dict prêt à sérialiser (voir le router commander_swap).
    """
    sort = "affinity" if sort == "affinity" else "value"
    ref = referentiel()
    deck = reconnaitre(ref, (nom for nom, _ in load_deck_cards(user_id, commander or "", deck_id)))
    notees = [c for c in deck if not c.carte.courante(staple_threshold)]
    neutres = [c.carte for c in deck if c.carte.courante(staple_threshold)]
    valeur_notee = _valeur(c.carte for c in notees)

    if candidate:
        voulu = ref.commandant(candidate)
        classes = [evaluer(voulu, notees, min_inclusion)] if voulu else []
    else:
        classes = classer(ref, notees, commander, sort, max_colors, min_inclusion, min_decks)[:top]

    with SessionLocal() as session:
        inventaire = Inventaire.charger(session, user_id)
        mes_decks = decks_par_commandant(session, user_id)
        # Le commandant actuel ne se compare pas, mais le deck l'a : rien à ajouter.
        positions = {c.position for c in deck} | {
            ref.position(nom) for nom in (commander, *split_commanders(commander))}
        lignes = []
        for retenu in classes:
            hors_couleurs = sum(not c.carte.couleurs <= retenu.commandant.couleurs for c in notees)
            absentes = manquantes(ref, retenu.commandant, positions, missing_min_inclusion)
            # Une carte que l'on a déjà, libre, s'ajoute sans rien acheter. Une carte
            # supposée n'est pas déduite, comme dans la Buylist : elle reste à vérifier.
            a_acheter = [ref.cartes[p] for p, _ in absentes
                         if not inventaire.faits(ref.cartes[p].nom).libres]
            ligne = {
                "kept_value": round(retenu.valeur, 2),
                "affinity_value": round(retenu.affinite, 2),
                "kept_pct": round(100 * retenu.valeur / valeur_notee, 1) if valeur_notee else 0.0,
                "kept_count": len(retenu.gardees),
                "lost_color_count": hors_couleurs,
                "lost_archetype_count": len(notees) - len(retenu.gardees) - hors_couleurs,
                "missing_count": len(absentes),
                "missing_value": _valeur(ref.cartes[p] for p, _ in absentes),
                "to_buy_count": len(a_acheter),
                "to_buy_value": _valeur(a_acheter),
            }
            if candidate:
                ligne |= _detail(session, user_id, ref, retenu, notees, absentes,
                                 inventaire, deck_id)
            lignes.append((retenu.commandant, ligne))
        images = illustrations(session, user_id, (nom for c, _ in lignes for nom in c.cartes))

    return {
        "commander":        commander,
        "deck_id":          deck_id,
        "deck_name":        next((d["name"] for decks in mes_decks.values() for d in decks
                                  if d["deck_id"] == deck_id), None),
        "deck_card_count":  len(deck),
        "deck_value":       _valeur(c.carte for c in deck),
        "scored_count":     len(notees),
        "scored_value":     valeur_notee,
        "staple_threshold": staple_threshold,
        "sort":             sort,
        "max_colors":       max_colors,
        "min_inclusion":    min_inclusion,
        "missing_min_inclusion": missing_min_inclusion,
        "staples": [{"name": c.nom, "price": c.prix, "global_frequency": c.frequence}
                    for c in sorted(neutres, key=lambda c: (-(c.prix or 0), c.nom))],
        "unresolved":       [c.nom for c in deck if not c.carte.au_catalogue],
        "no_price_count":   sum(not c.carte.prix for c in notees),
        "collection_known": inventaire.renseignee,
        "candidates":       [{**fiche(commandant, images, mes_decks), **ligne}
                             for commandant, ligne in lignes],
    }


def _detail(session, user_id: int, ref: Referentiel, retenu: Candidat,
            notees: list[CarteDuDeck], absentes: list[tuple[int, float]],
            inventaire: Inventaire, deck_id: str | None) -> dict:
    """Les cartes gardées, perdues et à ajouter d'un candidat, une par une."""
    couleurs = retenu.commandant.couleurs
    perdues = [c for c in notees if c.position not in retenu.gardees]
    listes = {
        "kept": [c for c in notees if c.position in retenu.gardees],
        "color": [c for c in perdues if not c.carte.couleurs <= couleurs],
        "archetype": [c for c in perdues if c.carte.couleurs <= couleurs],
        "missing": [CarteDuDeck(ref.cartes[p].nom, p, ref.cartes[p]) for p, _ in absentes],
    }
    taux = {**_taux_exacts(session, ref, retenu.commandant,
                           (c.position for c in listes["archetype"] if c.position is not None)),
            **retenu.gardees, **dict(absentes)}
    images = illustrations(session, user_id,
                           (c.carte.nom for cartes in listes.values() for c in cartes))

    def lignes(cartes: list[CarteDuDeck]) -> list[dict]:
        rangees = [{
            "card_name": c.nom, "low_price": c.carte.prix, "image_url": images.get(c.carte.nom),
            "inclusion_rate": round(taux.get(c.position, 0.0), 1),
            "game_changer": c.carte.game_changer,
            **inventaire.champs(c.nom, deck_id),
        } for c in cartes]
        return sorted(rangees, key=lambda r: (-(r["low_price"] or 0), r["card_name"]))

    detail = {liste: lignes(cartes) for liste, cartes in listes.items()}
    return {"missing_cards": detail.pop("missing"), "cards": detail}
