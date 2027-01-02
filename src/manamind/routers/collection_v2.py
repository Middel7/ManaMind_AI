"""Router de la collection — modele par exemplaire.

Complete /api/collection (conserve pour les pages non encore migrees) par une
API qui expose l'edition, la finition, la langue, l'etat et la valeur.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from sqlalchemy import text

from manamind import cartes_inutilisees, collection_store as store
from manamind.auth import COOKIE_NAME, get_current_user
from manamind.commanders import can_lead
from manamind.db.engine import SessionLocal
from manamind.deck_import.catalogue import fold
from manamind.deck_import.parsers.base import MAX_NAME, clean_line
from manamind.disponibilite import Inventaire, cle_sql, nom_sql

from ._shared import _json_response, preferred_printing_first

# L'edition retenue par l'utilisateur passe avant l'heuristique, partout ou
# une carte s'affiche. La cle de nom vient d'une colonne deja calculee.
_CARD_KEY = "split_part(c.normalized_name, ' // ', 1)"
_PREFERRED_BY_NAME = preferred_printing_first("p", _CARD_KEY)
_PREFERRED_BY_NAME_PR = preferred_printing_first("pr", _CARD_KEY)

router = APIRouter()


def _user(request: Request) -> dict:
    return get_current_user(mm_token=request.cookies.get(COOKIE_NAME))


def _csv(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _saisie(texte: str) -> str:
    """Un nom de carte tapé, tel qu'il se cherche.

    Le catalogue n'écrit que l'apostrophe droite ; un téléphone tape la courbe.
    """
    return clean_line(texte)[:MAX_NAME].strip().replace("’", "'")


# ── Collection ────────────────────────────────────────────────────────────────

@router.get("/api/v2/collection")
def api_list(
    request: Request,
    search: str = Query(""),
    colors: str = Query(""),
    types: str = Query(""),
    rarities: str = Query(""),
    sets: str = Query(""),
    finishes: str = Query(""),
    in_deck: str = Query(""),
    edition: str = Query(""),
    game_changer: str = Query(""),
    sort: str = Query("name"),
    limit: int = Query(60, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> Response:
    """Une page de la collection.

    Filtrée sur les Game Changers, sa première page dit aussi ceux que l'on n'a pas
    (`missing`) : la page les montre grisés, sous la liste.
    """
    user = _user(request)
    saisie = _saisie(search)
    filtres = {
        "nom": fold(saisie), "motif": _motif(saisie),
        "colors": _csv(colors),
        "types": _csv(types),
        "rarities": _csv(rarities),
        "sets": _csv(sets),
        "finishes": _csv(finishes),
        "in_deck": in_deck,
        "edition": edition,
        "sort": sort,
    }
    changers = game_changer == "yes"
    result = store.list_items(user["id"], **filtres, game_changer=changers,
                              limit=limit, offset=offset)
    if changers and not offset:
        result["missing"] = store.missing_game_changers(user["id"], **filtres)
    return _json_response(result)


@router.get("/api/v2/collection/facets")
def api_facets(request: Request) -> Response:
    user = _user(request)
    return _json_response(store.facets(user["id"]))


@router.get("/api/v2/collection/dormant")
def api_dormant(request: Request, limit: int = Query(24, ge=1, le=100)) -> Response:
    user = _user(request)
    return _json_response({"items": store.dormant_items(user["id"], limit)})


@router.get("/api/v2/collection/unused")
def api_unused(
    request: Request,
    search: str = Query(""),
    colors: str = Query(""),
    types: str = Query(""),
    rarities: str = Query(""),
    fit: str = Query(""),
    sort: str = Query("popularity"),
    limit: int = Query(60, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> Response:
    """Les cartes possédées qu'aucun deck ne cite, une ligne par carte.

    `fit=decks` ne garde que celles qu'un commandant de l'utilisateur joue
    souvent : la liste, et le nombre, que l'accueil annonce.
    """
    user = _user(request)
    saisie = _saisie(search)
    with SessionLocal() as session:
        return _json_response(cartes_inutilisees.lister(
            session, user["id"],
            nom=fold(saisie), motif=_motif(saisie),
            couleurs=_csv(colors.upper()), types=_csv(types), raretes=_csv(rarities.lower()),
            pour_mes_decks=fit == "decks", tri=sort, limit=limit, offset=offset))


@router.post("/api/v2/collection/items")
async def api_add(request: Request) -> Response:
    user = _user(request)
    body = await request.json()

    entries = body.get("entries")
    if isinstance(entries, list) and entries:
        result = store.bulk_add(user["id"], entries)
        return _json_response({"ok": True, **result})

    name = (body.get("card_name") or body.get("name") or "").strip()
    if not name:
        return _json_response({"error": "Nom de carte manquant"}, status_code=400)
    try:
        item = store.add_item(
            user["id"], name,
            quantity=body.get("quantity", 1),
            set_code=body.get("set_code"),
            collector_number=body.get("collector_number"),
            finish=body.get("finish", "nonfoil"),
            language=body.get("language", store.DEFAULT_LANGUAGE),
            condition=body.get("condition"),
            location=body.get("location"),
            note=body.get("note"),
        )
    except ValueError as exc:
        return _json_response({"error": str(exc)}, status_code=400)
    return _json_response({"ok": True, "item": item})


# Au-delà, la colonne de la base déborde : la réponse invitait à réessayer.
_MAX_COPIES = 9_999


@router.patch("/api/v2/collection/items/{item_id}")
async def api_update(item_id: int, request: Request) -> Response:
    user = _user(request)
    body = await request.json()
    if body.get("quantity") is not None:
        try:
            body["quantity"] = int(body["quantity"])
        except (TypeError, ValueError, OverflowError):
            body["quantity"] = -1
        if not 0 <= body["quantity"] <= _MAX_COPIES:
            return _json_response(
                {"error": "Indiquez une quantité entière, de 0 à 9 999."}, status_code=400)
    result = store.update_item(user["id"], item_id, **body)
    if result is None:
        return _json_response({"error": "Exemplaire introuvable"}, status_code=404)
    return _json_response({"ok": True, **result})


@router.post("/api/v2/collection/items/{item_id}/printing")
async def api_set_printing(item_id: int, request: Request) -> Response:
    """Désigne l'édition possédée d'exemplaires, par son identifiant Scryfall.

    `quantity` ne change l'édition que d'une partie de la ligne, qui se scinde.
    """
    user = _user(request)
    body = await request.json()
    scryfall_id = (body.get("scryfall_id") or "").strip()
    if not scryfall_id:
        return _json_response({"error": "Aucune édition indiquée."}, status_code=400)
    quantity = body.get("quantity")
    try:
        quantity = int(quantity) if quantity is not None else None
    except (TypeError, ValueError):
        return _json_response({"error": "Quantité invalide"}, status_code=400)

    result = store.set_item_printing(user["id"], item_id, scryfall_id, quantity)
    if result is None:
        return _json_response({"error": "Exemplaire ou édition introuvable"},
                              status_code=404)
    return _json_response({"ok": True, **result})


@router.post("/api/v2/cards/{card_name:path}/printing")
async def api_set_preferred_printing(card_name: str, request: Request) -> Response:
    """Retient l'édition à montrer pour une carte, là où l'on n'en a pas.

    L'édition d'un exemplaire (route ci-dessus) dit ce que l'on a dans ses
    boîtes ; celle-ci dit ce que l'on veut voir sur les écrans où la carte
    n'est pas un exemplaire identifié : decks, analyses, buylist. Les deux se
    choisissent séparément dans la fiche d'une carte.
    """
    user = _user(request)
    body = await request.json()
    scryfall_id = (body.get("scryfall_id") or "").strip()
    if not scryfall_id:
        return _json_response({"error": "Aucune édition indiquée."}, status_code=400)

    result = store.set_preferred_printing(user["id"], card_name, scryfall_id)
    if result is None:
        return _json_response({"error": "Édition introuvable"}, status_code=404)
    return _json_response({"ok": True, **result})


@router.delete("/api/v2/cards/{card_name:path}/printing")
def api_clear_preferred_printing(card_name: str, request: Request) -> Response:
    """Rend le choix de l'edition a l'heuristique par defaut."""
    user = _user(request)
    store.clear_preferred_printing(user["id"], card_name)
    return _json_response({"ok": True})


@router.delete("/api/v2/collection/items/{item_id}")
def api_delete(item_id: int, request: Request) -> Response:
    user = _user(request)
    if not store.delete_item(user["id"], item_id):
        return _json_response({"error": "Exemplaire introuvable"}, status_code=404)
    return _json_response({"ok": True})


@router.delete("/api/v2/collection")
def api_clear(request: Request) -> Response:
    user = _user(request)
    return _json_response({"ok": True, "deleted": store.clear_collection(user["id"])})


# ── Recherche de cartes ──────────────────────────────────────────────────────

# Les lettres que l'on tape sans leur accent, ou avec un de trop : celles du français
# et des noms propres du jeu (Lim-Dûl, Wöhlrajh, Andúril). S'y tenir garde l'index
# utile : avec tous les accents d'Europe, les recherches courantes prenaient quatre
# fois plus de temps.
_VARIANTES = {lettre: f"[{famille}]"
              for famille in ("aàâäá", "cç", "eéèêë", "iîïí", "oôöó", "uùûüú", "nñ", " \u00a0")
              for lettre in famille}


def _motif(saisie: str) -> str:
    """L'expression régulière qui reconnaît un nom imprimé, tel qu'on le tape.

    « coeur de kiran » trouve « Cœur de Kiran », « foret » trouve « Forêt ». Tout
    signe est échappé : rien de ce qui est tapé n'agit comme une expression.
    """
    lettres = saisie.lower().replace("œ", "oe").replace("æ", "ae")
    motif = "".join(_VARIANTES.get(c) or (c if c.isalnum() else f"\\{c}") for c in lettres)
    # L'index se lit par groupes de trois caractères : « oeu » n'en a plus que
    # deux une fois sa ligature faite, et chercher « œu » relisait toute la table.
    if len(lettres) > 3:
        for voyelle, ligature in (("o", "œ"), ("a", "æ")):
            paire = _VARIANTES[voyelle] + _VARIANTES["e"]
            motif = motif.replace(paire, f"({paire}|{ligature})")
    return motif


@router.get("/api/v2/cards/suggest")
def api_card_suggest(
    request: Request,
    q: str = Query("", min_length=0),
    limit: int = Query(8, ge=1, le=60),
    order: str = Query("relevance", pattern="^(relevance|popularity)$"),
) -> Response:
    """Autocompletion illustree : nom, impression par defaut et quantite possedee.

    `order=popularity` classe par popularité dans les decks, sans remonter
    d'abord les noms exacts : c'est l'ordre de l'écran qui montre toutes les
    cartes répondant à une saisie, validée par Entrée. Dans les deux ordres, les
    noms anglais et français passent avant ceux des autres langues : « bean »
    ramenait en tête Unclaimed Territory, pour son nom allemand
    « Unbeanspruchtes Territorium ».

    /api/cards/autocomplete ne renvoie que des noms ; l'ajout rapide a besoin
    de la vignette pour que l'utilisateur reconnaisse la carte d'un coup d'oeil.

    La recherche accepte le nom dans n'importe quelle langue imprimée : les
    408 000 noms traduits de scryfall_card_printings sont interrogés par leur
    index, en plus du nom anglais. Accents, ligatures et apostrophes courbes ne
    comptent pas (voir `_motif`). La carte reste identifiée par son nom anglais ;
    le nom traduit qui a répondu est renvoyé à part, en français de préférence.
    """
    user = _user(request)
    saisie = _saisie(q)
    if len(saisie) < 2:
        return _json_response({"cards": []})

    # Sous trois lettres, seul le début du nom anglais est cherché. L'index
    # trigram des noms traduits ne sert qu'à partir de trois caractères : en
    # deçà, « sa » parcourait les 408 000 noms imprimés et prenait plus de
    # 40 secondes, pour ramener des cartes que rien ne reliait à la saisie.
    court = len(saisie) < 3 or not any(c.isalnum() for c in saisie)
    dedans = "strpos(c.normalized_name, :nom)"
    # L'index ne suit pas une expression régulière en chinois, en japonais ni en
    # coréen : ILIKE l'y conduit.
    ideogrammes = "AND printed_name ILIKE :brut" if max(saisie) > "\u07ff" else ""

    with SessionLocal() as session:
        rows = session.execute(text(f"""
            WITH imprimees AS (
                -- 0 : le nom entier ; 1 : son début ; 2 : le début d'un mot ;
                -- 3 : ailleurs ; 4 : une langue que l'application ne parle pas.
                SELECT DISTINCT ON (card_id) card_id, printed_name,
                       CASE WHEN printed_name ~* ('^' || :motif || '$') THEN 0
                            WHEN lang <> 'fr' THEN 4
                            WHEN printed_name ~* ('^' || :motif) THEN 1
                            WHEN printed_name ~* ('\\m' || :motif) THEN 2
                            ELSE 3 END AS rang
                FROM scryfall_card_printings
                -- ~* passe par l'index trigram de printed_name, comme ILIKE.
                -- LOWER(...) LIKE, non : la base est en collation
                -- French_France.1252, où un btree ne sert pas pour LIKE.
                WHERE printed_name ~* :motif {ideogrammes} AND card_id IS NOT NULL
                ORDER BY card_id, rang, (lang = 'fr') DESC, printed_name
            ),
            trouvees AS (
                SELECT c.*, ROW_NUMBER() OVER (ORDER BY
                           {"c.pertinence" if order == "relevance" else "c.pertinence = 4"},
                           c.edhrec_rank ASC NULLS LAST, c.name) AS rang
                FROM (
                    SELECT c.id, c.name, c.normalized_name, c.type_line, c.mana_cost,
                           c.mana_value, c.color_identity, c.edhrec_rank, c.game_changer,
                           -- Trouvée en anglais, la carte n'a que faire de son
                           -- nom portugais.
                           CASE WHEN i.rang < 4 OR {dedans} = 0
                                THEN i.printed_name END AS printed_name,
                           LEAST(i.rang, CASE
                               WHEN :nom IN (c.normalized_name, {_CARD_KEY}) THEN 0
                               WHEN {dedans} = 1 THEN 1
                               WHEN c.name ~* ('\\m' || :motif) THEN 2
                               WHEN {dedans} > 0 THEN 3 END) AS pertinence
                    FROM scryfall_cards c
                    LEFT JOIN imprimees i ON i.card_id = c.id
                    WHERE (i.card_id IS NOT NULL OR {dedans} {"= 1" if court else "> 0"})
                      -- Ni jeton ni emblème : aucun deck ne les joue.
                      AND c.type_line NOT ILIKE '%Token%'
                      AND c.type_line NOT LIKE 'Emblem%'
                      -- Cartes d'art (« Card // Card ») : hors du projet.
                      AND c.type_line NOT LIKE 'Card%'
                      AND EXISTS (SELECT 1 FROM scryfall_card_printings en
                                  WHERE en.card_id = c.id AND en.lang = 'en')
                ) c
                ORDER BY rang
                LIMIT :limit
            )
            -- L'illustration se cherche en dernier, pour les seules cartes
            -- montrées : « the » en ramène quatre mille.
            SELECT c.*, p.*
            FROM trouvees c
            JOIN LATERAL (
                SELECT pr.scryfall_id, pr.set_code, pr.collector_number,
                       pr.rarity, pr.image_small, pr.image_normal
                FROM scryfall_card_printings pr
                LEFT JOIN scryfall_mtg_sets ms ON LOWER(ms.code) = LOWER(pr.set_code)
                WHERE pr.card_id = c.id AND pr.lang = 'en'
                -- Une edition standard represente mieux la carte qu'un promo
                ORDER BY {_PREFERRED_BY_NAME_PR},
                         (pr.set_code NOT ILIKE 'sl%'
                          AND LOWER(pr.set_code) NOT IN ('mar', 'lmar', 'pza', 'tle')) DESC,
                         (pr.digital IS NOT TRUE) DESC,
                         (pr.image_normal IS NOT NULL) DESC,
                         (pr.promo IS NOT TRUE) DESC,
                         (COALESCE(ms.set_type, '') NOT IN
                          ('promo', 'memorabilia', 'token', 'minigame')) DESC,
                         pr.released_at DESC NULLS LAST
                LIMIT 1
            ) p ON TRUE
            ORDER BY c.rang
        """), {
            "uid": user["id"], "nom": fold(saisie), "limit": limit,
            "motif": None if court else _motif(saisie), "brut": f"%{saisie}%",
        }).fetchall()
        inventaire = Inventaire.charger(session, user["id"])

    return _json_response({"cards": [
        {
            "name": r.name,
            "card_name": r.name,
            "printed_name": r.printed_name,
            "scryfall_id": r.scryfall_id,
            "set_code": (r.set_code or "").upper(),
            "collector_number": r.collector_number,
            "rarity": r.rarity,
            "image_small": r.image_small,
            "image_normal": r.image_normal,
            "type_line": r.type_line or "",
            "mana_cost": r.mana_cost or "",
            "mana_value": r.mana_value,
            "color_identity": list(r.color_identity or []),
            "game_changer": bool(r.game_changer),
            **inventaire.champs(r.name),
        }
        for r in rows
    ]})


@router.post("/api/v2/collection/adjust")
async def api_adjust(request: Request) -> Response:
    """Ajoute ou retire un exemplaire, en designant la carte par son nom.

    Les ecrans d'analyse ne connaissent que des noms : sans cette route, ils
    devraient d'abord retrouver l'identifiant de la ligne de collection.

    - card_name, delta
    - id : la ligne visée, quand l'écran la connaît
    - line : celle du réglage précédent, rendue par cette route ; elle ne sert
      que si la carte l'occupe encore
    """
    user = _user(request)
    try:
        body = await request.json()
    except Exception:
        return _json_response({"error": "Corps de requête illisible."}, status_code=400)

    name = (body.get("card_name") or "").strip()
    delta = int(body.get("delta") or 0)
    item_id = body.get("id")
    touched = body.get("line") if type(body.get("line")) is int else None
    if not name or delta == 0:
        return _json_response({"error": "Carte ou quantité non précisée."}, status_code=400)

    with SessionLocal() as session:
        # Une carte occupe souvent plusieurs lignes (editions, finitions).
        # L'ecran de collection en montre une par vignette et transmet son id ;
        # ailleurs, seul le nom est connu.
        if item_id:
            rows = session.execute(text("""
                SELECT id, quantity FROM user_collection
                WHERE user_id = :uid AND id = :id
            """), {"uid": user["id"], "id": int(item_id)}).fetchall()
        else:
            # Repli sur la face avant : la vignette affiche le nom complet
            # d'une carte recto verso, la ligne n'en porte parfois que le recto
            # — le retrait répondait « absente » d'une carte comptée possédée.
            rows = session.execute(text(f"""
                SELECT id, quantity FROM user_collection
                WHERE user_id = :uid AND {cle_sql("card_name")} = {cle_sql(":n")}
                ORDER BY COALESCE(id = :touched, FALSE) DESC, (note IS NULL) DESC,
                         quantity DESC, id
            """), {"uid": user["id"], "n": name, "touched": touched}).fetchall()

        if not rows:
            if delta < 0:
                return _json_response({"error": "Carte absente de la collection"},
                                      status_code=404)
            line = store.add_item(user["id"], name, quantity=delta)["id"]
            total = delta
        else:
            # Une carte peut occuper plusieurs lignes (editions, finitions) :
            # on ajuste celle qui en a le plus, pour ne pas eparpiller, ou celle
            # du geste precedent : « − » puis « + » changeait un exemplaire
            # d'edition. Une note designe un exemplaire precis, « signee » : sa
            # ligne passe en dernier.
            first = rows[0]
            line = first.id
            new_qty = first.quantity + delta
            if new_qty <= 0:
                session.execute(text("DELETE FROM user_collection WHERE id = :i"),
                                {"i": first.id})
            else:
                session.execute(text(
                    "UPDATE user_collection SET quantity = :q, updated_at = now() "
                    "WHERE id = :i"), {"q": new_qty, "i": first.id})
            session.commit()
            store.invalidate_stats(user["id"])
            total = sum(r.quantity for r in rows[1:]) + max(0, new_qty)

    # Le statut a pu changer avec la quantité : la vignette le reprend d'ici
    # plutôt que de le recalculer de son côté.
    with SessionLocal() as session:
        champs = Inventaire.charger(session, user["id"]).champs(name)
    return _json_response({"ok": True, "card_name": name, "quantity": total, "line": line,
                           **champs})


# Entre cartes de même nom : celle qui existe en papier, puis celle qui n'est pas un jeton.
_VRAIE_CARTE_D_ABORD = """
    (EXISTS (SELECT 1 FROM scryfall_card_printings q
             WHERE q.card_id = sc.id AND q.digital IS NOT TRUE)) DESC,
    (sc.type_line NOT ILIKE '%Token%') DESC, sc.id
"""

_RESOUDRE_SQL = text(f"""
    WITH demandes AS MATERIALIZED (
        SELECT DISTINCT raw, {nom_sql("raw")} AS cle
        FROM unnest(CAST(:names AS text[])) AS n(raw)
    ),
    exactes AS MATERIALIZED (
        SELECT DISTINCT ON (d.raw) d.raw, sc.id
        FROM demandes d
        JOIN scryfall_cards sc ON sc.normalized_name = d.cle AND sc.type_line NOT LIKE 'Card%'
        ORDER BY d.raw, {_VRAIE_CARTE_D_ABORD}
    ),
    -- Repli : les listes ne citent souvent que la face avant d'une carte recto verso
    -- (« Sink into Stupor » pour « Sink into Stupor // … »). Un seul parcours du catalogue
    -- pour tous les noms restants : un parcours par nom prenait jusqu'à deux secondes.
    faces AS (
        SELECT DISTINCT ON (d.raw) d.raw, sc.id
        FROM demandes d
        JOIN scryfall_cards sc ON split_part(sc.normalized_name, ' // ', 1) = d.cle
             -- Cartes d'art (« Card // Card ») : hors du projet.
             AND sc.type_line NOT LIKE 'Card%'
        WHERE NOT EXISTS (SELECT 1 FROM exactes e WHERE e.raw = d.raw)
        ORDER BY d.raw, {_VRAIE_CARTE_D_ABORD}
    )
    SELECT d.raw,
           c.name, c.type_line, c.mana_cost, c.mana_value, c.color_identity,
           COALESCE(c.game_changer, false) AS game_changer,
           art.scryfall_id, art.image_small, art.image_normal, art.rarity, art.set_code,
           price.price AS unit_price
    FROM demandes d
    LEFT JOIN (SELECT raw, id FROM exactes UNION ALL SELECT raw, id FROM faces) t ON t.raw = d.raw
    LEFT JOIN scryfall_cards c ON c.id = t.id
    LEFT JOIN LATERAL (
        SELECT p.scryfall_id, p.image_small, p.image_normal, p.rarity,
               UPPER(p.set_code) AS set_code
        FROM scryfall_card_printings p
        LEFT JOIN scryfall_mtg_sets ms ON LOWER(ms.code) = LOWER(p.set_code)
        WHERE p.card_id = c.id AND p.lang = 'en'
        ORDER BY {_PREFERRED_BY_NAME},
                 (p.set_code NOT ILIKE 'sl%' AND LOWER(p.set_code) NOT IN ('mar', 'lmar', 'pza', 'tle')) DESC,
                 (p.digital IS NOT TRUE) DESC,
                 (p.image_normal IS NOT NULL) DESC,
                 (p.promo IS NOT TRUE) DESC,
                 (COALESCE(ms.set_type, '') NOT IN ('promo', 'memorabilia')) DESC,
                 p.released_at DESC NULLS LAST
        LIMIT 1
    ) art ON TRUE
    -- Prix de référence : tendance de l'édition la moins chère
    LEFT JOIN card_min_price price ON price.card_id = c.id
""")


def _resoudre(user_id: int, names: list[str], deck_id: str | None) -> dict[str, dict]:
    """Chaque nom demandé, avec son illustration, son prix et sa disponibilité."""
    with SessionLocal() as session:
        rows = session.execute(_RESOUDRE_SQL, {"names": names, "uid": user_id}).fetchall()
        inventaire = Inventaire.charger(session, user_id)
    return {
        r.raw: {
            "card_name": r.name or r.raw,
            "scryfall_id": r.scryfall_id,
            "image_small": r.image_small,
            "image_normal": r.image_normal,
            "rarity": r.rarity,
            "set_code": r.set_code,
            "type_line": r.type_line or "",
            "mana_cost": r.mana_cost or "",
            "mana_value": r.mana_value,
            "color_identity": list(r.color_identity or []),
            "game_changer": bool(r.game_changer),
            "unit_price": float(r.unit_price) if r.unit_price is not None else None,
            **inventaire.champs(r.name or r.raw, deck_id),
        }
        for r in rows
    }


@router.post("/api/v2/cards/resolve")
async def api_cards_resolve(request: Request) -> Response:
    """Resout un lot de noms en illustration, rarete et prix, en une requete.

    Les endpoints d'analyse ne renvoient que des noms de cartes : sans cela,
    chaque page ferait une requete par carte pour afficher les vignettes.
    """
    user = _user(request)
    body = await request.json()
    names = body.get("names") or []
    if not isinstance(names, list) or not names:
        return _json_response({"cards": {}})
    names = [str(n) for n in names[:400]]
    # Facultatif : le deck que l'ecran consulte. Chaque carte dit alors combien
    # il en cite, sans que la page ait a comparer des noms.
    deck_id = str(body["deck_id"]) if body.get("deck_id") else None
    # Hors de la boucle : presque chaque écran appelle cette route, et le serveur ne
    # répondait à personne d'autre pendant qu'elle calculait.
    return _json_response({
        "cards": await run_in_threadpool(_resoudre, user["id"], names, deck_id)})


@router.get("/api/v2/cards/{card_name:path}/detail")
def api_card_detail(card_name: str, request: Request) -> Response:
    """Fiche complete d'une carte : texte, editions cotees, et ce qu'on en fait.

    Rassemblee en une route pour la fenetre de detail, qui s'ouvre depuis
    n'importe quel ecran et n'a que le nom de la carte pour point de depart.
    """
    from manamind.buylist import pinned_decks

    user = _user(request)

    with SessionLocal() as session:
        # Repli sur la face avant : les listes ne citent souvent qu'elle.
        nom = nom_sql(":name")
        card = session.execute(text(f"""
            SELECT c.id, c.name, c.mana_cost, c.mana_value, c.type_line,
                   c.oracle_text, c.power, c.toughness, c.loyalty, c.defense,
                   c.color_identity, c.keywords, c.legal_commander,
                   c.edhrec_rank, COALESCE(c.game_changer, false) AS game_changer
            FROM scryfall_cards c
            WHERE (c.normalized_name = {nom}
                   OR split_part(c.normalized_name, ' // ', 1) = {nom})
              -- Cartes d'art (« Card // Card ») : hors du projet.
              AND c.type_line NOT LIKE 'Card%'
            ORDER BY (c.normalized_name = {nom}) DESC,
                     (EXISTS (SELECT 1 FROM scryfall_card_printings q WHERE q.card_id = c.id AND q.digital IS NOT TRUE)) DESC,
                     (c.type_line NOT ILIKE '%Token%') DESC, c.id
            LIMIT 1
        """), {"name": card_name}).fetchone()

        if card is None:
            return _json_response({"error": "Carte inconnue"}, status_code=404)

        # Une edition par impression, avec sa derniere cote Cardmarket.
        finishes_sql = store.printing_finishes_sql(session)
        illustration_sql = store.printing_illustration_sql(session)
        printings = session.execute(text(f"""
            SELECT p.scryfall_id, UPPER(p.set_code) AS set_code, p.collector_number,
                   p.rarity, p.image_small, p.image_normal, p.released_at,
                   p.promo, p.full_art, p.artist, p.scryfall_uri,
                   {finishes_sql} AS finishes,
                   {illustration_sql} AS illustration_id,
                   ms.name AS set_name, ms.icon_svg_uri,
                   latest.low_price, latest.trend_price, latest.foil_low,
                   latest.foil_trend,
                   -- Éditions dont l'illustration ne représente pas la carte :
                   -- Secret Lair, Marvel Universe (« mar », plus ses inserts
                   -- « lmar »), Tortues Ninja Source Material (« pza ») et Avatar Eternal (« tle »).
                   -- Proposées au choix, mais jamais par défaut.
                   (p.set_code ILIKE 'sl%'
                    OR LOWER(p.set_code) IN ('mar', 'lmar', 'pza', 'tle')) AS alt_art
            FROM scryfall_card_printings p
            LEFT JOIN scryfall_mtg_sets ms ON LOWER(ms.code) = LOWER(p.set_code)
            LEFT JOIN LATERAL (
                SELECT pge.low_price, pge.trend_price, pge.foil_low, pge.foil_trend
                FROM cardmarket_price_guide_entries pge
                WHERE pge.id_product = p.cardmarket_id
                ORDER BY pge.captured_at DESC
                LIMIT 1
            ) latest ON TRUE
            WHERE p.card_id = :cid AND p.lang = 'en'
              -- Une impression réservée à Arena ou MTGO ne se possède pas :
              -- la proposer au choix de son édition n'aurait pas de sens.
              AND p.digital IS NOT TRUE
            -- Les écarter de la liste empêchait de choisir l'exemplaire Secret
            -- Lair qu'on possède : elles restent, rangées en fin de liste.
            ORDER BY alt_art, p.released_at DESC NULLS LAST, p.collector_number
        """), {"cid": card.id}).fetchall()

        # Lignes de collection de cette carte : la fiche doit savoir laquelle
        # porte l'edition, pour pouvoir la changer.
        items = session.execute(text(f"""
            SELECT uc.id, uc.quantity, UPPER(uc.set_code) AS set_code,
                   uc.collector_number, uc.finish, uc.language, uc.condition,
                   p.scryfall_id, p.image_small, p.image_normal,
                   ms.name AS set_name,
                   -- Valeur de l'exemplaire, comme dans la collection : la
                   -- cote de son edition dans sa finition.
                   COALESCE(
                       CASE WHEN uc.finish <> 'nonfoil'
                            THEN COALESCE(NULLIF(px.foil_trend, 0),
                                          NULLIF(px.foil_low, 0)) END,
                       NULLIF(px.trend_price, 0), NULLIF(px.foil_trend, 0),
                       NULLIF(px.low_price, 0), NULLIF(px.foil_low, 0),
                       cm.price) AS unit_price
            FROM user_collection uc
            LEFT JOIN scryfall_card_printings p ON p.id = uc.printing_id
            LEFT JOIN scryfall_mtg_sets ms ON LOWER(ms.code) = LOWER(p.set_code)
            LEFT JOIN LATERAL (
                SELECT pge.trend_price, pge.low_price, pge.foil_trend, pge.foil_low
                FROM cardmarket_price_guide_entries pge
                WHERE pge.id_product = p.cardmarket_id
                ORDER BY pge.captured_at DESC
                LIMIT 1
            ) px ON TRUE
            LEFT JOIN card_min_price cm ON cm.card_id = uc.card_id
            WHERE uc.user_id = :uid
              AND {cle_sql("uc.card_name")} = {cle_sql(":name")}
            ORDER BY uc.quantity DESC, uc.id
        """), {"uid": user["id"], "name": card.name}).fetchall()

        inventaire = Inventaire.charger(session, user["id"])

        preferred = session.execute(text(f"""
            SELECT scryfall_id FROM user_preferred_printings
            WHERE user_id = :uid AND card_key = {cle_sql(":name")}
        """), {"uid": user["id"], "name": card.name}).scalar()

        decks = session.execute(text(f"""
            SELECT DISTINCT d.deck_id, COALESCE(d.name, d.commander) AS name
            FROM user_deck_cards dc
            JOIN user_moxfield_decks d
              ON d.user_id = dc.user_id AND d.deck_id = dc.deck_id
            WHERE dc.user_id = :uid
              AND {cle_sql("dc.card_name")} = {cle_sql(":name")}
            ORDER BY 2
        """), {"uid": user["id"], "name": card.name}).fetchall()

    engages = inventaire.decks(card.name)

    def _num(value):
        return float(value) if value is not None else None

    return _json_response({
        "card": {
            "name": card.name,
            "mana_cost": card.mana_cost or "",
            "mana_value": card.mana_value,
            "type_line": card.type_line or "",
            "oracle_text": card.oracle_text or "",
            "power": card.power,
            "toughness": card.toughness,
            "loyalty": card.loyalty,
            "defense": card.defense,
            "color_identity": list(card.color_identity or []),
            "keywords": list(card.keywords or []),
            "can_lead": bool(card.legal_commander) and can_lead(card.type_line, card.oracle_text),
            "game_changer": bool(card.game_changer),
            # Rang de popularite dans les decks publics, du plus joue au moins joue.
            "popularity_rank": card.edhrec_rank,
        },
        **inventaire.champs(card.name),
        # L'edition que l'utilisateur veut voir pour cette carte, s'il en a
        # choisi une : elle prime sur l'illustration par defaut.
        "preferred_printing": preferred,
        # Les exemplaires possédés, ligne par ligne : chacun a son édition,
        # sa finition, sa langue et son état.
        "items": [
            {"id": r.id, "quantity": int(r.quantity or 0),
             "set_code": r.set_code, "set_name": r.set_name,
             "collector_number": r.collector_number,
             "finish": r.finish, "language": r.language,
             "condition": r.condition, "scryfall_id": r.scryfall_id,
             "image_small": r.image_small, "image_normal": r.image_normal,
             "unit_price": _num(r.unit_price)}
            for r in items
        ],
        # Les decks pour lesquels elle est dans la buylist, ajoutée à la main :
        # aucun si elle vaut pour tous, null si elle n'y est pas.
        "buylist": pinned_decks(user["id"], card.name),
        # Exemplaires que chaque deck engage : c'est ce qui explique qu'une
        # carte possédée ne soit plus libre.
        "decks": [{"deck_id": r.deck_id, "name": r.name,
                   "quantity": engages.get(r.deck_id, 1)} for r in decks],
        "printings": [
            {
                "scryfall_id": r.scryfall_id,
                "set_code": r.set_code,
                "set_name": r.set_name,
                "set_icon": r.icon_svg_uri,
                "collector_number": r.collector_number,
                "rarity": r.rarity,
                "image_small": r.image_small,
                "image_normal": r.image_normal,
                "released_at": r.released_at.isoformat() if r.released_at else None,
                "promo": bool(r.promo),
                "full_art": bool(r.full_art),
                "artist": r.artist,
                "scryfall_uri": r.scryfall_uri,
                "low_price": _num(r.low_price),
                "trend_price": _num(r.trend_price),
                "foil_low": _num(r.foil_low),
                "foil_trend": _num(r.foil_trend),
                "alt_art": bool(r.alt_art),
                # Finitions dans lesquelles l'édition existe : un exemplaire
                # ne peut prendre que l'une d'elles. Sans la colonne, en
                # production, les deux courantes restent proposées.
                "finishes": list(r.finishes or ["nonfoil", "foil"]),
                # Le visuel lui-même : les éditions qui le partagent se
                # regroupent. Absent, l'édition reste seule.
                "illustration_id": r.illustration_id,
            }
            for r in printings
        ],
    })


@router.get("/api/v2/cards/{card_name:path}/printings")
def api_card_printings(
    card_name: str,
    request: Request,
    limit: int = Query(60, ge=1, le=200),
) -> Response:
    """Impressions disponibles d'une carte, pour choisir l'edition exacte."""
    _user(request)
    with SessionLocal() as session:
        rows = session.execute(text(f"""
            SELECT p.scryfall_id, p.set_code, p.collector_number, p.rarity,
                   p.image_small, p.image_normal, p.released_at,
                   s.name AS set_name, s.icon_svg_uri
            FROM scryfall_card_printings p
            JOIN scryfall_cards c ON c.id = p.card_id
            LEFT JOIN scryfall_mtg_sets s ON LOWER(s.code) = LOWER(p.set_code)
            WHERE c.normalized_name = {nom_sql(":name")} AND p.lang = 'en'
              -- Editions dont l'illustration ne represente pas la carte :
              -- Secret Lair, Marvel Universe (« mar », plus ses inserts
              -- « lmar »), Tortues Ninja Source Material (« pza ») et Avatar Eternal (« tle »). Ecartees de la liste, sauf quand la carte n'existe
              -- nulle part ailleurs — elle resterait alors sans visuel.
              AND (
                    (p.set_code NOT ILIKE 'sl%'
                     AND LOWER(p.set_code) NOT IN ('mar', 'lmar', 'pza', 'tle'))
                 OR NOT EXISTS (
                        SELECT 1 FROM scryfall_card_printings q
                        WHERE q.card_id = p.card_id AND q.lang = 'en'
                          AND q.set_code NOT ILIKE 'sl%'
                          AND LOWER(q.set_code) NOT IN ('mar', 'lmar', 'pza', 'tle')))
            ORDER BY p.released_at DESC NULLS LAST
            LIMIT :limit
        """), {"name": card_name, "limit": limit}).fetchall()

    return _json_response({"printings": [
        {
            "scryfall_id": r.scryfall_id,
            "set_code": (r.set_code or "").upper(),
            "set_name": r.set_name,
            "set_icon": r.icon_svg_uri,
            "collector_number": r.collector_number,
            "rarity": r.rarity,
            "image_small": r.image_small,
            "image_normal": r.image_normal,
            "released_at": r.released_at.isoformat() if r.released_at else None,
        }
        for r in rows
    ]})


# ── Extensions (ecran ouverture de boosters) ─────────────────────────────────

# Ce que l'écran peut montrer d'une extension `s`. Liste noire plutôt que
# blanche : les coffrets et les decks préconstruits y ont leur place, seul ce
# qui ne s'ouvre pas est écarté (jetons, promos, objets de collection, minijeux).
OUVRABLE_SQL = """s.set_type NOT IN ('token', 'promo', 'memorabilia', 'minigame')
              AND s.card_count > 0 AND s.released_at IS NOT NULL"""


@router.get("/api/v2/sets")
def api_sets(
    request: Request,
    search: str = Query(""),
    limit: int = Query(60, ge=1, le=1000),
) -> Response:
    """Extensions ouvrables, les plus recentes d'abord."""
    _user(request)
    params: dict = {"limit": limit}
    where = [OUVRABLE_SQL]
    if search:
        where.append("(s.name ILIKE :q OR s.code ILIKE :q)")
        params["q"] = f"%{search}%"

    with SessionLocal() as session:
        rows = session.execute(text(f"""
            SELECT s.code, s.name, s.set_type, s.released_at,
                   s.card_count, s.icon_svg_uri
            FROM scryfall_mtg_sets s
            WHERE {' AND '.join(where)}
            ORDER BY s.released_at DESC
            LIMIT :limit
        """), params).fetchall()

    return _json_response({"sets": [
        {
            "code": r.code.upper(),
            "name": r.name,
            "set_type": r.set_type,
            "released_at": r.released_at.isoformat() if r.released_at else None,
            "card_count": r.card_count,
            "icon": r.icon_svg_uri,
        }
        for r in rows
    ]})


@router.get("/api/v2/sets/{code}/cards")
def api_set_cards(
    code: str,
    request: Request,
    search: str = Query(""),
    rarity: str = Query(""),
    limit: int = Query(400, ge=1, le=600),
) -> Response:
    """Cartes d'une extension, et ce que l'utilisateur sait de chacune."""
    user = _user(request)
    params: dict = {"code": code.lower(), "limit": limit}
    # Cartes d'art (« Card // Card ») : hors du projet, même dans une extension
    # qui en mélange à ses cartes.
    where = ["p.set_code = :code", "p.lang = 'en'",
             "c.type_line NOT LIKE 'Card%'"]
    if search:
        where.append("c.name ILIKE :q")
        params["q"] = f"%{search}%"
    if rarity:
        where.append("p.rarity = ANY(:rarities)")
        params["rarities"] = _csv(rarity.lower())

    with SessionLocal() as session:
        rows = session.execute(text(f"""
            SELECT DISTINCT ON (p.collector_number)
                   p.scryfall_id, p.collector_number, p.rarity,
                   p.image_small, p.image_normal, p.set_code,
                   c.name, c.type_line, c.mana_cost, c.mana_value,
                   c.color_identity
            FROM scryfall_card_printings p
            JOIN scryfall_cards c ON c.id = p.card_id
            WHERE {' AND '.join(where)}
            ORDER BY p.collector_number,
                     (p.image_normal IS NOT NULL) DESC
            LIMIT :limit
        """), params).fetchall()
        inventaire = Inventaire.charger(session, user["id"])

    def _sort_key(row):
        num = row.collector_number or ""
        digits = "".join(ch for ch in num if ch.isdigit())
        return (int(digits) if digits else 99999, num)

    cards = sorted(rows, key=_sort_key)
    return _json_response({"cards": [
        {
            "scryfall_id": r.scryfall_id,
            "card_name": r.name,
            "collector_number": r.collector_number,
            "rarity": r.rarity,
            "set_code": (r.set_code or "").upper(),
            "image_small": r.image_small,
            "image_normal": r.image_normal,
            "type_line": r.type_line or "",
            "mana_cost": r.mana_cost or "",
            "mana_value": r.mana_value,
            "color_identity": list(r.color_identity or []),
            **inventaire.champs(r.name),
        }
        for r in cards
    ]})
