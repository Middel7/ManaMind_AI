"""Router collection — routes /api/collection*, /api/cards/*, /api/commander-*."""
from __future__ import annotations

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, Response

from manamind.auth import COOKIE_NAME, get_current_user
from manamind.card_commander_matcher import (
    SEUIL_COURANTE, chercher_commandants, commandants_de_la_collection, composition,
    suggest_commanders,
)
from manamind.db.engine import SessionLocal
from manamind.deck_import.catalogue import fold
from manamind.routers._shared import _json_response
from manamind.routers.collection_v2 import _motif, _saisie

router = APIRouter()


@router.get("/api/cards/search")
def search_cards(
    q: str = Query(default="", description="Texte à rechercher dans le nom des cartes"),
    limit: int = Query(default=100, ge=1, le=100),
) -> JSONResponse:
    """
    Recherche de cartes par nom (contains, case-insensitive).
    Retourne au maximum 100 résultats triés par nom.
    Requiert que la base PostgreSQL soit configurée (.env) et que l'import ait été lancé.
    """
    from sqlalchemy import func, select
    from sqlalchemy.orm import aliased
    try:
        from src.manamind.db.engine import SessionLocal
        from src.manamind.db.models.card import Card
        from src.manamind.db.models.card_price import CardPrice
        from src.manamind.db.models.card_printing import CardPrinting
        _DB_AVAILABLE = SessionLocal is not None
    except Exception:
        SessionLocal = None
        Card = None
        CardPrinting = None
        CardPrice = None
        _DB_AVAILABLE = False

    if not _DB_AVAILABLE:
        return JSONResponse(
            {
                "error": (
                    "Base de données non configurée. "
                    "Crée un fichier .env avec DATABASE_URL, puis copie le "
                    "catalogue Magic avec ./deploy/pull_catalogue.sh "
                    "(il appartient au dépôt MTG-DB, pas à ManaMind)."
                )
            },
            status_code=503,
        )

    q = q.strip()
    if len(q) < 2:
        return JSONResponse({"cards": [], "total": 0, "query": q})

    try:
        with SessionLocal() as session:
            # scryfall_card_prices est un historique : une ligne par impression
            # ET PAR JOUR, jamais purgée. Sans filtre de date, les deux
            # sous-requêtes ci-dessous balayaient tout l'historique et
            # renvoyaient un minimum et un maximum HISTORIQUES — le prix affiché
            # était le plus bas jamais relevé, et « la plus belle carte » celle
            # qui avait été la plus chère un jour, l'écart avec la cote réelle
            # se creusant à chaque import quotidien.
            #
            # Ne retenir que le dernier relevé ne coûte rien en couverture :
            # 92 501 impressions y figurent, contre 92 509 sur tout
            # l'historique, soit huit de moins. Et le balayage passe de
            # 4 042 204 lignes à 92 501 (mesuré le 20/09/2026).
            dernier_releve = select(func.max(CardPrice.date)).scalar_subquery()

            # Sous-requête 1a : rang de chaque impression par prix EUR décroissant
            # row_number() = 1 → impression la plus chère de la carte
            expensive_rank_subq = (
                select(
                    CardPrinting.card_id,
                    CardPrinting.id.label("pid"),
                    CardPrinting.image_normal,
                    CardPrinting.scryfall_uri,
                    func.row_number().over(
                        partition_by=CardPrinting.card_id,
                        order_by=CardPrice.price.desc().nulls_last(),
                    ).label("rn"),
                )
                .join(CardPrice, CardPrinting.id == CardPrice.printing_id)
                .where(
                    CardPrice.currency == "eur",
                    CardPrice.price_type == "regular",
                    CardPrice.price > 0,
                    CardPrice.date == dernier_releve,
                )
                .subquery()
            )
            expensive_printing_subq = (
                select(
                    expensive_rank_subq.c.card_id,
                    expensive_rank_subq.c.image_normal,
                    expensive_rank_subq.c.scryfall_uri,
                )
                .where(expensive_rank_subq.c.rn == 1)
                .subquery()
            )

            # Sous-requête 1b : première impression (fallback si aucun prix disponible)
            first_printing_subq = (
                select(
                    CardPrinting.card_id,
                    func.min(CardPrinting.id).label("pid"),
                )
                .group_by(CardPrinting.card_id)
                .subquery()
            )
            FallbackPrinting = aliased(CardPrinting)

            # Sous-requête 2 : prix EUR minimum (le moins cher) parmi toutes les impressions
            price_subq = (
                select(
                    CardPrinting.card_id,
                    func.min(CardPrice.price).label("eur_price"),
                )
                .join(CardPrice, CardPrinting.id == CardPrice.printing_id)
                .where(
                    CardPrice.currency == "eur",
                    CardPrice.price_type == "regular",
                    CardPrice.price > 0,
                    CardPrice.date == dernier_releve,
                )
                .group_by(CardPrinting.card_id)
                .subquery()
            )

            stmt = (
                select(
                    Card,
                    func.coalesce(
                        expensive_printing_subq.c.image_normal,
                        FallbackPrinting.image_normal,
                    ).label("image_normal"),
                    func.coalesce(
                        expensive_printing_subq.c.scryfall_uri,
                        FallbackPrinting.scryfall_uri,
                    ).label("scryfall_uri"),
                    price_subq.c.eur_price,
                )
                .outerjoin(expensive_printing_subq, Card.id == expensive_printing_subq.c.card_id)
                .outerjoin(first_printing_subq, Card.id == first_printing_subq.c.card_id)
                .outerjoin(FallbackPrinting, FallbackPrinting.id == first_printing_subq.c.pid)
                .outerjoin(price_subq, Card.id == price_subq.c.card_id)
                # ilike = ILIKE PostgreSQL : case-insensitive, paramétré → pas d'injection SQL
                .where(Card.name.ilike(f"%{q}%"), Card.type_line.notlike("Card%"))
                # Tri par popularité méta (1 = plus populaire), sans rank en dernier
                .order_by(Card.edhrec_rank.asc().nulls_last(), Card.name)
                .limit(limit)
            )

            rows = session.execute(stmt).all()

            cards = []
            for card, image_normal, scryfall_uri, eur_price in rows:
                oracle_text = card.oracle_text or ""
                if len(oracle_text) > 280:
                    oracle_text = oracle_text[:280] + "…"

                cards.append({
                    "name": card.name,
                    "mana_cost": card.mana_cost,
                    "type_line": card.type_line,
                    "oracle_text": oracle_text,
                    "legal_commander": card.legal_commander,
                    "colors": card.colors or [],
                    "edhrec_rank": card.edhrec_rank,
                    "eur_price": float(eur_price) if eur_price is not None else None,
                    "image_normal": image_normal,
                    "scryfall_uri": scryfall_uri,
                })

            return JSONResponse({"cards": cards, "total": len(cards), "query": q})

    except Exception as exc:
        return JSONResponse(
            {"error": f"Erreur base de données : {exc}"},
            status_code=500,
        )


@router.get("/api/cards/image")
async def card_image(
    name: str = Query(..., description="Nom exact ou approché de la carte"),
) -> JSONResponse:
    """
    Retourne l'URL de l'image normale d'une carte.
    Cherche d'abord dans la DB locale, puis appelle Scryfall côté serveur (pas de CORS).
    """
    import httpx
    try:
        from src.manamind.db.engine import SessionLocal
        from src.manamind.db.models.card import Card
        from src.manamind.db.models.card_printing import CardPrinting
        from sqlalchemy import select
        _DB_AVAILABLE = SessionLocal is not None
    except Exception:
        SessionLocal = None
        Card = None
        CardPrinting = None
        _DB_AVAILABLE = False

    name = name.strip()

    # Scryfall (côté serveur → pas de CORS) — source unique pour image + colors + booster
    try:
        async with httpx.AsyncClient(timeout=6) as client:
            resp = await client.get(
                "https://api.scryfall.com/cards/named",
                params={"fuzzy": name},
                headers={"Accept": "application/json"},
            )
            if resp.status_code == 200:
                data = resp.json()
                url = (
                    data.get("image_uris", {}).get("normal")
                    or (data.get("card_faces") or [{}])[0].get("image_uris", {}).get("normal")
                )
                colors = data.get("color_identity") or data.get("colors") or []
                rarity = data.get("rarity", "")
                set_code = data.get("set", "").upper()
                if url:
                    return _json_response({"url": url, "colors": colors, "rarity": rarity, "set": set_code})
    except Exception:
        pass

    # Fallback DB locale (image uniquement, pas de metadata couleur)
    if _DB_AVAILABLE:
        try:
            from sqlalchemy import select
            with SessionLocal() as session:
                stmt = (
                    select(CardPrinting.image_normal)
                    .join(Card, Card.id == CardPrinting.card_id)
                    .where(
                        Card.name.ilike(name),
                        CardPrinting.image_normal.isnot(None),
                        CardPrinting.lang == "en",
                    )
                    .limit(1)
                )
                row = session.execute(stmt).first()
                if row and row[0]:
                    return _json_response({"url": row[0], "colors": [], "booster": None})
        except Exception:
            pass

    return _json_response({"url": None}, status_code=404)


@router.get("/api/cards/price")
def get_card_price(
    name: str = Query(..., description="Nom exact de la carte (anglais)"),
) -> JSONResponse:
    """
    Retourne le prix EUR minimum (regular) de la carte parmi toutes ses impressions.
    Cherche d'abord en DB, puis fallback Scryfall.
    """
    try:
        from src.manamind.db.engine import SessionLocal
        from src.manamind.db.models.card import Card
        from src.manamind.db.models.card_price import CardPrice
        from src.manamind.db.models.card_printing import CardPrinting
        from sqlalchemy import func, select
        _DB_AVAILABLE = SessionLocal is not None
    except Exception:
        SessionLocal = None
        Card = None
        CardPrinting = None
        CardPrice = None
        _DB_AVAILABLE = False

    if _DB_AVAILABLE:
        try:
            with SessionLocal() as session:
                stmt = (
                    select(func.min(CardPrice.price))
                    .join(CardPrinting, CardPrinting.id == CardPrice.printing_id)
                    .join(Card, Card.id == CardPrinting.card_id)
                    .where(
                        Card.name.ilike(name),
                        CardPrice.currency == "eur",
                        CardPrice.price_type == "regular",
                        CardPrice.price > 0,
                    )
                )
                row = session.execute(stmt).first()
                if row and row[0] is not None:
                    return _json_response({"price": float(row[0]), "currency": "EUR"})
        except Exception:
            pass

    return _json_response({"price": None, "currency": "EUR"})


@router.get("/api/cards/autocomplete")
def autocomplete_cards(
    q: str = Query(default="", description="Préfixe à rechercher"),
    limit: int = Query(default=8, ge=1, le=20),
) -> JSONResponse:
    """
    Autocomplete sur les noms de cartes (starts-with, case-insensitive).
    Cherche dans Card.name (anglais) ET CardPrinting.printed_name (toutes langues).
    Retourne les noms anglais canoniques dédupliqués.
    """
    try:
        from src.manamind.db.engine import SessionLocal
        from src.manamind.db.models.card import Card
        from src.manamind.db.models.card_printing import CardPrinting
        from sqlalchemy import select
        _DB_AVAILABLE = SessionLocal is not None
    except Exception:
        SessionLocal = None
        Card = None
        CardPrinting = None
        _DB_AVAILABLE = False

    if not _DB_AVAILABLE:
        return _json_response({"names": []})

    q = q.strip()
    if len(q) < 2:
        return _json_response({"names": []})

    try:
        with SessionLocal() as session:
            # Noms anglais commençant par q
            en_stmt = (
                select(Card.name)
                .where(Card.name.ilike(f"{q}%"), Card.type_line.notlike("Card%"))
                .order_by(Card.edhrec_rank.asc().nulls_last(), Card.name)
                .limit(limit)
            )
            en_names = [row[0] for row in session.execute(en_stmt).all()]

            # Noms traduits commençant par q → récupérer le nom anglais canonique
            tr_stmt = (
                select(Card.name)
                .join(CardPrinting, Card.id == CardPrinting.card_id)
                .where(
                    CardPrinting.printed_name.isnot(None),
                    CardPrinting.printed_name.ilike(f"{q}%"),
                    # Cartes d'art (« Card // Card ») : hors du projet.
                    Card.type_line.notlike("Card%"),
                )
                .order_by(Card.edhrec_rank.asc().nulls_last(), Card.name)
                .limit(limit)
            )
            tr_names = [row[0] for row in session.execute(tr_stmt).all()]

            # Fusionner en conservant l'ordre et dédupliquer
            seen: set[str] = set()
            names: list[str] = []
            for name in en_names + tr_names:
                if name not in seen:
                    seen.add(name)
                    names.append(name)
                if len(names) >= limit:
                    break

            return _json_response({"names": names})

    except Exception as exc:
        return _json_response({"names": [], "error": str(exc)})


@router.get("/api/collection-suggest")
def api_collection_suggest(
    request: Request,
    # Jusqu'à 300 : le filtre « Libres » des résultats en garde 42, et les
    # cartes d'extensions ouvertes, mêlées au classement, en prennent leur part.
    top: int = Query(default=40, ge=1, le=300),
    commander: str | None = Query(default=None),
) -> JSONResponse:
    """
    Analyse la collection et les decks de l'utilisateur,
    et retourne les cartes disponibles ayant le meilleur taux d'inclusion.
    """
    from manamind.auth import get_current_user, COOKIE_NAME
    user = get_current_user(mm_token=request.cookies.get(COOKIE_NAME))
    from manamind.collection_advisor import suggest_from_collection_for_user
    result = suggest_from_collection_for_user(user["id"], top_n=top, commander_filter=commander or None)
    return _json_response(result)


@router.get("/api/deck-composition")
def api_deck_composition(
    request: Request,
    commander: str = Query(...),
) -> JSONResponse:
    """
    Retourne la composition par type du deck personnel et la moyenne méta
    pour le commandant donné.
    """
    from manamind.auth import get_current_user, COOKIE_NAME
    user = get_current_user(mm_token=request.cookies.get(COOKIE_NAME))
    from manamind.collection_advisor import compute_deck_composition_for_user
    result = compute_deck_composition_for_user(user["id"], commander)
    return _json_response(result)


@router.get("/api/deck-moves")
def api_deck_moves(
    request: Request,
    top: int = Query(default=60, ge=1, le=100),
) -> JSONResponse:
    """
    Retourne les cartes présentes dans un deck mais qui auraient un meilleur taux
    d'inclusion dans un autre deck du même joueur, classées par gain décroissant.
    """
    from manamind.auth import get_current_user, COOKIE_NAME
    user = get_current_user(mm_token=request.cookies.get(COOKIE_NAME))
    from manamind.deplacements import deplacements
    return _json_response(deplacements(user["id"], top))


@router.get("/api/deck-trim")
def api_deck_trim(
    request: Request,
    deck: str = Query(default="", description="Identifiant du deck"),
    commander: str = Query(default="", description="Son commandant, faute d'identifiant"),
) -> JSONResponse:
    """
    Retourne les cartes d'un deck, de la plus facile à retirer à la plus solide.

    L'ordre est celui de /api/v2/decks/{deck_id}/recommendations, qui le justifie
    carte par carte. Sans deck public auquel comparer, la liste est vide et
    `error` dit pourquoi.
    """
    from manamind.recommandations import analyser, retraits
    from manamind.user_decks import resolve_deck

    user = _user(request)
    vise = resolve_deck(user["id"], deck.strip() or None, commander.strip())
    with SessionLocal() as session:
        analyse = analyser(session, user["id"], vise[0]) if vise else None
    if analyse is None:
        return _json_response({"error": "Deck introuvable"}, status_code=404)

    ligne, situe = analyse
    total = situe.reference.decks
    return _json_response({
        "commander": ligne.commander,
        "deck_file": "db",
        "total_decks": total,
        "results": [{
            "rank": rang,
            "card_name": carte["card_name"],
            "quantity": carte["quantity"],
            "inclusion_rate": carte["inclusion_rate"],
            "decks_with_card": carte["decks"],
            "in_stats": carte["in_stats"],
            "total_decks": total,
        } for rang, carte in enumerate(retraits(situe), 1)],
        "unknown": [],
        "error": None if situe.stats else situe.reference.texte,
    })


@router.get("/api/deck-baseland-counts")
def api_deck_baseland_counts(
    request: Request,
    commander: str = Query(...),
) -> JSONResponse:
    """Retourne { counts: { 'Plains': 5, 'Island': 3, ... } } pour les terrains de base du deck."""
    from manamind.auth import get_current_user, COOKIE_NAME
    user = get_current_user(mm_token=request.cookies.get(COOKIE_NAME))
    from manamind.user_decks import get_deck_cards
    from manamind.collection_advisor import _normalize
    BASIC_LANDS = {"plains": "Plains", "island": "Island", "swamp": "Swamp",
                   "mountain": "Mountain", "forest": "Forest", "wastes": "Wastes"}
    entries = get_deck_cards(user["id"], commander)
    counts: dict[str, int] = {}
    for name, qty in entries:
        norm = _normalize(name)
        if norm in BASIC_LANDS:
            canonical = BASIC_LANDS[norm]
            counts[canonical] = counts.get(canonical, 0) + qty
    return _json_response({"counts": counts})


@router.get("/api/my-decks")
def api_my_decks(request: Request) -> JSONResponse:
    """
    Retourne la liste des decks de l'utilisateur connecté.
    """
    from manamind.auth import get_current_user, COOKIE_NAME
    user = get_current_user(mm_token=request.cookies.get(COOKIE_NAME))
    from manamind.user_decks import load_config_for_user

    raw = load_config_for_user(user["id"])
    decks = []
    for entry in raw:
        cmd = entry.get("commander", "")
        if not cmd:
            continue
        d = {
            "commander": cmd,
            "source": "moxfield",
            "deck_id": entry["deck_id"],
            "url": entry.get("url", ""),
        }
        if entry.get("fetched_at") and hasattr(entry["fetched_at"], "isoformat"):
            d["fetched_at"] = entry["fetched_at"].isoformat()
        decks.append(d)

    decks.sort(key=lambda d: d["commander"].lower())
    return _json_response({"decks": decks})


def _user(request: Request) -> dict:
    return get_current_user(mm_token=request.cookies.get(COOKIE_NAME))


@router.get("/api/collection-commanders")
def api_collection_commanders(
    request: Request,
    top: int = Query(default=10, ge=1, le=50),
    mode: str = Query(default="available", pattern="^(available|all)$"),
    staple_threshold: float = Query(default=SEUIL_COURANTE, ge=0.0, le=100.0),
    min_decks: int = Query(default=0, ge=0, le=10000,
                           description="Écarter les commandants ayant moins de decks"),
) -> Response:
    """
    Retourne les `top` commandants pour lesquels la collection couvre la plus
    grande valeur, au prix le plus bas du moment, parmi leurs cent cartes les
    plus jouées.
    mode="available" : seulement les cartes qu'aucun deck ne cite
    mode="all"       : toute la collection
    """
    user = _user(request)
    with SessionLocal() as session:
        return _json_response(commandants_de_la_collection(
            session, user["id"], mode, top, staple_threshold, min_decks))


@router.get("/api/v2/commander-build/{commander:path}")
def api_commander_build(
    commander: str,
    request: Request,
    mode: str = Query(default="available", pattern="^(available|all)$"),
    staple_threshold: float = Query(default=SEUIL_COURANTE, ge=0.0, le=100.0),
) -> Response:
    """
    Détail d'un commandant : ses cartes les plus jouées que l'on a sous la main,
    celles que d'autres decks emploient, et celles qui manquent.

    Mêmes cartes écartées et même mode que la liste dont cette page est le
    détail : les deux annoncent les mêmes comptes.
    """
    user = _user(request)
    with SessionLocal() as session:
        detail = composition(session, user["id"], commander, mode, staple_threshold)
    if detail is None:
        return _json_response({"error": f"Aucune statistique pour « {commander} »."},
                              status_code=404)
    return _json_response(detail)


@router.get("/api/commander-search")
def api_commander_search(
    request: Request,
    q: str = Query(default="", max_length=100),
    limit: int = Query(default=12, ge=1, le=24),
) -> Response:
    """Les commandants dont le nom, anglais ou français, contient la saisie."""
    user = _user(request)
    saisie = _saisie(q)
    with SessionLocal() as session:
        return _json_response({"commanders": chercher_commandants(
            session, user["id"], fold(saisie), _motif(saisie), limit)})


@router.get("/api/collection")
def api_collection_list(
    request: Request,
    search: str = Query(""),
    sort: str = Query("name"),
    in_deck: str = Query(""),
) -> JSONResponse:
    """Liste les cartes de la collection avec filtre, tri et info decks."""
    from manamind.auth import get_current_user, COOKIE_NAME
    user = get_current_user(mm_token=request.cookies.get(COOKIE_NAME))
    from sqlalchemy import text as _t
    from manamind.db.engine import SessionLocal
    from collections import defaultdict

    # Construire cards_in_decks avec un seul JOIN au lieu de N requêtes par deck
    with SessionLocal() as sess:
        dc_rows = sess.execute(_t("""
            SELECT dc.card_name, d.commander
            FROM user_moxfield_decks d
            JOIN user_deck_cards dc
              ON dc.user_id = d.user_id
             AND LOWER(TRIM(dc.commander)) = LOWER(TRIM(d.commander))
            WHERE d.user_id = :uid
        """), {"uid": user["id"]}).fetchall()
    cards_in_decks: dict[str, list[str]] = defaultdict(list)
    for dc_row in dc_rows:
        if dc_row.card_name and dc_row.commander:
            cards_in_decks[dc_row.card_name.strip().lower()].append(dc_row.commander)

    with SessionLocal() as sess:
        rows = sess.execute(_t("""
            WITH best_print AS (
                SELECT DISTINCT ON (LOWER(TRIM(sc2.name)))
                       LOWER(TRIM(sc2.name)) AS name_lower,
                       p.scryfall_id,
                       p.image_normal
                FROM scryfall_card_printings p
                JOIN scryfall_cards sc2 ON sc2.id = p.card_id
                WHERE p.lang = 'en' AND p.image_normal IS NOT NULL
                ORDER BY LOWER(TRIM(sc2.name)), p.released_at DESC
            )
            SELECT uc.card_name, uc.quantity,
                   sc.type_line, sc.mana_cost, sc.mana_value,
                   bp.image_normal AS image_url,
                   bp.scryfall_id
            FROM user_collection uc
            LEFT JOIN scryfall_cards sc ON LOWER(TRIM(sc.name)) = LOWER(TRIM(uc.card_name))
            LEFT JOIN best_print bp ON bp.name_lower = LOWER(TRIM(uc.card_name))
            WHERE uc.user_id = :uid
              AND (:search = '' OR LOWER(uc.card_name) LIKE LOWER(:search_like))
            ORDER BY uc.card_name ASC
        """), {"uid": user["id"], "search": search, "search_like": f"%{search}%"}).fetchall()

    result = []
    for r in rows:
        norm = r.card_name.strip().lower()
        decks_containing = cards_in_decks.get(norm, [])
        has_deck = len(decks_containing) > 0

        if in_deck == "yes" and not has_deck:
            continue
        if in_deck == "no" and has_deck:
            continue

        result.append({
            "card_name": r.card_name,
            "quantity": r.quantity,
            "type_line": r.type_line or "",
            "mana_cost": r.mana_cost or "",
            "mana_value": r.mana_value,
            "image_url": r.image_url,
            "scryfall_id": r.scryfall_id,
            "in_decks": decks_containing,
        })

    if sort == "name":
        result.sort(key=lambda x: x["card_name"].lower())

    return _json_response({"cards": result, "total": len(result)})


@router.patch("/api/collection/{card_name:path}")
async def api_collection_update(card_name: str, request: Request) -> JSONResponse:
    """Met à jour la quantité d'une carte dans la collection."""
    from manamind.auth import get_current_user, COOKIE_NAME
    user = get_current_user(mm_token=request.cookies.get(COOKIE_NAME))
    from sqlalchemy import text as _t
    from manamind.db.engine import SessionLocal
    body = await request.json()
    qty = int(body.get("quantity", 0))

    with SessionLocal() as sess:
        if qty <= 0:
            sess.execute(_t("DELETE FROM user_collection WHERE user_id = :uid AND LOWER(TRIM(card_name)) = LOWER(TRIM(:name))"), {"uid": user["id"], "name": card_name})
        else:
            sess.execute(_t("UPDATE user_collection SET quantity = :qty WHERE user_id = :uid AND LOWER(TRIM(card_name)) = LOWER(TRIM(:name))"), {"qty": qty, "uid": user["id"], "name": card_name})
        sess.commit()

    return _json_response({"ok": True, "card_name": card_name, "quantity": qty})


@router.delete("/api/collection")
def api_collection_clear(request: Request) -> JSONResponse:
    """Vide entièrement la collection de l'utilisateur."""
    from manamind.auth import get_current_user, COOKIE_NAME
    user = get_current_user(mm_token=request.cookies.get(COOKIE_NAME))
    from sqlalchemy import text as _t
    from manamind.db.engine import SessionLocal
    with SessionLocal() as sess:
        sess.execute(_t("DELETE FROM user_collection WHERE user_id = :uid"), {"uid": user["id"]})
        sess.commit()
    return _json_response({"ok": True})


@router.delete("/api/collection/{card_name:path}")
def api_collection_delete(card_name: str, request: Request) -> JSONResponse:
    """Supprime une carte de la collection."""
    from manamind.auth import get_current_user, COOKIE_NAME
    user = get_current_user(mm_token=request.cookies.get(COOKIE_NAME))
    from sqlalchemy import text as _t
    from manamind.db.engine import SessionLocal

    with SessionLocal() as sess:
        sess.execute(_t("DELETE FROM user_collection WHERE user_id = :uid AND LOWER(TRIM(card_name)) = LOWER(TRIM(:name))"), {"uid": user["id"], "name": card_name})
        sess.commit()

    return _json_response({"ok": True})


@router.get("/api/card-inclusion")
def api_card_inclusion(
    card: str = Query(...),
    commander: str = Query(...),
) -> JSONResponse:
    """Taux d'inclusion d'une carte pour un commandant donné.

    La statistique se lit dans deck_stat_commander : l'index en memoire dont
    cette route dependait a disparu avec une refonte, et l'appel echouait
    depuis sur un ImportError.
    """
    from sqlalchemy import text as _text
    from manamind.db.engine import SessionLocal

    with SessionLocal() as session:
        row = session.execute(_text("""
            SELECT decks_with_card, total_decks, inclusion_rate
            FROM deck_stat_commander
            WHERE LOWER(TRIM(commander)) = LOWER(TRIM(:cmd))
              AND LOWER(TRIM(card_name)) = LOWER(TRIM(:card))
            LIMIT 1
        """), {"cmd": commander, "card": card}).fetchone()

    if row is None:
        return _json_response({"inclusion_rate": None})
    return _json_response({
        "inclusion_rate": round(float(row.inclusion_rate or 0), 1),
        "decks_with_card": int(row.decks_with_card or 0),
        "total_decks": int(row.total_decks or 0),
    })


@router.get("/api/commander-suggest")
def api_commander_suggest(
    request: Request,
    card: str = Query(..., description="Nom de la carte à rechercher"),
    top: int = Query(default=10, ge=1, le=24),
    mode: str = Query(default="mine", pattern="^(mine|all)$",
                      description="'mine' = ceux de mes decks, 'all' = tous"),
    min_decks: int = Query(default=0, ge=0, le=10000,
                           description="'all' : écarter les commandants ayant moins de decks"),
) -> Response:
    """Les commandants qui jouent le plus une carte, parmi les siens ou parmi tous."""
    user = _user(request)
    card = card.strip()
    if not card:
        return _json_response({"error": "Indiquez une carte."}, status_code=400)
    with SessionLocal() as session:
        return _json_response(suggest_commanders(session, user["id"], card, mode, top, min_decks))
