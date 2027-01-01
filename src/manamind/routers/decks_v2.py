"""Router des decks — vue enrichie.

Complete /api/moxfield-decks en joignant en une seule requete l'illustration du
commandant, le nombre de cartes, la valeur et la part deja possedee. Les pages
n'ont ainsi pas a interroger l'API carte par carte.
"""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import Response
from mtgdb.db.models.card import normalize_card_name
from sqlalchemy import Row, bindparam, text
from sqlalchemy.orm import Session

from manamind.auth import COOKIE_NAME, get_current_user
from manamind import collection_store, deck_categories, user_decks
from manamind.commander_curve import reference_for
from manamind.commanders import (
    MAX_COMMANDERS, SEPARATOR, commander_names, is_commander, join_commanders, split_commanders,
)
from manamind.db.engine import SessionLocal
from manamind.deck_bracket import (
    BRACKETS, bracket_detail, compatible_game_changers, deck_brackets,
)
from manamind.disponibilite import Inventaire, cle_sql, nom_sql

from ._shared import _json_response

router = APIRouter()

# Au-delà, un nom de deck ne tient plus dans aucun écran. L'import coupe au même
# endroit.
MAX_DECK_NAME = 120

# Impression illustrant une carte : on ecarte les promos, moins representatives.
_ART_SQL = """
    LEFT JOIN LATERAL (
        SELECT p.scryfall_id, p.image_small, p.image_normal, p.rarity,
               UPPER(p.set_code) AS set_code, p.collector_number
        FROM scryfall_card_printings p
        JOIN scryfall_cards c ON c.id = p.card_id
        LEFT JOIN scryfall_mtg_sets ms ON LOWER(ms.code) = LOWER(p.set_code)
        WHERE c.normalized_name = mm_normalize_name({name_expr})
          AND p.lang = 'en'
        -- L'edition que l'utilisateur a choisie pour cette carte passe avant
        -- tout : le reste n'est qu'un defaut, applique faute de choix.
        -- Les visuels Secret Lair et Marvel Universe passent en dernier : ils
        -- ne representent pas la carte, mais quelques-unes n'existent que la.
        ORDER BY (p.scryfall_id = (
                     SELECT pref.scryfall_id
                     FROM user_preferred_printings pref
                     WHERE pref.user_id = :uid
                       AND pref.card_key = split_part(
                             mm_normalize_name({name_expr}), ' // ', 1)
                 )) DESC NULLS LAST,
                 (p.set_code NOT ILIKE 'sl%%' AND LOWER(p.set_code) NOT IN ('mar', 'lmar', 'pza', 'tle')) DESC,
                 (p.digital IS NOT TRUE) DESC,
                 (p.image_normal IS NOT NULL) DESC,
                 (p.promo IS NOT TRUE) DESC,
                 (COALESCE(ms.set_type, '') NOT IN ('promo', 'memorabilia')) DESC,
                 p.released_at DESC NULLS LAST
        LIMIT 1
    ) art ON TRUE
"""

# Commandant principal d'un deck : celui que l'utilisateur a designe, sinon
# le premier qui n'est pas un Background — la paire s'ecrit par ordre
# alphabetique, et « Acolyte of Bahamut » passerait devant la creature qu'il
# accompagne. Un nom peut porter un « & » : « Minsc & Boo, Timeless Heroes »
# n'est qu'une carte, « Bebop, Skull & Crossbones » a une partenaire. Des
# morceaux voisins, quatre au plus, ne font un nom que si le catalogue le connait.
# Attend l'alias `d` sur user_moxfield_decks.
_LEAD_SQL = """
    LEFT JOIN LATERAL (
        SELECT cmd.name
        FROM (SELECT (regexp_split_to_array(NULLIF(TRIM(d.commander), ''), ' *[&+] *'))[1 : 4]
                     AS names) part
        CROSS JOIN LATERAL generate_series(1, cardinality(part.names)) AS f(pos)
        CROSS JOIN LATERAL generate_series(f.pos, cardinality(part.names)) AS l(pos)
        CROSS JOIN LATERAL (
            SELECT array_to_string(part.names[f.pos : l.pos], ' & ') AS name) cmd
        LEFT JOIN user_deck_lead pick
          ON pick.user_id = d.user_id AND pick.deck_id = d.deck_id
        LEFT JOIN LATERAL (
            SELECT c.type_line FROM scryfall_cards c
            WHERE c.normalized_name = mm_normalize_name(cmd.name)
            LIMIT 1
        ) t ON TRUE
        WHERE f.pos = l.pos OR t.type_line IS NOT NULL
        ORDER BY (f.pos = 1 AND l.pos = cardinality(part.names)) DESC,
                 (LOWER(cmd.name) = LOWER(pick.card_name)) DESC NULLS LAST,
                 (COALESCE(t.type_line, '') ILIKE '%Background%'),
                 f.pos, l.pos DESC
        LIMIT 1
    ) lead ON TRUE
"""

# Prix de reference du projet : la tendance Cardmarket de l'edition la moins
# chere, precalculee par card_min_price. L'impression illustrative
# surevaluerait les cartes reimprimees en premium.
_PRICE_SQL = """
    LEFT JOIN LATERAL (
        SELECT MIN(cmp.price) AS unit_price
        FROM scryfall_cards c2
        JOIN card_min_price cmp ON cmp.card_id = c2.id
        WHERE c2.normalized_name = mm_normalize_name({name_expr})
    ) price ON TRUE
"""

# Les cartes d'un deck, chacune sous le nom que lui donne le catalogue (`nn`).
# « A / B » s'y lit « A // B ». Un recto verso que le deck ne nomme que par sa
# face avant sortait sans image, sans type, sans prix et sans ses jetons : son
# nom complet se cherche à part, pour ne parcourir le catalogue que s'il en reste.
_LISTED_SQL = f"""
    written AS MATERIALIZED (
        SELECT card_name, quantity,
               {nom_sql("card_name")} AS nn
        FROM user_deck_cards
        WHERE user_id = :uid AND deck_id = :did
    ),
    unmatched AS MATERIALIZED (
        SELECT w.nn FROM written w
        WHERE NOT EXISTS (
            SELECT 1 FROM scryfall_cards c WHERE c.normalized_name = w.nn)
    ),
    faces AS MATERIALIZED (
        SELECT u.nn, MIN(c.normalized_name) AS full_name
        FROM unmatched u
        JOIN scryfall_cards c ON split_part(c.normalized_name, ' // ', 1) = u.nn
        WHERE c.normalized_name LIKE '% // %' AND c.type_line NOT LIKE 'Card%'
        GROUP BY u.nn
    ),
    listed AS MATERIALIZED (
        SELECT w.card_name, w.quantity, COALESCE(f.full_name, w.nn) AS nn
        FROM written w
        LEFT JOIN faces f ON f.nn = w.nn
    )
"""


def _user(request: Request) -> dict:
    return get_current_user(mm_token=request.cookies.get(COOKIE_NAME))


def _totals(session: Session, user_id: int, inventaire: Inventaire) -> dict[str, Counter]:
    """Cartes, exemplaires possédés et valeur de chaque deck d'un compte.

    Les noms se rapprochent ici, et non en SQL : tant que PostgreSQL ignore
    combien de lignes a un compte neuf, il compare chaque carte jouée à toute la
    collection, et la liste mettait vingt secondes à s'ouvrir.
    """
    played = session.execute(text("""
        SELECT deck_id, card_name, COALESCE(quantity, 1) AS quantity
        FROM user_deck_cards WHERE user_id = :uid
    """), {"uid": user_id}).fetchall()
    totals: dict[str, Counter] = defaultdict(Counter)
    if not played:
        return totals

    names = {row.card_name: normalize_card_name(row.card_name) for row in played}
    owned = {name: inventaire.faits(name).possedees for name in names}
    # Le prix de référence de chaque nom, au même sens que _PRICE_SQL.
    prices = dict(session.execute(text("""
        SELECT c.normalized_name, MIN(cmp.price)
        FROM scryfall_cards c
        JOIN card_min_price cmp ON cmp.card_id = c.id
        WHERE c.normalized_name IN :names
        GROUP BY 1
    """).bindparams(bindparam("names", expanding=True)), {"names": list(names.values())}).all())

    for row in played:
        totals[row.deck_id].update(
            cards=row.quantity,
            # Autant d'exemplaires que la collection en compte, au plus : une seule
            # Forêt possédée couvrait les trente du deck, et la liste annonçait
            # 100 % là où la fiche disait le contraire.
            owned=min(row.quantity, owned[row.card_name]),
            value=row.quantity * (prices.get(names[row.card_name]) or 0))
    return totals


@router.get("/api/v2/decks")
def api_decks(request: Request) -> Response:
    """Decks de l'utilisateur, avec illustration et taux de possession."""
    user = _user(request)

    with SessionLocal() as session:
        rows = session.execute(text(f"""
            SELECT d.deck_id, d.name, d.commander, d.moxfield_url,
                   COALESCE(d.fetched_at, d.created_at) AS updated_at,
                   d.locally_modified,
                   lead.name AS lead_commander,
                   art.scryfall_id, art.image_small, art.image_normal
            FROM user_moxfield_decks d
            {_LEAD_SQL}
            -- Le commandant principal illustre le deck : la chaîne entière
            -- d'une paire, « A & B », ne désigne aucune carte du catalogue.
            {_ART_SQL.format(name_expr="COALESCE(lead.name, d.commander)")}
            WHERE d.user_id = :uid
            ORDER BY COALESCE(d.fetched_at, d.created_at) DESC NULLS LAST
        """), {"uid": user["id"]}).fetchall()
        inventaire = Inventaire.charger(session, user["id"])
        totals = _totals(session, user["id"], inventaire)
        brackets = deck_brackets(session, user["id"], [row.deck_id for row in rows])

    decks = []
    for row in rows:
        total = totals[row.deck_id]
        cards, owned = total["cards"], total["owned"]
        decks.append({
            "deck_id": row.deck_id,
            "name": row.name or row.commander or "Deck sans nom",
            "commander": row.commander,
            "lead_commander": row.lead_commander,
            "url": row.moxfield_url,
            "card_count": cards,
            "owned_count": owned,
            "owned_ratio": round(owned / cards, 3) if cards else 0,
            # Collection vide : « 0 % en collection » dirait que rien n'est
            # possédé, alors qu'on n'en sait rien.
            "collection_known": inventaire.renseignee,
            "value_eur": round(float(total["value"]), 2),
            "locally_modified": bool(row.locally_modified),
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            "scryfall_id": row.scryfall_id,
            "image_small": row.image_small,
            "image_normal": row.image_normal,
            "bracket": brackets[row.deck_id],
        })

    # Le dernier deck choisi, pour que les ecrans d'analyse s'ouvrent dessus.
    # Il est relu ici plutot que par une requete a part : le selecteur charge
    # deja cette liste, et il lui faut les deux ensemble.
    with SessionLocal() as session:
        last = session.execute(text("""
            SELECT last_deck_id FROM user_profiles WHERE user_id = :uid
        """), {"uid": user["id"]}).scalar()

    known = {d["deck_id"] for d in decks}
    return _json_response({
        "decks": decks,
        # Un deck supprime depuis ne vaut plus d'etre propose.
        "last_deck_id": last if last in known else None,
    })


@router.get("/api/v2/decks/cards-index")
def api_decks_cards_index(request: Request) -> Response:
    """Noms des cartes de chaque deck, pour chercher un deck par son contenu.

    Une vingtaine de decks de cent cartes tiennent en quelques dizaines de
    kilo-octets : la page les charge une fois et filtre ensuite à la frappe,
    sans aller-retour serveur par caractère.
    """
    user = _user(request)
    with SessionLocal() as session:
        rows = session.execute(text("""
            SELECT dc.deck_id, array_agg(dc.card_name ORDER BY dc.card_name) AS cards
            FROM user_deck_cards dc
            WHERE dc.user_id = :uid
              AND EXISTS (
                  SELECT 1 FROM user_moxfield_decks d
                  WHERE d.user_id = dc.user_id AND d.deck_id = dc.deck_id
              )
            GROUP BY dc.deck_id
        """), {"uid": user["id"]}).fetchall()
    return _json_response({"decks": {r.deck_id: list(r.cards or []) for r in rows}})


@router.post("/api/v2/decks/last")
def api_set_last_deck(request: Request, deck_id: str = Body("", embed=True)) -> Response:
    """Retient le deck sur lequel l'utilisateur travaille.

    Les ecrans d'analyse s'ouvrent dessus a la visite suivante, quel que soit
    celui ou le choix a ete fait — et quel que soit l'appareil, la preference
    vivant avec le compte.
    """
    user = _user(request)
    deck_id = deck_id.strip()
    if not deck_id:
        return _json_response({"error": "Aucun deck indiqué."}, status_code=400)

    with SessionLocal() as session:
        owned = session.execute(text("""
            SELECT 1 FROM user_moxfield_decks
            WHERE user_id = :uid AND deck_id = :did
        """), {"uid": user["id"], "did": deck_id}).scalar()
        if not owned:
            return _json_response({"error": "Deck introuvable"}, status_code=404)

        session.execute(text("""
            INSERT INTO user_profiles (user_id, last_deck_id)
            VALUES (:uid, :did)
            ON CONFLICT (user_id) DO UPDATE
              SET last_deck_id = EXCLUDED.last_deck_id, updated_at = NOW()
        """), {"uid": user["id"], "did": deck_id})
        session.commit()

    return _json_response({"ok": True, "last_deck_id": deck_id})


def _commander_cards(session: Session, commander: str | None) -> dict[str, Row | None]:
    """{nom écrit dans la chaîne: sa carte au catalogue, ou None} de chaque commandant.

    Des cartes, et non des morceaux de nom : « Minsc & Boo, Timeless Heroes »
    comptait pour deux.
    """
    def card(name: str) -> Row | None:
        return session.execute(text("""
            SELECT name, color_identity FROM scryfall_cards
            WHERE normalized_name = mm_normalize_name(:name) AND type_line NOT LIKE 'Card%'
            ORDER BY id
            LIMIT 1
        """), {"name": name}).one_or_none()

    # Quatre morceaux couvrent toutes les cartes et toutes les paires du catalogue.
    parts = split_commanders(commander)[:2 * MAX_COMMANDERS]
    spans = {SEPARATOR.join(parts[first:last]) for first in range(len(parts))
             for last in range(first + 1, len(parts) + 1)}
    known = {name: found for name in spans if (found := card(name))}
    return {name: known.get(name) for name in commander_names(SEPARATOR.join(parts), known)}


def _leaders(session: Session, commander: str | None) -> list[str]:
    """Les commandants d'un deck, écrits comme le deck les écrit."""
    return [name for name in _commander_cards(session, commander) if name.lower() != "unknown"]


@router.post("/api/v2/decks")
def api_create_deck(request: Request, commander: str = Body("", embed=True),
                    name: str = Body("", embed=True)) -> Response:
    """Crée un deck autour de son commandant, seule carte de sa liste au départ.

    Il y entre comme à l'import et pour un deck préconstruit : absent de la
    liste, son exemplaire passait pour libre alors que ce deck l'emploie.
    """
    user = _user(request)
    commander = commander.strip()
    if not split_commanders(commander):
        return _json_response({"error": "Choisissez d’abord un commandant."}, status_code=400)

    deck_id = f"new-{uuid.uuid4().hex[:12]}"
    with SessionLocal() as session, session.begin():
        # Un nom que le catalogue ignore est gardé tel quel.
        asked = list(_commander_cards(session, commander).items())[:MAX_COMMANDERS]
        leaders = {card.name if card else written: card for written, card in asked}
        commander = join_commanders(leaders)
        name = name.strip()[:MAX_DECK_NAME] or commander
        user_decks.create_deck_with_cards(
            session, user["id"], deck_id=deck_id, commander=commander, name=name,
            cards=[(leader, 1) for leader in leaders])
    collection_store.invalidate_stats(user["id"])

    # L'identité de couleur des commandants borne ce que le deck peut jouer.
    identity = {color for card in leaders.values() if card for color in card.color_identity or []}
    return _json_response({
        "deck_id": deck_id,
        "commander": commander,
        "name": name,
        "color_identity": [color for color in "WUBRG" if color in identity],
    })


@router.get("/api/v2/decks/{deck_id}")
def api_deck_detail(deck_id: str, request: Request) -> Response:
    """Cartes d'un deck, avec illustration, prix et possession."""
    user = _user(request)

    with SessionLocal() as session:
        deck = session.execute(text(f"""
            SELECT d.deck_id, d.name, d.commander, d.moxfield_url, d.locally_modified,
                   COALESCE(d.fetched_at, d.created_at) AS updated_at,
                   lead.name AS lead_commander
            FROM user_moxfield_decks d
            {_LEAD_SQL}
            WHERE d.user_id = :uid AND d.deck_id = :did
        """), {"uid": user["id"], "did": deck_id}).fetchone()

        if deck is None:
            return _json_response({"error": "Deck introuvable"}, status_code=404)

        rows = session.execute(text(f"""
            WITH {_LISTED_SQL}
            SELECT l.card_name, l.quantity,
                   sc.type_line, sc.mana_cost, sc.mana_value,
                   sc.color_identity, sc.oracle_text,
                   COALESCE(sc.game_changer, false) AS game_changer,
                   art.scryfall_id, art.image_small, art.image_normal,
                   art.rarity, art.set_code, art.collector_number,
                   price.unit_price
            FROM listed l
            LEFT JOIN LATERAL (
                SELECT c.type_line, c.mana_cost, c.mana_value, c.color_identity,
                       c.oracle_text, c.game_changer, c.normalized_name
                FROM scryfall_cards c
                WHERE c.normalized_name = l.nn
                  AND c.type_line NOT LIKE 'Card%'
                ORDER BY (EXISTS (SELECT 1 FROM scryfall_card_printings q WHERE q.card_id = c.id AND q.digital IS NOT TRUE)) DESC, (c.type_line NOT ILIKE '%Token%') DESC, c.id
                LIMIT 1
            ) sc ON TRUE
            {_ART_SQL.format(name_expr="l.nn")}
            {_PRICE_SQL.format(name_expr="l.nn")}
            ORDER BY l.card_name
        """), {"uid": user["id"], "did": deck_id}).fetchall()
        inventaire = Inventaire.charger(session, user["id"])
        bracket = bracket_detail(session, user["id"], deck_id)

    cards = []
    total_value = 0.0
    owned_copies = 0
    total_copies = 0
    for row in rows:
        price = float(row.unit_price) if row.unit_price is not None else None
        quantity = int(row.quantity or 1)
        faits = inventaire.faits(row.card_name)
        total_copies += quantity
        owned_copies += min(faits.possedees, quantity)
        if price:
            total_value += price * quantity
        cards.append({
            "card_name": row.card_name,
            "quantity": quantity,
            **faits.champs(),
            "type_line": row.type_line or "",
            "mana_cost": row.mana_cost or "",
            "mana_value": row.mana_value,
            "color_identity": list(row.color_identity or []),
            "oracle_text": row.oracle_text or "",
            "game_changer": bool(row.game_changer),
            "scryfall_id": row.scryfall_id,
            "image_small": row.image_small,
            "image_normal": row.image_normal,
            "rarity": row.rarity,
            "set_code": row.set_code,
            "collector_number": row.collector_number,
            "unit_price": price,
        })

    return _json_response({
        "deck": {
            "deck_id": deck.deck_id,
            "name": deck.name or deck.commander or "Deck sans nom",
            "commander": deck.commander,
            "lead_commander": deck.lead_commander,
            "url": deck.moxfield_url,
            "locally_modified": bool(deck.locally_modified),
            "updated_at": deck.updated_at.isoformat() if deck.updated_at else None,
            "card_count": total_copies,
            "owned_count": owned_copies,
            "owned_ratio": round(owned_copies / total_copies, 3) if total_copies else 0,
            "value_eur": round(total_value, 2),
            "bracket": bracket,
            # Collection vide : l'écran ne peut pas parler de cartes absentes.
            "collection_known": inventaire.renseignee,
        },
        "cards": cards,
    })


@router.get("/api/v2/game-changers")
def api_game_changers(request: Request, identity: str = Query(""),
                      commander: str = Query("")) -> Response:
    """Game Changers compatibles avec une identité de couleur (« WUB »).

    Classés par taux d'inclusion avec le commandant quand il est donné.
    """
    _user(request)
    colors = [c for c in identity.upper() if c in "WUBRG"]
    with SessionLocal() as session:
        cards = compatible_game_changers(session, colors, commander or None)
    return _json_response({"cards": cards})


@router.get("/api/v2/decks/{deck_id}/categories")
def api_deck_categories(deck_id: str, request: Request) -> Response:
    """Les cartes du deck par catégorie et par coût, face aux decks similaires.

    Les decks similaires sont les decks publics du même commandant. Un
    commandant absent de la base publique n'est pas une erreur : la réponse ne
    porte alors aucune catégorie, et la page montre les rôles du deck à la place.
    """
    user = _user(request)

    with SessionLocal() as session:
        deck = session.execute(text("""
            SELECT d.deck_id, d.name, d.commander
            FROM user_moxfield_decks d
            WHERE d.user_id = :uid AND d.deck_id = :did
        """), {"uid": user["id"], "did": deck_id}).fetchone()

        if deck is None:
            return _json_response({"error": "Deck introuvable"}, status_code=404)

        cards = session.execute(text("""
            SELECT card_name, quantity FROM user_deck_cards
            WHERE user_id = :uid AND deck_id = :did
        """), {"uid": user["id"], "did": deck_id}).fetchall()

        # La forme canonique — les deux noms d'une paire, rangés dans l'ordre —
        # est celle sous laquelle les decks publics sont indexés.
        commander = join_commanders(split_commanders(deck.commander))
        result = deck_categories.analyze(
            session, commander, [(row.card_name, row.quantity) for row in cards])

    return _json_response({
        "deck": {
            "deck_id": deck.deck_id,
            "name": deck.name or deck.commander,
            "commander": deck.commander,
        },
        **result,
    })


@router.post("/api/v2/decks/{deck_id}/commander")
async def api_set_commander(deck_id: str, request: Request) -> Response:
    """Compose les commandants du deck a partir d'une de ses cartes.

    Trois gestes, selon `mode` : « replace » installe la carte comme unique
    commandant (le cas d'un import qui n'a pas su l'identifier, enregistre sous
    « Unknown »), « add » lui adjoint un second — Partner, Background, Doctor's
    companion — et « remove » en retire un.

    Les cartes portent le nom du commandant pour les analyses qui raisonnent
    par commandant : les deux tables doivent changer ensemble, d'ou la
    transaction.
    """
    user = _user(request)
    try:
        body = await request.json()
    except Exception:
        return _json_response({"error": "Corps de requête illisible."}, status_code=400)

    card_name = (body.get("card_name") or "").strip()
    if not card_name:
        return _json_response({"error": "Nom de carte manquant"}, status_code=400)

    mode = (body.get("mode") or "replace").strip().lower()
    if mode not in {"replace", "add", "remove"}:
        return _json_response({"error": "Mode inconnu"}, status_code=400)

    with SessionLocal() as session:
        # La ligne, et non sa valeur : un deck sans commandant existe bel et
        # bien, et c'est ici qu'il en reçoit un.
        deck = session.execute(text("""
            SELECT commander FROM user_moxfield_decks
            WHERE user_id = :uid AND deck_id = :did
        """), {"uid": user["id"], "did": deck_id}).one_or_none()
        if deck is None:
            return _json_response({"error": "Deck introuvable"}, status_code=404)

        existing = _leaders(session, deck.commander)
        if mode == "remove":
            remaining = [n for n in existing if not is_commander(n, card_name)]
            if len(remaining) == len(existing):
                return _json_response(
                    {"error": "Cette carte n’est pas un commandant de ce deck"},
                    status_code=400)
            if not remaining:
                return _json_response(
                    {"error": "Un deck garde au moins un commandant"}, status_code=400)
            leaders = remaining
        else:
            in_deck = session.execute(text(f"""
                SELECT 1 FROM user_deck_cards
                WHERE user_id = :uid AND deck_id = :did
                  AND {cle_sql("card_name")} = {cle_sql(":card")}
            """), {"uid": user["id"], "did": deck_id, "card": card_name}).scalar()
            if not in_deck:
                return _json_response(
                    {"error": "Cette carte ne fait pas partie du deck"}, status_code=400)

            leaders = ([card_name] if mode == "replace" else
                       [*(n for n in existing if not is_commander(n, card_name)), card_name])
            if len(leaders) > MAX_COMMANDERS:
                return _json_response(
                    {"error": f"Un deck ne peut pas avoir plus de {MAX_COMMANDERS} "
                              "commandants"}, status_code=400)
        commander = join_commanders(leaders)

        # Les SELECT ci-dessus ont deja ouvert la transaction : les deux UPDATE
        # y prennent place et sont valides ensemble par le commit final.
        # Le commandant reste ecrit sur les cartes pour les analyses qui
        # raisonnent par commandant, mais il ne les rattache plus au deck.
        session.execute(text("""
            UPDATE user_deck_cards SET commander = :new
            WHERE user_id = :uid AND deck_id = :did
        """), {"uid": user["id"], "did": deck_id, "new": commander})
        session.execute(text("""
            UPDATE user_moxfield_decks SET commander = :new, locally_modified = TRUE
            WHERE user_id = :uid AND deck_id = :did
        """), {"uid": user["id"], "did": deck_id, "new": commander})
        if mode == "add" and existing:
            # La paire se range par ordre alphabétique : « Ajouter en second »
            # faisait parfois du nouveau venu le principal. Un arrière-plan, lui,
            # laisse la place à la créature qu'il accompagne.
            session.execute(text("""
                INSERT INTO user_deck_lead (user_id, deck_id, card_name)
                SELECT CAST(:uid AS INTEGER), CAST(:did AS TEXT), CAST(:name AS TEXT)
                WHERE NOT EXISTS (
                    SELECT 1 FROM scryfall_cards c
                    WHERE c.normalized_name = mm_normalize_name(:name)
                      AND c.type_line LIKE '%Background%')
                ON CONFLICT (user_id, deck_id) DO UPDATE
                  SET card_name = EXCLUDED.card_name, updated_at = NOW()
            """), {"uid": user["id"], "did": deck_id, "name": existing[0]})
        session.commit()

    return _json_response({"ok": True, "commander": commander, "commanders": leaders})


@router.post("/api/v2/decks/{deck_id}/lead")
async def api_set_lead_commander(deck_id: str, request: Request) -> Response:
    """Désigne le commandant principal d'un deck qui en a deux.

    La paire reste écrite telle quelle, par ordre alphabétique, pour les
    statistiques : seul change celui des deux qui illustre le deck et ouvre
    sa liste.
    """
    user = _user(request)
    try:
        body = await request.json()
    except Exception:
        return _json_response({"error": "Corps de requête illisible."}, status_code=400)

    card_name = (body.get("card_name") or "").strip()
    if not card_name:
        return _json_response({"error": "Nom de carte manquant"}, status_code=400)

    with SessionLocal() as session:
        deck = session.execute(text("""
            SELECT commander FROM user_moxfield_decks
            WHERE user_id = :uid AND deck_id = :did
        """), {"uid": user["id"], "did": deck_id}).one_or_none()
        if deck is None:
            return _json_response({"error": "Deck introuvable"}, status_code=404)

        match = next((n for n in _leaders(session, deck.commander)
                      if is_commander(n, card_name)), None)
        if match is None:
            return _json_response(
                {"error": "Cette carte n’est pas un commandant de ce deck"},
                status_code=400)

        session.execute(text("""
            INSERT INTO user_deck_lead (user_id, deck_id, card_name)
            VALUES (:uid, :did, :name)
            ON CONFLICT (user_id, deck_id) DO UPDATE
              SET card_name = EXCLUDED.card_name, updated_at = NOW()
        """), {"uid": user["id"], "did": deck_id, "name": match})
        session.commit()

    return _json_response({"ok": True, "lead_commander": match})


@router.post("/api/v2/decks/{deck_id}/bracket")
async def api_set_bracket(deck_id: str, request: Request) -> Response:
    """Fixe à la main le bracket d'un deck, ou rend la main au calcul.

    `bracket` vaut 1 à 5, ou null pour revenir au bracket calculé.
    """
    user = _user(request)
    try:
        body = await request.json()
    except Exception:
        return _json_response({"error": "Corps de requête illisible."}, status_code=400)

    bracket = body.get("bracket")
    if bracket is not None and (isinstance(bracket, bool) or bracket not in BRACKETS):
        return _json_response(
            {"error": "Le bracket doit être compris entre 1 et 5"}, status_code=400)

    with SessionLocal() as session:
        owned = session.execute(text("""
            SELECT 1 FROM user_moxfield_decks
            WHERE user_id = :uid AND deck_id = :did
        """), {"uid": user["id"], "did": deck_id}).scalar()
        if not owned:
            return _json_response({"error": "Deck introuvable"}, status_code=404)

        if bracket is None:
            session.execute(text("""
                DELETE FROM user_deck_bracket WHERE user_id = :uid AND deck_id = :did
            """), {"uid": user["id"], "did": deck_id})
        else:
            session.execute(text("""
                INSERT INTO user_deck_bracket (user_id, deck_id, bracket)
                VALUES (:uid, :did, :bracket)
                ON CONFLICT (user_id, deck_id) DO UPDATE
                  SET bracket = EXCLUDED.bracket, updated_at = NOW()
            """), {"uid": user["id"], "did": deck_id, "bracket": bracket})

        summary = bracket_detail(session, user["id"], deck_id)
        session.commit()

    return _json_response({"ok": True, "bracket": summary})


@router.get("/api/v2/buylist")
def api_buylist(request: Request, top: int = 100) -> Response:
    """Les cartes à acheter pour compléter ses decks, terrains exclus : les
    plus jouées par le commandant de chaque deck, absentes de ce deck."""
    from manamind.buylist import compute_buylist

    user = _user(request)
    return _json_response(compute_buylist(user["id"], max(1, min(top, 200))))


@router.get("/api/v2/buylist/new")
def api_buylist_new(request: Request) -> Response:
    """Les nouveautés (première impression de moins de six mois) jouées par
    les commandants des decks analysés, absentes de leur deck, de la plus
    jouée à la moins jouée."""
    from manamind.buylist import compute_new_cards

    return _json_response(compute_new_cards(_user(request)["id"]))


@router.get("/api/v2/buylist/hidden")
def api_buylist_hidden(request: Request) -> Response:
    """Cartes que l'utilisateur ne veut plus voir recommandées."""
    from manamind.buylist import list_hidden

    return _json_response({"cards": list_hidden(_user(request)["id"])})


@router.post("/api/v2/buylist/hidden")
async def api_buylist_hide(request: Request) -> Response:
    """Masque une carte de la buylist pour les decks indiqués."""
    from manamind.buylist import hide_card

    user = _user(request)
    try:
        body = await request.json()
    except Exception:
        return _json_response({"error": "Corps de requête illisible."}, status_code=400)
    card_name = (body.get("card_name") or "").strip()
    deck_ids = [str(d) for d in (body.get("deck_ids") or []) if d]
    if not card_name or not deck_ids:
        return _json_response({"error": "Indiquez la carte à masquer et ses decks."},
                              status_code=400)
    return _json_response({"ok": True, "decks": hide_card(user["id"], card_name, deck_ids)})


@router.delete("/api/v2/buylist/hidden")
def api_buylist_restore(request: Request, card_name: str) -> Response:
    """Remet une carte dans les recommandations, pour tous les decks."""
    from manamind.buylist import restore_card

    return _json_response({"ok": True,
                           "restored": restore_card(_user(request)["id"], card_name)})


@router.get("/api/v2/buylist/decks")
def api_buylist_decks(request: Request) -> Response:
    """Decks de l'utilisateur, chacun inclus ou écarté de l'analyse."""
    from manamind.buylist import list_decks

    return _json_response({"decks": list_decks(_user(request)["id"])})


@router.put("/api/v2/buylist/decks")
async def api_buylist_set_decks(request: Request) -> Response:
    """Fixe les decks écartés de l'analyse : `excluded` les liste tous."""
    from manamind.buylist import set_excluded

    user = _user(request)
    try:
        body = await request.json()
    except Exception:
        return _json_response({"error": "Corps de requête illisible."}, status_code=400)
    excluded = body.get("excluded")
    if not isinstance(excluded, list):
        return _json_response({"error": "Indiquez la liste des decks à écarter."}, status_code=400)
    count = set_excluded(user["id"], [str(d) for d in excluded if d])
    return _json_response({"ok": True, "excluded": count})


@router.get("/api/v2/buylist/pinned")
def api_buylist_pinned(request: Request) -> Response:
    """Cartes ajoutées à la main à la buylist, et les decks pour lesquels elles
    l'ont été : aucun si la carte vaut pour tous.

    Lecture légère, sans recalcul de la buylist : les écrans n'en ont besoin
    que pour marquer les cartes déjà ajoutées.
    """
    from manamind.buylist import list_pinned

    pinned = list_pinned(_user(request)["id"])
    return _json_response({"cards": list(pinned), "decks": pinned})


@router.post("/api/v2/buylist/pinned")
async def api_buylist_pin(request: Request) -> Response:
    """Ajoute une carte à la buylist, où elle reste jusqu'à son retrait.

    `decks` : ceux pour lesquels elle y est désormais, aucun si elle vaut pour tous.
    """
    from manamind.buylist import pin_card, pinned_decks

    user = _user(request)
    try:
        body = await request.json()
    except Exception:
        return _json_response({"error": "Corps de requête illisible."}, status_code=400)
    card_name = (body.get("card_name") or "").strip()
    if not card_name:
        return _json_response({"error": "Indiquez le nom de la carte à ajouter."}, status_code=400)
    deck_id = (body.get("deck_id") or "").strip() or None
    name = pin_card(user["id"], card_name, deck_id)
    if name is None:
        return _json_response({"error": f"Carte inconnue : {card_name}"}, status_code=404)
    return _json_response({"ok": True, "card_name": name,
                           "decks": pinned_decks(user["id"], name)})


@router.delete("/api/v2/buylist/pinned")
def api_buylist_unpin(request: Request, card_name: str,
                      deck_id: str | None = None,
                      keep_for: str | None = None) -> Response:
    """Retire de la buylist une carte ajoutée à la main, ou d'un seul deck.

    `keep_for` (identifiants séparés par des virgules) : les decks qui gardent
    la carte quand elle avait été ajoutée sans deck. La réponse donne dans `decks`
    ceux qui l'attendent encore, null si elle a quitté la buylist.
    """
    from manamind.buylist import pinned_decks, unpin_card

    user = _user(request)
    keep = [d for d in (keep_for or "").split(",") if d.strip()]
    removed = unpin_card(user["id"], card_name, deck_id or None, keep or None)
    return _json_response({"ok": True, "removed": removed,
                           "decks": pinned_decks(user["id"], card_name)})


@router.get("/api/v2/hidden-moves")
def api_hidden_moves(request: Request) -> Response:
    """Deplacements que l'utilisateur a ecartes, les plus recents d'abord."""
    user = _user(request)
    with SessionLocal() as session:
        rows = session.execute(text("""
            SELECT id, card_name, from_commander, to_commander, hidden_at
            FROM user_hidden_moves
            WHERE user_id = :uid
            ORDER BY hidden_at DESC, id DESC
        """), {"uid": user["id"]}).fetchall()

    return _json_response({"moves": [
        {
            "id": r.id,
            "card_name": r.card_name,
            "from_commander": r.from_commander,
            "to_commander": r.to_commander,
            "hidden_at": r.hidden_at.isoformat() if r.hidden_at else None,
        }
        for r in rows
    ]})


@router.post("/api/v2/hidden-moves")
async def api_hide_move(request: Request) -> Response:
    """Ecarte un deplacement : il ne sera plus propose."""
    user = _user(request)
    try:
        body = await request.json()
    except Exception:
        return _json_response({"error": "Corps de requête illisible."}, status_code=400)

    card = (body.get("card_name") or "").strip()
    origin = (body.get("from_commander") or "").strip()
    target = (body.get("to_commander") or "").strip()
    if not (card and origin and target):
        return _json_response(
            {"error": "Carte, deck de départ ou deck d’arrivée non précisé."},
            status_code=400)

    with SessionLocal() as session:
        session.execute(text("""
            INSERT INTO user_hidden_moves (user_id, card_name, from_commander, to_commander)
            VALUES (:uid, :card, :origin, :target)
            ON CONFLICT (user_id, card_name, from_commander, to_commander) DO NOTHING
        """), {"uid": user["id"], "card": card, "origin": origin, "target": target})
        session.commit()

    return _json_response({"ok": True})


@router.delete("/api/v2/hidden-moves/{move_id}")
def api_restore_move(move_id: int, request: Request) -> Response:
    """Remet un deplacement dans les suggestions."""
    user = _user(request)
    with SessionLocal() as session:
        result = session.execute(text("""
            DELETE FROM user_hidden_moves WHERE id = :mid AND user_id = :uid
        """), {"mid": move_id, "uid": user["id"]})
        session.commit()
    if not result.rowcount:
        return _json_response({"error": "Suggestion introuvable"}, status_code=404)
    return _json_response({"ok": True})


def _missing(rows: list[Row], inventaire: Inventaire) -> list[dict]:
    """Les exemplaires qu'il manque pour tenir chaque ligne d'un deck.

    Le compte de la liste et de la fiche : trente Forêts dont une seule est
    possédée en réclament vingt-neuf, et leur somme est « N manquantes ».
    """
    missing = []
    for row in rows:
        lacking = int(row.quantity or 1) - inventaire.faits(row.card_name).possedees
        if lacking > 0:
            missing.append({
                "card_name": row.card_name,
                "quantity": lacking,
                "unit_price": float(row.unit_price) if row.unit_price is not None else None,
            })
    return missing


@router.get("/api/v2/decks/{deck_id}/missing")
def api_deck_missing(deck_id: str, request: Request) -> Response:
    """Ce qu'il manque à la collection pour tenir le deck, le plus cher d'abord."""
    user = _user(request)

    with SessionLocal() as session:
        exists = session.execute(text(
            "SELECT 1 FROM user_moxfield_decks WHERE user_id = :uid AND deck_id = :did"
        ), {"uid": user["id"], "did": deck_id}).scalar()
        if not exists:
            return _json_response({"error": "Deck introuvable"}, status_code=404)

        rows = session.execute(text(f"""
            WITH {_LISTED_SQL}
            SELECT l.card_name, l.quantity, price.unit_price
            FROM listed l
            {_PRICE_SQL.format(name_expr="l.nn")}
            ORDER BY price.unit_price DESC NULLS LAST, l.card_name
        """), {"uid": user["id"], "did": deck_id}).fetchall()
        missing = _missing(rows, Inventaire.charger(session, user["id"]))

    total = sum(item["unit_price"] * item["quantity"]
                for item in missing if item["unit_price"])
    return _json_response({"missing": missing, "total_eur": round(total, 2)})


# Jetons qu'une liste met en jeu. La reponse vient du catalogue, pas du texte
# d'oracle : « create a 1/1 white Soldier creature token » ne dit pas lequel des
# trois jetons Soldier 1/1 blancs de Scryfall est le bon, alors que le champ
# all_parts le nomme. scryfall_card_parts porte cette liaison.
#
# La cle d'un jeton est l'oracle_id du jeton, et non l'impression citee : un
# meme Tresor est reference par autant d'impressions qu'il a d'editions, et il
# ne doit paraitre qu'une fois. Repli sur le nom en minuscules quand
# l'impression citee manque du catalogue.
_DECK_TOKENS_SQL = f"""
    WITH {_LISTED_SQL},
    -- Un LATERAL par carte, et non une jointure large : un nom normalise peut
    -- designer a la fois une carte et un jeton du meme nom (Clue, Treasure),
    -- et c'est la carte qu'il faut retenir. Le meme depart que le detail du deck.
    cartes AS (
        SELECT l.card_name, sc.id AS card_id
        FROM listed l
        JOIN LATERAL (
            SELECT c.id FROM scryfall_cards c
            WHERE c.normalized_name = l.nn
              AND c.type_line NOT LIKE 'Card%%'
            ORDER BY (EXISTS (SELECT 1 FROM scryfall_card_printings q WHERE q.card_id = c.id AND q.digital IS NOT TRUE)) DESC, (c.type_line NOT ILIKE '%%Token%%') DESC, c.id
            LIMIT 1
        ) sc ON TRUE
    ),
    liaisons AS (
        SELECT ca.card_name, p.part_scryfall_id, p.part_name, p.part_type_line
        FROM cartes ca
        JOIN scryfall_card_parts p
          ON p.card_id = ca.card_id AND p.component = 'token'
    )
    SELECT COALESCE(tc.oracle_id, LOWER(l.part_name)) AS token_key,
           COALESCE(tc.name, l.part_name) AS name,
           COALESCE(tc.type_line, l.part_type_line) AS type_line,
           tc.power, tc.toughness, tc.colors,
           array_agg(DISTINCT l.card_name) AS sources
    FROM liaisons l
    LEFT JOIN scryfall_card_printings pp ON pp.scryfall_id = l.part_scryfall_id
    LEFT JOIN scryfall_cards tc ON tc.id = pp.card_id
    GROUP BY 1, 2, 3, tc.power, tc.toughness, tc.colors
    ORDER BY 2
"""


def _deck_existe(session, user_id: int, deck_id: str) -> bool:
    return session.execute(text("""
        SELECT 1 FROM user_moxfield_decks WHERE user_id = :uid AND deck_id = :did
    """), {"uid": user_id, "did": deck_id}).first() is not None


@router.get("/api/v2/decks/{deck_id}/tokens")
def api_deck_tokens(deck_id: str, request: Request) -> Response:
    """Jetons que le deck met en jeu, et ceux deja mis de cote."""
    user = _user(request)

    with SessionLocal() as session:
        if not _deck_existe(session, user["id"], deck_id):
            return _json_response({"error": "Deck introuvable"}, status_code=404)

        requis = session.execute(
            text(_DECK_TOKENS_SQL), {"uid": user["id"], "did": deck_id}).fetchall()
        possedes = session.execute(text("""
            SELECT token_key, token_name, token_type_line, quantity
            FROM user_deck_tokens
            WHERE user_id = :uid AND deck_id = :did
        """), {"uid": user["id"], "did": deck_id}).fetchall()

    ajoutes = {row.token_key: row for row in possedes}
    tokens = []
    for row in requis:
        possede = ajoutes.pop(row.token_key, None)
        tokens.append({
            "key": row.token_key,
            "name": row.name,
            "type_line": row.type_line or "",
            "power": row.power,
            "toughness": row.toughness,
            "colors": list(row.colors or []),
            "sources": list(row.sources or []),
            "added": possede is not None,
            "quantity": int(possede.quantity) if possede else 0,
        })

    # Ce qui reste dans `ajoutes` a ete mis de cote puis n'est plus reclame par
    # aucune carte — un jeton ajoute a la main, ou la carte qui l'appelait a
    # quitte le deck. Le taire ferait disparaitre une ligne que l'utilisateur a
    # creee, sans qu'il puisse la retirer.
    extras = [
        {
            "key": row.token_key,
            "name": row.token_name,
            "type_line": row.token_type_line or "",
            "power": None,
            "toughness": None,
            "colors": [],
            "sources": [],
            "added": True,
            "quantity": int(row.quantity),
        }
        for row in sorted(ajoutes.values(), key=lambda r: r.token_name.lower())
    ]

    return _json_response({
        "tokens": tokens,
        "extras": extras,
        "added_count": sum(1 for t in tokens if t["added"]) + len(extras),
        "missing_count": sum(1 for t in tokens if not t["added"]),
    })


@router.post("/api/v2/decks/{deck_id}/tokens")
async def api_add_deck_token(deck_id: str, request: Request) -> Response:
    """Met un jeton de cote pour ce deck."""
    user = _user(request)
    try:
        body = await request.json()
    except Exception:
        return _json_response({"error": "Corps de requête illisible."}, status_code=400)

    key = (body.get("key") or "").strip()
    name = (body.get("name") or "").strip()
    type_line = (body.get("type_line") or "").strip() or None
    if not (key and name):
        return _json_response({"error": "Jeton non précisé."}, status_code=400)

    try:
        quantity = int(body.get("quantity") or 1)
    except (TypeError, ValueError):
        return _json_response({"error": "La quantité doit être un nombre entier."}, status_code=400)
    # Bornee : la colonne est un smallint, et aucune partie ne demande mille
    # exemplaires du meme jeton.
    quantity = max(1, min(quantity, 99))

    with SessionLocal() as session:
        if not _deck_existe(session, user["id"], deck_id):
            return _json_response({"error": "Deck introuvable"}, status_code=404)
        session.execute(text("""
            INSERT INTO user_deck_tokens
                (user_id, deck_id, token_key, token_name, token_type_line, quantity)
            VALUES (:uid, :did, :key, :name, :type_line, :qty)
            ON CONFLICT (user_id, deck_id, token_key) DO UPDATE
               SET quantity = :qty,
                   token_name = EXCLUDED.token_name,
                   token_type_line = EXCLUDED.token_type_line
        """), {"uid": user["id"], "did": deck_id, "key": key, "name": name,
               "type_line": type_line, "qty": quantity})
        session.commit()

    return _json_response({"ok": True, "quantity": quantity})


@router.delete("/api/v2/decks/{deck_id}/tokens/{token_key:path}")
def api_drop_deck_token(deck_id: str, token_key: str, request: Request) -> Response:
    """Retire un jeton mis de cote."""
    user = _user(request)
    with SessionLocal() as session:
        result = session.execute(text("""
            DELETE FROM user_deck_tokens
            WHERE user_id = :uid AND deck_id = :did AND token_key = :key
        """), {"uid": user["id"], "did": deck_id, "key": token_key})
        session.commit()
    if not result.rowcount:
        return _json_response({"error": "Jeton introuvable"}, status_code=404)
    return _json_response({"ok": True})


@router.get("/api/v2/stats/mana-curve")
def api_commander_mana_curve(
    request: Request,
    commander: str = Query(..., min_length=1, max_length=200),
) -> Response:
    """Courbe et cout moyen des decks publics jouant ce commandant.

    Sert de point de comparaison aux ecrans qui montrent la courbe d'un deck.
    Un commandant absent de la base publique n'est pas une erreur : la page
    s'en passe et n'affiche que le cout du deck.
    """
    _user(request)

    # La forme canonique — les deux noms d'une paire, ranges dans l'ordre — est
    # celle sous laquelle les decks publics sont indexes.
    name = join_commanders(split_commanders(commander))
    reference = reference_for(name)
    if reference is None:
        return _json_response({"reference": None})

    return _json_response({"reference": reference})
