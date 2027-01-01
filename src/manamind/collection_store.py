"""Acces a la collection utilisateur — modele par exemplaire.

Un exemplaire = une carte dans une edition, une finition, une langue et un etat
donnes. Les analyses (recommandations, matching de decks) continuent d'agreger
par nom de carte : l'exemplaire ne sert qu'a l'affichage et a la valorisation.

Resolution de l'impression, par ordre de fiabilite :
  1. scryfall_id de l'exemplaire (index unique)
  2. edition + numero de collecteur
  3. impression la plus recente portant ce nom
"""

from __future__ import annotations

import time as _time
from datetime import datetime
from typing import Any

from sqlalchemy import text

from manamind.db.engine import SessionLocal
from manamind.disponibilite import LIBRE, UTILISEE, Inventaire, cle_sql, nom_sql
from manamind.disponibilite import cle as _key

# Cache des agregats du dashboard : { user_id: (timestamp, stats) }
_STATS_CACHE: dict[int, tuple[float, dict]] = {}
_STATS_TTL = 60.0

# ── Constantes ────────────────────────────────────────────────────────────────

FINISHES = ("nonfoil", "foil", "etched")
CONDITIONS = ("NM", "EX", "GD", "LP", "PL", "PO")
DEFAULT_LANGUAGE = "en"

SORTS = {
    "name": "card_name ASC",
    "name_desc": "card_name DESC",
    "recent": "added_at DESC NULLS LAST, id DESC",
    "oldest": "added_at ASC NULLS LAST, id ASC",
    "quantity": "quantity DESC, card_name ASC",
    "value": "unit_price DESC NULLS LAST, card_name ASC",
    "mana": "mana_value ASC NULLS LAST, card_name ASC",
    "mana_desc": "mana_value DESC NULLS LAST, card_name ASC",
    "rarity": "rarity_rank DESC NULLS LAST, card_name ASC",
}

# Certaines editions habillent la carte d'une illustration venue d'ailleurs :
# les Secret Lair (codes SL*) et Marvel Universe — « mar », plus ses inserts
# « lmar ». Ce n'est pas cette image qu'on veut reconnaitre dans une grille.
#
# La regle est partout la meme dans le projet : ces editions passent en dernier
# dans le choix d'un visuel, elles ne sont jamais exclues. Une carte qui
# n'existe que la doit garder une illustration.
#
# Le fragment s'ecrit en clair a chaque requete plutot que d'etre compose ici :
# le nombre de pourcents a echapper depend du chemin d'execution de chacune.

# Bloc SQL commun : resout impression, carte, prix et extension d'un exemplaire.
_ENRICH_SQL = f"""
    -- Impression exacte de l'exemplaire. Elle fait foi pour tout ce qui le
    -- decrit — illustration, extension, rarete, prix —, Secret Lair compris :
    -- l'ecart de ces editions ne vaut que pour une illustration choisie par
    -- defaut, pas pour la carte que l'on a dans sa boite.
    LEFT JOIN scryfall_card_printings pd ON pd.id = uc.printing_id

    -- Repli : impression illustrative, quand l'edition n'est pas connue, ou
    -- quand celle qui est enregistree n'a pas d'image : le catalogue connait
    -- des impressions sans image, et la vignette restait alors vide.
    LEFT JOIN LATERAL (
        SELECT p.id, p.scryfall_id, p.set_code, p.collector_number, p.rarity,
               p.image_small, p.image_normal, p.scryfall_uri, p.artist,
               p.cardmarket_id
        FROM scryfall_card_printings p
        WHERE (pd.id IS NULL OR pd.image_normal IS NULL)
          AND p.card_id = uc.card_id AND p.lang = 'en'
          AND p.image_normal IS NOT NULL
        -- Secret Lair et Marvel Universe passent en dernier plutot que d'etre
        -- exclus : une poignee de cartes n'existent que la, et resteraient
        -- sans visuel.
        ORDER BY (p.set_code NOT ILIKE 'sl%' AND LOWER(p.set_code) NOT IN ('mar', 'lmar', 'pza', 'tle')) DESC,
                 (p.digital IS NOT TRUE) DESC,
                 (p.image_normal IS NOT NULL) DESC, p.released_at DESC NULLS LAST
        LIMIT 1
    ) pf ON TRUE

    LEFT JOIN scryfall_cards sc ON sc.id = uc.card_id

    -- Edition retenue par l'utilisateur pour cette carte. Elle ne sert qu'a
    -- l'exemplaire dont l'edition n'est pas connue : un exemplaire identifie
    -- montre toujours la sienne. Elle l'emportait autrefois, et deux
    -- exemplaires de deux editions montraient la meme illustration sous deux
    -- codes d'extension differents.
    LEFT JOIN LATERAL (
        SELECT p.image_small, p.image_normal
        FROM user_preferred_printings pref
        JOIN scryfall_card_printings p ON p.scryfall_id = pref.scryfall_id
        WHERE pref.user_id = uc.user_id
          AND pref.card_key = COALESCE(split_part(sc.normalized_name, ' // ', 1),
                                       {cle_sql("uc.card_name")})
    ) pp ON TRUE

    -- Cote de l'exemplaire : le dernier releve Cardmarket de son edition.
    -- Les impressions etrangeres ont leur propre produit Cardmarket.
    LEFT JOIN LATERAL (
        SELECT pge.trend_price, pge.low_price, pge.foil_trend, pge.foil_low
        FROM cardmarket_price_guide_entries pge
        WHERE pge.id_product = pd.cardmarket_id
        ORDER BY pge.captured_at DESC
        LIMIT 1
    ) px ON TRUE

    -- Repli : la tendance de l'edition la moins chere, precalculee par la vue
    -- card_min_price — pour un exemplaire d'edition inconnue ou non cotee.
    LEFT JOIN card_min_price cm ON cm.card_id = uc.card_id

    LEFT JOIN scryfall_mtg_sets st
           ON UPPER(st.code) = UPPER(COALESCE(pd.set_code, pf.set_code, uc.set_code))
"""

# Valeur d'un exemplaire : la tendance de son edition, dans sa finition — la
# cote foil pour un foil ou un etched, la meilleure offre a defaut de
# tendance. Faute de cote pour l'edition, celle de l'edition la moins chere.
# Les ecrans d'achat (buylist, analyses) gardent ce dernier prix : ce que
# coute une carte a acquerir n'est pas ce que vaut celle que l'on a.
#
# Une edition qui n'existe qu'en foil (les numerotees « 181z », par exemple)
# n'a pas de tendance normale : sa tendance foil passe avant la meilleure
# offre, qui affichait 1 500 EUR pour une carte dont la tendance est de 450.
# La regle se lit dans les cotes seules : la colonne des finitions manque au
# catalogue de production.
_UNIT_PRICE_SQL = """
    COALESCE(
        CASE WHEN uc.finish <> 'nonfoil'
             THEN COALESCE(NULLIF(px.foil_trend, 0), NULLIF(px.foil_low, 0)) END,
        NULLIF(px.trend_price, 0), NULLIF(px.foil_trend, 0),
        NULLIF(px.low_price, 0), NULLIF(px.foil_low, 0),
        cm.price)
"""

_PRINTING_COLUMNS: dict[str, bool] = {}


def _printing_column(session, column: str, fallback: str) -> str:
    """``p.<column>`` si le catalogue a la colonne, sinon ``fallback``.

    La production lit une copie du catalogue faite à la main depuis la base
    partagée : une colonne neuve de MTG-DB n'y arrive qu'à la copie suivante.
    La lire avant faisait tomber l'accueil et la collection en erreur.
    """
    if column not in _PRINTING_COLUMNS:
        _PRINTING_COLUMNS[column] = bool(session.execute(text("""
            SELECT 1 FROM information_schema.columns
            WHERE table_name = 'scryfall_card_printings' AND column_name = :column
        """), {"column": column}).scalar())
    return f"p.{column}" if _PRINTING_COLUMNS[column] else fallback


def printing_finishes_sql(session) -> str:
    """Expression SQL des finitions d'une impression ``p``, NULL sans la colonne."""
    return _printing_column(session, "finishes", "NULL::text[]")


def printing_illustration_sql(session) -> str:
    """Expression SQL de l'illustration d'une impression ``p``, en texte.

    Deux impressions qui réutilisent la même image partagent cet identifiant,
    quelles que soient leur édition, leur langue ou leur finition. Sur une
    carte recto verso, c'est l'illustration du recto. NULL veut dire
    « inconnue » : une telle impression ne se regroupe avec aucune autre.
    """
    return _printing_column(session, "illustration_id", "NULL::text") + (
        "::text" if _PRINTING_COLUMNS["illustration_id"] else "")


_RARITY_RANK_SQL = """
    CASE COALESCE(pd.rarity, pf.rarity)
        WHEN 'mythic' THEN 4 WHEN 'rare' THEN 3
        WHEN 'uncommon' THEN 2 WHEN 'common' THEN 1 ELSE 0 END
"""


# ── Helpers ───────────────────────────────────────────────────────────────────

def _norm(value: str | None) -> str:
    return (value or "").strip().lower()


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def _clean_finish(value: str | None) -> str:
    finish = (value or "nonfoil").strip().lower()
    return finish if finish in FINISHES else "nonfoil"


def _row_to_item(row: Any) -> dict:
    """Serialise une ligne enrichie en exemplaire pour le front."""
    unit = float(row.unit_price) if row.unit_price is not None else None
    return {
        "id": row.id,
        "card_name": row.card_name,
        "quantity": row.quantity,
        "set_code": row.set_code,
        "set_name": row.set_name,
        "set_icon": row.set_icon,
        "collector_number": row.collector_number,
        "finish": row.finish,
        "language": row.language,
        "condition": row.condition,
        "location": row.location,
        "note": row.note,
        "scryfall_id": row.scryfall_id,
        # Edition non renseignee : l'illustration et le code montres sont
        # alors ceux d'une impression choisie par defaut, pas de l'exemplaire.
        "printing_unknown": bool(getattr(row, "printing_unknown", False)),
        "scryfall_uri": row.scryfall_uri,
        "rarity": row.rarity,
        "artist": row.artist,
        "image_small": row.image_small,
        "image_normal": row.image_normal,
        "type_line": row.type_line or "",
        "mana_cost": row.mana_cost or "",
        "mana_value": row.mana_value,
        "colors": list(row.colors or []),
        "color_identity": list(row.color_identity or []),
        "oracle_text": row.oracle_text or "",
        "game_changer": bool(row.game_changer),
        "unit_price": unit,
        "total_price": round(unit * row.quantity, 2) if unit is not None else None,
        "added_at": _iso(row.added_at),
        "updated_at": _iso(row.updated_at),
        "in_decks": [],
    }


def _deck_usage(session: Any, user_id: int) -> dict[str, list[str]]:
    """{ nom normalise: [noms des decks qui l'utilisent] }

    Le rapprochement se fait par deck_id : joindre par commandant confondait deux
    decks qui partagent le meme, et n'en comptait alors qu'un.
    """
    rows = session.execute(text("""
        SELECT DISTINCT dc.card_name, dc.deck_id,
               COALESCE(NULLIF(d.name, ''), NULLIF(d.commander, 'Unknown')) AS deck
        FROM user_moxfield_decks d
        JOIN user_deck_cards dc
          ON dc.user_id = d.user_id AND dc.deck_id = d.deck_id
        WHERE d.user_id = :uid
    """), {"uid": user_id}).fetchall()
    usage: dict[str, list[str]] = {}
    for row in rows:
        if row.card_name:
            usage.setdefault(_key(row.card_name), []).append(row.deck or "Deck sans nom")
    return usage


# ── Lecture ───────────────────────────────────────────────────────────────────

def _filtres_de_carte(colors: list[str] | None, types: list[str] | None,
                      params: dict[str, Any]) -> list[str]:
    """Les conditions qui ne portent que sur la carte `sc` : ses couleurs, ses types."""
    conditions = []
    if colors:
        # "C" = incolore : identite de couleur vide
        wanted = [c.upper() for c in colors if c.upper() in ("W", "U", "B", "R", "G", "C")]
        clauses = []
        if any(c != "C" for c in wanted):
            # Les deux côtés en text[] : la colonne est un varchar[], et
            # PostgreSQL ne sait pas la croiser avec un tableau de textes. Sans
            # conversion, filtrer par couleur répondait en erreur.
            clauses.append("CAST(sc.color_identity AS text[]) && CAST(:colors AS text[])")
            params["colors"] = [c for c in wanted if c != "C"]
        if "C" in wanted:
            clauses.append("(sc.color_identity IS NULL OR cardinality(sc.color_identity) = 0)")
        if clauses:
            conditions.append("(" + " OR ".join(clauses) + ")")
    if types:
        type_clauses = []
        for idx, type_name in enumerate(types):
            key = f"type{idx}"
            type_clauses.append(f"sc.type_line ILIKE :{key}")
            params[key] = f"%{type_name}%"
        conditions.append("(" + " OR ".join(type_clauses) + ")")
    return conditions


def list_items(
    user_id: int,
    *,
    nom: str = "",
    motif: str = "",
    colors: list[str] | None = None,
    types: list[str] | None = None,
    rarities: list[str] | None = None,
    sets: list[str] | None = None,
    finishes: list[str] | None = None,
    in_deck: str = "",
    edition: str = "",
    game_changer: bool = False,
    sort: str = "name",
    limit: int = 60,
    offset: int = 0,
) -> dict:
    """Liste paginee des exemplaires, avec filtres et usage en deck.

    nom et motif : la recherche, sous la forme du catalogue puis en expression
    reguliere pour les noms imprimes des autres langues.

    in_deck : "yes" ou "no" selon que la carte figure dans un deck, "free"
    quand il en reste un exemplaire libre, "taken" quand ils sont tous pris.
    edition="unknown" ne garde que les exemplaires dont l'edition reste a
    preciser, game_changer que ceux qui portent la pastille « GC ».
    """
    where = ["uc.user_id = :uid"]
    params: dict[str, Any] = {"uid": user_id}
    with SessionLocal() as session:
        inventaire = Inventaire.charger(session, user_id)
    if in_deck in (LIBRE, UTILISEE, "yes", "no"):
        # La reponse vient de l'inventaire : la recalculer ici en donnerait un
        # jour une autre que la vignette. Jointure, et non « = ANY(...) » :
        # comparer chaque ligne a des milliers de cles prenait 16 s sur une
        # collection de 12 000 lignes.
        where.append(f"""uc.id IN (
            SELECT mienne.id
            FROM user_collection mienne
            JOIN unnest(CAST(:cles AS text[])) AS retenue(cle)
              ON retenue.cle = {cle_sql("mienne.card_name")}
            WHERE mienne.user_id = :uid)""")
        params["cles"] = (inventaire.cles_de_statut(in_deck) if in_deck in (LIBRE, UTILISEE)
                          else inventaire.cles_en_deck(in_deck == "yes"))
    if edition == "unknown":
        where.append("uc.printing_id IS NULL")
    if game_changer:
        where.append("sc.game_changer")

    if nom:
        # Le nom stocke est l'anglais : sans la seconde branche, chercher
        # « Oiseaux de paradis » ne trouvait pas Birds of Paradise pourtant
        # presente. « ~* » se lit par l'index trigram de printed_name.
        where.append("""(
            strpos(COALESCE(sc.normalized_name, mm_normalize_name(uc.card_name)), :nom) > 0
            OR EXISTS (
                SELECT 1 FROM scryfall_card_printings tr
                WHERE tr.card_id = uc.card_id
                  AND tr.printed_name ~* :motif
            )
        )""")
        params.update(nom=nom, motif=motif)
    if sets:
        where.append("UPPER(COALESCE(pd.set_code, pf.set_code, uc.set_code)) = ANY(:sets)")
        params["sets"] = [s.upper() for s in sets]
    if finishes:
        where.append("uc.finish = ANY(:finishes)")
        params["finishes"] = [_clean_finish(f) for f in finishes]
    if rarities:
        where.append("COALESCE(pd.rarity, pf.rarity) = ANY(:rarities)")
        params["rarities"] = [r.lower() for r in rarities]
    where += _filtres_de_carte(colors, types, params)

    order = SORTS.get(sort, SORTS["name"])
    where_sql = " AND ".join(where)

    query = f"""
        SELECT uc.id, uc.card_name, uc.quantity, uc.finish, uc.language,
               uc.condition, uc.location, uc.note, uc.added_at, uc.updated_at,
               (uc.printing_id IS NULL)                           AS printing_unknown,
               COALESCE(pd.scryfall_id, pf.scryfall_id)           AS scryfall_id,
               UPPER(COALESCE(pd.set_code, pf.set_code, uc.set_code)) AS set_code,
               COALESCE(pd.collector_number, pf.collector_number,
                        uc.collector_number)                       AS collector_number,
               COALESCE(pd.rarity, pf.rarity)                     AS rarity,
               COALESCE(pd.image_small, pp.image_small, pf.image_small)   AS image_small,
               COALESCE(pd.image_normal, pp.image_normal, pf.image_normal) AS image_normal,
               COALESCE(pd.scryfall_uri, pf.scryfall_uri)         AS scryfall_uri,
               COALESCE(pd.artist, pf.artist)                     AS artist,
               st.name                                            AS set_name,
               st.icon_svg_uri                                    AS set_icon,
               sc.type_line, sc.mana_cost, sc.mana_value, sc.colors,
               sc.color_identity, sc.oracle_text,
               COALESCE(sc.game_changer, false)                   AS game_changer,
               {_UNIT_PRICE_SQL} AS unit_price,
               {_RARITY_RANK_SQL} AS rarity_rank,
               COUNT(*) OVER () AS total_count
        FROM user_collection uc
        {_ENRICH_SQL}
        WHERE {where_sql}
        ORDER BY {order}
        LIMIT :limit OFFSET :offset
    """
    params["limit"] = max(1, min(limit, 500))
    params["offset"] = max(0, offset)

    with SessionLocal() as session:
        rows = session.execute(text(query), params).fetchall()
        usage = _deck_usage(session, user_id)

    total = rows[0].total_count if rows else 0
    items = []
    for row in rows:
        item = _row_to_item(row)
        item["in_decks"] = usage.get(_key(row.card_name), [])
        # `quantity` compte cette ligne, `owned` toutes les editions de la
        # carte : trois Sol Ring de trois editions, deux decks, il en reste un
        # libre — et non aucun sur chacune des trois lignes.
        item.update(inventaire.champs(row.card_name))
        items.append(item)

    return {"items": items, "total": total, "limit": params["limit"], "offset": params["offset"]}


def missing_game_changers(
    user_id: int,
    *,
    nom: str = "",
    motif: str = "",
    colors: list[str] | None = None,
    types: list[str] | None = None,
    rarities: list[str] | None = None,
    sets: list[str] | None = None,
    finishes: list[str] | None = None,
    in_deck: str = "",
    edition: str = "",
    sort: str = "name",
) -> list[dict]:
    """Les Game Changers que l'on n'a pas, sous les mêmes filtres que la liste.

    L'extension et la rareté désignent aussi l'édition montrée : sous « Dominaria
    Remastered », une carte se voit dans cette extension.
    """
    # Une finition, une édition à préciser, un exemplaire libre ou pris : ces filtres
    # décrivent ce que l'on a, aucune autre carte n'y répond.
    if finishes or edition == "unknown" or in_deck in (LIBRE, UTILISEE):
        return []

    params: dict[str, Any] = {"uid": user_id}
    where = ["sc.game_changer", *_filtres_de_carte(colors, types, params)]
    if nom:
        where.append("""(strpos(sc.normalized_name, :nom) > 0 OR EXISTS (
            SELECT 1 FROM scryfall_card_printings tr
            WHERE tr.card_id = sc.id AND tr.printed_name ~* :motif))""")
        params.update(nom=nom, motif=motif)
    editions = ["p.card_id = sc.id", "p.lang = 'en'", "p.digital IS NOT TRUE"]
    if sets:
        editions.append("UPPER(p.set_code) = ANY(:sets)")
        params["sets"] = [s.upper() for s in sets]
    if rarities:
        editions.append("p.rarity = ANY(:rarities)")
        params["rarities"] = [r.lower() for r in rarities]
    # Ni date d'ajout ni quantité : à ces tris, une carte que l'on n'a pas suit son nom.
    order = SORTS["name"] if sort in ("recent", "oldest", "quantity") else SORTS.get(
        sort, SORTS["name"])

    query = f"""
        SELECT sc.name AS card_name, sc.mana_value, p.scryfall_id, p.set_code,
               p.image_small, p.image_normal, p.rarity_rank,
               -- Ce que coûte une carte à acquérir : sa cote la plus basse.
               cm.price AS unit_price
        FROM scryfall_cards sc
        JOIN LATERAL (
            SELECT p.scryfall_id, UPPER(p.set_code) AS set_code, p.image_small, p.image_normal,
                   array_position(ARRAY['common', 'uncommon', 'rare', 'mythic'],
                                  p.rarity::text) AS rarity_rank
            FROM scryfall_card_printings p
            LEFT JOIN scryfall_mtg_sets ms ON LOWER(ms.code) = LOWER(p.set_code)
            LEFT JOIN user_preferred_printings choix
                   ON choix.user_id = :uid AND choix.scryfall_id = p.scryfall_id
            WHERE {" AND ".join(editions)}
            -- L'édition que l'utilisateur a choisie, puis le même défaut que sur
            -- toutes les vignettes.
            ORDER BY (choix.scryfall_id IS NOT NULL) DESC,
                     (p.set_code NOT ILIKE 'sl%'
                      AND LOWER(p.set_code) NOT IN ('mar', 'lmar', 'pza', 'tle')) DESC,
                     (p.image_normal IS NOT NULL) DESC,
                     (p.promo IS NOT TRUE) DESC,
                     (COALESCE(ms.set_type, '') NOT IN ('promo', 'memorabilia')) DESC,
                     p.released_at DESC NULLS LAST
            LIMIT 1
        ) p ON TRUE
        LEFT JOIN card_min_price cm ON cm.card_id = sc.id
        WHERE {" AND ".join(where)}
        ORDER BY {order}
    """
    with SessionLocal() as session:
        rows = session.execute(text(query), params).fetchall()
        inventaire = Inventaire.charger(session, user_id)
    cards = [{
        "card_name": row.card_name,
        "scryfall_id": row.scryfall_id,
        "set_code": row.set_code,
        "image_small": row.image_small,
        "image_normal": row.image_normal,
        "game_changer": True,
        "unit_price": float(row.unit_price) if row.unit_price is not None else None,
        **inventaire.champs(row.card_name),
    } for row in rows]
    # Un deck peut citer une carte que l'on n'a pas.
    return [card for card in cards if not card["owned"]
            and (in_deck not in ("yes", "no") or (card["deck_count"] > 0) is (in_deck == "yes"))]


def facets(user_id: int) -> dict:
    """Valeurs disponibles pour les filtres, avec leur effectif.

    Une seule passe d'enrichissement alimente les cinq facettes.
    """
    enriched = """
        WITH enriched AS (
            SELECT UPPER(COALESCE(pd.set_code, pf.set_code, uc.set_code)) AS set_code,
                   COALESCE(pd.rarity, pf.rarity) AS rarity,
                   uc.finish,
                   sc.color_identity,
                   sc.type_line
            FROM user_collection uc
            LEFT JOIN scryfall_card_printings pd ON pd.id = uc.printing_id
            LEFT JOIN LATERAL (
                SELECT p.set_code, p.rarity
                FROM scryfall_card_printings p
                WHERE uc.printing_id IS NULL
                  AND p.card_id = uc.card_id AND p.lang = 'en'
                ORDER BY p.released_at DESC NULLS LAST LIMIT 1
            ) pf ON TRUE
            LEFT JOIN scryfall_cards sc ON sc.id = uc.card_id
            WHERE uc.user_id = :uid
        )
    """

    with SessionLocal() as session:
        sets = session.execute(text(enriched + """
            SELECT e.set_code AS code, MAX(st.name) AS name, COUNT(*) AS n
            FROM enriched e
            LEFT JOIN scryfall_mtg_sets st ON UPPER(st.code) = e.set_code
            WHERE e.set_code IS NOT NULL
            GROUP BY 1 ORDER BY n DESC LIMIT 60
        """), {"uid": user_id}).fetchall()

        rarities = session.execute(text(enriched + """
            SELECT rarity, COUNT(*) AS n FROM enriched
            WHERE rarity IS NOT NULL GROUP BY 1
        """), {"uid": user_id}).fetchall()

        finishes = session.execute(text("""
            SELECT finish, COUNT(*) AS n FROM user_collection
            WHERE user_id = :uid GROUP BY 1
        """), {"uid": user_id}).fetchall()

        unknown = session.execute(text("""
            SELECT COUNT(*) FROM user_collection
            WHERE user_id = :uid AND printing_id IS NULL
        """), {"uid": user_id}).scalar()

        changers = session.execute(text("""
            SELECT COUNT(*) FROM user_collection uc
            JOIN scryfall_cards sc ON sc.id = uc.card_id
            WHERE uc.user_id = :uid AND sc.game_changer
        """), {"uid": user_id}).scalar()

        colors = session.execute(text(enriched + """
            SELECT c.color, COUNT(*) AS n
            FROM enriched e
            CROSS JOIN LATERAL unnest(
                CASE WHEN COALESCE(cardinality(e.color_identity), 0) = 0 THEN ARRAY['C']
                     ELSE e.color_identity END
            ) AS c(color)
            GROUP BY 1
        """), {"uid": user_id}).fetchall()

        types = session.execute(text(enriched + """
            SELECT t.label, COUNT(*) AS n
            FROM enriched e
            CROSS JOIN LATERAL (
                SELECT unnest(ARRAY[
                    'Creature', 'Instant', 'Sorcery', 'Artifact',
                    'Enchantment', 'Planeswalker', 'Land', 'Battle'
                ]) AS label
            ) t
            WHERE e.type_line ILIKE '%' || t.label || '%'
            GROUP BY 1 ORDER BY 2 DESC
        """), {"uid": user_id}).fetchall()

    return {
        "sets": [{"code": r.code, "name": r.name or r.code, "count": r.n} for r in sets],
        "rarities": [{"value": r.rarity, "count": r.n} for r in rarities],
        "finishes": [{"value": r.finish, "count": r.n} for r in finishes],
        "colors": [{"value": r.color, "count": r.n} for r in colors],
        "types": [{"value": r.label, "count": r.n} for r in types],
        "unknown_printing": unknown or 0,
        "game_changers": changers or 0,
    }


def stats(user_id: int, *, use_cache: bool = True) -> dict:
    """Agregats du tableau de bord.

    La valorisation croise 9,5 M de lignes de prix : on la garde en cache une
    minute, les cours ne bougeant pas a la seconde.
    """
    if use_cache:
        cached = _STATS_CACHE.get(user_id)
        if cached and (_time.time() - cached[0]) < _STATS_TTL:
            return cached[1]

    result = _compute_stats(user_id)
    _STATS_CACHE[user_id] = (_time.time(), result)
    return result


def invalidate_stats(user_id: int) -> None:
    """A appeler apres toute ecriture en collection."""
    _STATS_CACHE.pop(user_id, None)


def _compute_stats(user_id: int) -> dict:
    with SessionLocal() as session:
        base = session.execute(text("""
            SELECT COUNT(*)                                   AS lines,
                   COALESCE(SUM(quantity), 0)                 AS copies,
                   COUNT(*) FILTER (WHERE finish <> 'nonfoil') AS foils,
                   COUNT(*) FILTER (WHERE printing_id IS NULL) AS sans_edition,
                   MAX(updated_at)                            AS last_update,
                   MIN(added_at)                              AS first_add
            FROM user_collection WHERE user_id = :uid
        """), {"uid": user_id}).fetchone()

        value = session.execute(text(f"""
            SELECT COALESCE(SUM({_UNIT_PRICE_SQL} * uc.quantity), 0) AS total,
                   COUNT(*) FILTER (WHERE {_UNIT_PRICE_SQL} IS NULL) AS unpriced
            FROM user_collection uc
            {_ENRICH_SQL}
            WHERE uc.user_id = :uid
        """), {"uid": user_id}).fetchone()

        decks = session.execute(text("""
            SELECT COUNT(*) AS n, MAX(COALESCE(fetched_at, created_at)) AS last_deck
            FROM user_moxfield_decks WHERE user_id = :uid
        """), {"uid": user_id}).fetchone()

        recent = session.execute(text("""
            SELECT COUNT(*) AS n FROM user_collection
            WHERE user_id = :uid AND added_at > NOW() - INTERVAL '30 days'
        """), {"uid": user_id}).scalar()

        bilan = Inventaire.charger(session, user_id).bilan()

        top = session.execute(text(f"""
            SELECT uc.card_name, uc.quantity, uc.finish,
                   UPPER(COALESCE(pd.set_code, pf.set_code, uc.set_code)) AS set_code,
                   COALESCE(pd.image_normal, pp.image_normal, pf.image_normal) AS image_normal,
                   COALESCE(pd.scryfall_id, pf.scryfall_id)        AS scryfall_id,
                   {_UNIT_PRICE_SQL} AS unit_price
            FROM user_collection uc
            {_ENRICH_SQL}
            WHERE uc.user_id = :uid AND {_UNIT_PRICE_SQL} IS NOT NULL
            ORDER BY {_UNIT_PRICE_SQL} DESC
            LIMIT 6
        """), {"uid": user_id}).fetchall()

    return {
        "lines": base.lines,
        "copies": int(base.copies),
        "distinct_cards": bilan["cards"],
        "foils": base.foils,
        # Des lignes, comme la liste « À préciser » et son filtre.
        # `availability` compte, lui, les exemplaires.
        "unknown_printing": base.sans_edition,
        "decks": decks.n,
        "added_last_30d": recent or 0,
        # Des cartes, et non des lignes : trois editions de Sol Ring dont une
        # est jouee ne font pas deux cartes inutilisees.
        "dormant": bilan["idle"],
        "availability": bilan,
        "value_eur": round(float(value.total or 0), 2),
        "unpriced": value.unpriced or 0,
        "last_update": _iso(base.last_update),
        "first_add": _iso(base.first_add),
        "last_deck": _iso(decks.last_deck),
        "top_cards": [
            {
                "card_name": r.card_name,
                "quantity": r.quantity,
                "finish": r.finish,
                "set_code": r.set_code,
                "image_normal": r.image_normal,
                "scryfall_id": r.scryfall_id,
                "unit_price": float(r.unit_price) if r.unit_price is not None else None,
            }
            for r in top
        ],
    }


def recent_items(user_id: int, limit: int = 12) -> list[dict]:
    """Derniers exemplaires ajoutes, pour le fil d'activite."""
    return list_items(user_id, sort="recent", limit=limit)["items"]


def dormant_items(user_id: int, limit: int = 24) -> list[dict]:
    """Rares et mythiques possédées qu'aucun deck ne cite, les plus chères d'abord."""
    query = f"""
        SELECT uc.id, uc.card_name, uc.quantity, uc.finish, uc.language,
               uc.condition, uc.location, uc.note, uc.added_at, uc.updated_at,
               (uc.printing_id IS NULL)                           AS printing_unknown,
               COALESCE(pd.scryfall_id, pf.scryfall_id)        AS scryfall_id,
               UPPER(COALESCE(pd.set_code, pf.set_code, uc.set_code)) AS set_code,
               COALESCE(pd.collector_number, pf.collector_number,
                        uc.collector_number)                    AS collector_number,
               COALESCE(pd.rarity, pf.rarity)                  AS rarity,
               COALESCE(pd.image_small, pp.image_small, pf.image_small)   AS image_small,
               COALESCE(pd.image_normal, pp.image_normal, pf.image_normal) AS image_normal,
               COALESCE(pd.scryfall_uri, pf.scryfall_uri)      AS scryfall_uri,
               COALESCE(pd.artist, pf.artist)                  AS artist,
               st.name AS set_name, st.icon_svg_uri AS set_icon,
               sc.type_line, sc.mana_cost, sc.mana_value, sc.colors,
               sc.color_identity, sc.oracle_text,
               COALESCE(sc.game_changer, false) AS game_changer,
               {_UNIT_PRICE_SQL} AS unit_price
        FROM user_collection uc
        JOIN unnest(CAST(:cles AS text[])) AS dormante(cle)
          ON dormante.cle = {cle_sql("uc.card_name")}
        {_ENRICH_SQL}
        WHERE uc.user_id = :uid
          AND COALESCE(pd.rarity, pf.rarity) IN ('rare', 'mythic')
        ORDER BY {_UNIT_PRICE_SQL} DESC NULLS LAST
        LIMIT :limit
    """
    with SessionLocal() as session:
        inventaire = Inventaire.charger(session, user_id)
        rows = session.execute(text(query), {
            "uid": user_id, "limit": limit,
            "cles": inventaire.cles_en_deck(False)}).fetchall()
    return inventaire.completer([_row_to_item(r) for r in rows])


# ── Ecriture ──────────────────────────────────────────────────────────────────

def _resolve_printing(session: Any, name: str, set_code: str | None,
                      collector_number: str | None, *, guess: bool = True) -> dict:
    """Identifie l'impression et la carte d'un exemplaire.

    Materialiser card_id / printing_id des l'ajout evite de resoudre le nom a
    chaque lecture de la collection.

    guess=False : sans extension, l'edition n'est pas devinee. Choisir la plus
    recente faisait passer pour possedee une edition que personne n'avait
    designee ; l'exemplaire reste « edition a preciser ».
    """
    if set_code and collector_number:
        row = session.execute(text("""
            SELECT p.id, p.card_id, p.scryfall_id, p.set_code, p.collector_number
            FROM scryfall_card_printings p
            JOIN scryfall_cards c ON c.id = p.card_id
            WHERE p.set_code = LOWER(:set) AND p.collector_number = :num
              AND p.lang = 'en'
              -- Cartes d'art (« Card // Card ») : hors du projet. Une ligne
              -- « Minas Tirith (ALTR) 12 » retombe sur la vraie carte par son nom.
              AND c.type_line NOT LIKE 'Card%'
            LIMIT 1
        """), {"set": set_code, "num": collector_number}).fetchone()
        if row:
            return {
                "printing_id": row.id, "card_id": row.card_id,
                "scryfall_id": row.scryfall_id,
                "set_code": row.set_code.upper(),
                "collector_number": row.collector_number,
            }

    # Le nom peut ne citer que la face avant d'une carte recto-verso. Une
    # édition qui n'offre que des cartes d'art (ALTR, AMOM…) ne donne rien :
    # on retente alors sans elle, pour trouver la vraie carte.
    if not set_code and not guess:
        return {
            "printing_id": None, "scryfall_id": None,
            "card_id": _resolve_card_id(session, name),
            "set_code": None, "collector_number": collector_number,
        }

    art_set = bool(set_code) and bool(session.execute(text("""
        SELECT 1 FROM scryfall_mtg_sets
        WHERE LOWER(code) = LOWER(:set) AND set_type = 'memorabilia'
    """), {"set": set_code}).scalar())
    row = None
    nom = nom_sql(":name")
    for edition in ([set_code, None] if art_set else [set_code]):
        row = session.execute(text(f"""
        SELECT p.id, p.card_id, p.scryfall_id, p.set_code, p.collector_number
        FROM scryfall_card_printings p
        JOIN scryfall_cards c ON c.id = p.card_id
        WHERE (c.normalized_name = {nom}
               OR split_part(c.normalized_name, ' // ', 1) = {nom})
          AND c.type_line NOT LIKE 'Card%'
          AND p.lang = 'en'
          AND (:set IS NULL OR p.set_code = LOWER(:set))
        ORDER BY (c.normalized_name = {nom}) DESC,
                 (p.set_code NOT ILIKE 'sl%' AND LOWER(p.set_code) NOT IN ('mar', 'lmar', 'pza', 'tle')) DESC,
                 (p.digital IS NOT TRUE) DESC,
                 (p.image_normal IS NOT NULL) DESC, p.released_at DESC NULLS LAST
        LIMIT 1
    """), {"name": name, "set": edition}).fetchone()
        if row:
            break
    if row:
        return {
            "printing_id": row.id, "card_id": row.card_id,
            "scryfall_id": row.scryfall_id,
            "set_code": row.set_code.upper(),
            "collector_number": row.collector_number,
        }

    # Carte connue mais sans impression anglaise exploitable : on garde la carte
    return {
        "printing_id": None, "card_id": _resolve_card_id(session, name), "scryfall_id": None,
        "set_code": set_code.upper() if set_code else None,
        "collector_number": collector_number,
    }


def _resolve_card_id(session: Any, name: str) -> int | None:
    """La carte designee par un nom, sans s'occuper de l'edition."""
    nom = nom_sql(":name")
    return session.execute(text(f"""
        SELECT sc.id FROM scryfall_cards sc
        WHERE (sc.normalized_name = {nom}
               OR split_part(sc.normalized_name, ' // ', 1) = {nom})
          -- Cartes d'art (« Card // Card ») : hors du projet.
          AND sc.type_line NOT LIKE 'Card%'
        ORDER BY (sc.normalized_name = {nom}) DESC,
                 (EXISTS (SELECT 1 FROM scryfall_card_printings q WHERE q.card_id = sc.id AND q.digital IS NOT TRUE)) DESC,
                 (sc.type_line NOT ILIKE '%Token%') DESC, sc.id
        LIMIT 1
    """), {"name": name}).scalar()


_UPSERT_SQL = """
    INSERT INTO user_collection (
        user_id, card_name, quantity, set_code, collector_number,
        finish, language, condition, location, note, scryfall_id,
        card_id, printing_id, raw_line, added_at, updated_at
    ) VALUES (
        :uid, :name, :qty, :set, :num, :finish, :lang, :cond, :loc, :note, :sid,
        :card_id, :printing_id, :raw, NOW(), NOW()
    )
    ON CONFLICT (user_id, LOWER(TRIM(card_name)), COALESCE(set_code, ''),
                 COALESCE(collector_number, ''), finish, language,
                 COALESCE(condition, ''))
    DO UPDATE SET quantity   = user_collection.quantity + EXCLUDED.quantity,
                  updated_at = NOW(),
                  scryfall_id = COALESCE(user_collection.scryfall_id,
                                         EXCLUDED.scryfall_id),
                  card_id     = COALESCE(user_collection.card_id,
                                         EXCLUDED.card_id),
                  printing_id = COALESCE(user_collection.printing_id,
                                         EXCLUDED.printing_id)
"""


def add_item(
    user_id: int,
    card_name: str,
    *,
    quantity: int = 1,
    set_code: str | None = None,
    collector_number: str | None = None,
    finish: str = "nonfoil",
    language: str = DEFAULT_LANGUAGE,
    condition: str | None = None,
    location: str | None = None,
    note: str | None = None,
    resolve: bool = True,
) -> dict:
    """Ajoute des exemplaires. Incremente la ligne si elle existe deja."""
    card_name = (card_name or "").strip()
    if not card_name:
        raise ValueError("Nom de carte manquant")
    quantity = max(1, int(quantity))
    finish = _clean_finish(finish)
    language = (language or DEFAULT_LANGUAGE).strip().lower()[:8]

    with SessionLocal() as session:
        scryfall_id = None
        card_id = None
        printing_id = None
        if resolve:
            found = _resolve_printing(session, card_name, set_code, collector_number,
                                      guess=False)
            scryfall_id = found["scryfall_id"]
            card_id = found["card_id"]
            printing_id = found["printing_id"]
            set_code = found["set_code"]
            collector_number = found["collector_number"]
            # Un exemplaire etranger prend l'impression de sa langue, quand
            # l'edition en a une.
            if printing_id and language != DEFAULT_LANGUAGE:
                localized = _localized_printing(session, printing_id, language)
                if localized is not None:
                    printing_id = localized.id
                    scryfall_id = localized.scryfall_id

        row = session.execute(text(_UPSERT_SQL + " RETURNING id, quantity"), {
            "uid": user_id, "name": card_name, "qty": quantity,
            "set": set_code, "num": collector_number, "finish": finish,
            "lang": language, "cond": condition, "loc": location, "note": note,
            "sid": scryfall_id, "card_id": card_id, "printing_id": printing_id,
            "raw": f"{quantity} {card_name}" + (f" ({set_code})" if set_code else ""),
        }).fetchone()
        session.commit()

    invalidate_stats(user_id)
    return {"id": row.id, "quantity": row.quantity, "card_name": card_name,
            "set_code": set_code, "finish": finish}


def _localized_printing(session: Any, printing_id: int, language: str) -> Any:
    """L'impression de meme extension et meme numero, dans une autre langue.

    Scryfall decrit chaque langue comme une impression a part, avec son
    illustration et son produit Cardmarket. None si la langue n'existe pas
    pour cette edition : l'exemplaire garde alors l'impression anglaise.
    """
    return session.execute(text("""
        SELECT loc.id, loc.card_id, UPPER(loc.set_code) AS set_code,
               loc.collector_number, loc.scryfall_id
        FROM scryfall_card_printings base
        JOIN scryfall_card_printings loc
          ON loc.card_id = base.card_id
         AND LOWER(loc.set_code) = LOWER(base.set_code)
         AND loc.collector_number = base.collector_number
         AND loc.lang = :lang
        WHERE base.id = :pid
        LIMIT 1
    """), {"pid": printing_id, "lang": language}).fetchone()


def _together(*texts: str | None) -> str | None:
    """Les notes, ou les rangements, de deux lignes que l'on réunit : rien ne se
    perd ni ne se répète. « Boîte 1 » n'est pas déjà dite par « Boîte 10 »."""
    parts = [part for written in filter(None, texts) for part in written.split(" ; ")]
    return " ; ".join(dict.fromkeys(parts)) or None


def reassign_item(
    user_id: int,
    item_id: int,
    *,
    scryfall_id: str | None = None,
    finish: str | None = None,
    language: str | None = None,
    condition: str | None = None,
    location: str | None = None,
    note: str | None = None,
    quantity: int | None = None,
) -> dict | None:
    """Change l'édition, la finition, la langue ou l'état d'exemplaires.

    `quantity` limite le changement à une partie de la ligne : deux Sol Ring
    enregistrés ensemble peuvent ainsi recevoir chacun leur édition. La ligne
    se scinde, et les exemplaires déplacés rejoignent la ligne qui porte déjà
    la même description, s'il en existe une — la contrainte d'unicité de la
    collection faisait autrefois échouer le changement au lieu de fusionner.

    `condition`, `location` et `note` vides s'effacent ; ils sont ceux des
    exemplaires déplacés, jamais ceux de la ligne rejointe. Renvoie la ligne qui
    porte désormais ces exemplaires, ou None si l'exemplaire ou l'édition est
    inconnu.
    """
    with SessionLocal() as session:
        row = session.execute(text("""
            SELECT id, card_name, quantity, set_code, collector_number, finish,
                   language, condition, location, note, card_id, printing_id,
                   scryfall_id
            FROM user_collection
            WHERE id = :id AND user_id = :uid
            FOR UPDATE
        """), {"id": item_id, "uid": user_id}).fetchone()
        if row is None:
            return None

        target = {
            "set": row.set_code, "num": row.collector_number,
            "pid": row.printing_id, "sid": row.scryfall_id, "cid": row.card_id,
            "finish": row.finish, "lang": row.language, "cond": row.condition,
        }

        def take(printing: Any) -> None:
            target.update(set=printing.set_code, num=printing.collector_number,
                          pid=printing.id, sid=printing.scryfall_id,
                          cid=printing.card_id or target["cid"])

        if scryfall_id:
            printing = session.execute(text("""
                SELECT id, card_id, UPPER(set_code) AS set_code, collector_number,
                       scryfall_id
                FROM scryfall_card_printings WHERE scryfall_id = :sid
            """), {"sid": scryfall_id}).fetchone()
            if printing is None:
                return None
            take(printing)
        if finish is not None:
            target["finish"] = _clean_finish(finish)
        if language is not None:
            target["lang"] = (language or DEFAULT_LANGUAGE).strip().lower()[:8]
        if condition is not None:
            target["cond"] = condition.strip().upper() or None
            if target["cond"] not in CONDITIONS:
                target["cond"] = None

        # L'impression suit la langue de l'exemplaire, quand elle existe.
        if target["pid"]:
            localized = _localized_printing(session, target["pid"], target["lang"])
            if localized is not None:
                take(localized)

            # Une finition que l'édition n'offre pas cède la place à la
            # sienne : un exemplaire non foil d'une édition toute foil n'existe
            # pas. Seul le catalogue du poste connaît les finitions.
            offered = session.execute(text(f"""
                SELECT {printing_finishes_sql(session)}
                FROM scryfall_card_printings p WHERE p.id = :pid
            """), {"pid": target["pid"]}).scalar()
            if offered and target["finish"] not in offered:
                target["finish"] = _clean_finish(offered[0])

        moved = row.quantity if quantity is None else max(1, min(int(quantity), row.quantity))
        whole = moved == row.quantity
        params = {**target, "uid": user_id, "id": row.id, "name": row.card_name,
                  "moved": moved,
                  "loc": row.location if location is None else location.strip() or None,
                  "note": row.note if note is None else note.strip() or None}

        other = session.execute(text("""
            SELECT id, location, note FROM user_collection
            WHERE user_id = :uid AND id <> :id
              AND LOWER(TRIM(card_name)) = LOWER(TRIM(:name))
              AND COALESCE(set_code, '') = COALESCE(:set, '')
              AND COALESCE(collector_number, '') = COALESCE(:num, '')
              AND finish = :finish AND language = :lang
              AND COALESCE(condition, '') = COALESCE(:cond, '')
        """), params).fetchone()

        if other is not None:
            session.execute(text("""
                UPDATE user_collection
                   SET quantity = quantity + :moved, updated_at = NOW(),
                       printing_id = COALESCE(printing_id, :pid),
                       scryfall_id = COALESCE(scryfall_id, :sid),
                       card_id = COALESCE(card_id, :cid),
                       location = :loc, note = :note
                 WHERE id = :other
            """), {**params, "other": other.id,
                   "loc": _together(other.location, params["loc"]),
                   "note": _together(other.note, params["note"])})
            result_id = other.id
        elif whole:
            session.execute(text("""
                UPDATE user_collection
                   SET set_code = :set, collector_number = :num,
                       printing_id = :pid, scryfall_id = :sid, card_id = :cid,
                       finish = :finish, language = :lang, condition = :cond,
                       location = :loc, note = :note, updated_at = NOW()
                 WHERE id = :id
            """), params)
            result_id = row.id
        else:
            result_id = session.execute(text("""
                INSERT INTO user_collection (
                    user_id, card_name, quantity, set_code, collector_number,
                    finish, language, condition, location, note, scryfall_id,
                    card_id, printing_id, raw_line, added_at, updated_at
                ) VALUES (
                    :uid, :name, :moved, :set, :num, :finish, :lang, :cond,
                    :loc, :note, :sid, :cid, :pid, :raw, NOW(), NOW()
                )
                RETURNING id
            """), {**params, "raw": f"{moved} {row.card_name}"}).scalar()

        # Ce qui reste de la ligne d'origine, quand elle n'a pas été reprise
        # telle quelle.
        if result_id != row.id:
            if whole:
                session.execute(text("DELETE FROM user_collection WHERE id = :id"),
                                {"id": row.id})
            else:
                session.execute(text("""
                    UPDATE user_collection SET quantity = quantity - :moved,
                           updated_at = NOW()
                    WHERE id = :id
                """), params)

        result = session.execute(text("""
            SELECT id, card_name, quantity, set_code FROM user_collection WHERE id = :id
        """), {"id": result_id}).fetchone()
        session.commit()

    invalidate_stats(user_id)
    return {"id": result.id, "card_name": result.card_name,
            "quantity": result.quantity, "set_code": result.set_code,
            "merged": other is not None}


def set_item_printing(user_id: int, item_id: int, scryfall_id: str,
                      quantity: int | None = None) -> dict | None:
    """Fixe l'édition possédée d'exemplaires (voir reassign_item)."""
    return reassign_item(user_id, item_id, scryfall_id=scryfall_id, quantity=quantity)


# Cle d'une carte dans les preferences d'edition : son nom normalise, replie
# sur la face avant comme partout ailleurs — les listes ne citent souvent
# qu'elle d'une carte recto-verso.
_CARD_KEY_SQL = cle_sql(":name")


def set_preferred_printing(user_id: int, card_name: str, scryfall_id: str) -> dict | None:
    """Retient l'edition qu'un utilisateur veut voir pour une carte.

    Independante de la possession : une carte que l'on n'a pas encore garde
    ainsi l'edition choisie, et les ecrans cessent d'en decider a sa place par
    heuristique. Renvoie None si l'edition ou la carte est inconnue.
    """
    with SessionLocal() as session:
        printing = session.execute(text("""
            SELECT p.scryfall_id, UPPER(p.set_code) AS set_code, c.name
            FROM scryfall_card_printings p
            JOIN scryfall_cards c ON c.id = p.card_id
            WHERE p.scryfall_id = :sid
        """), {"sid": scryfall_id}).fetchone()
        if printing is None:
            return None

        session.execute(text(f"""
            INSERT INTO user_preferred_printings (user_id, card_key, scryfall_id)
            VALUES (:uid, {_CARD_KEY_SQL}, :sid)
            ON CONFLICT (user_id, card_key) DO UPDATE
              SET scryfall_id = EXCLUDED.scryfall_id, updated_at = NOW()
        """), {"uid": user_id, "name": card_name, "sid": scryfall_id})
        session.commit()

    return {"card_name": printing.name, "scryfall_id": printing.scryfall_id,
            "set_code": printing.set_code}


def get_preferred_printing(user_id: int, card_name: str) -> str | None:
    """L'edition retenue pour cette carte, si l'utilisateur en a choisi une."""
    with SessionLocal() as session:
        return session.execute(text(f"""
            SELECT scryfall_id FROM user_preferred_printings
            WHERE user_id = :uid AND card_key = {_CARD_KEY_SQL}
        """), {"uid": user_id, "name": card_name}).scalar()


def clear_preferred_printing(user_id: int, card_name: str) -> bool:
    """Rend le choix de l'edition a l'heuristique par defaut."""
    with SessionLocal() as session:
        result = session.execute(text(f"""
            DELETE FROM user_preferred_printings
            WHERE user_id = :uid AND card_key = {_CARD_KEY_SQL}
        """), {"uid": user_id, "name": card_name})
        session.commit()
        return result.rowcount > 0


def update_item(user_id: int, item_id: int, **fields: Any) -> dict | None:
    """Met à jour un exemplaire. quantity <= 0 le supprime ; un rangement ou une
    note vides s'effacent, et un champ absent ou nul ne change rien.

    Finition, langue et état changent la description de l'exemplaire : ils
    passent par reassign_item, avec le rangement et la note, et fusionnent avec
    une ligne déjà identique. La quantité s'applique alors en écart, pour ne pas
    écraser celle de la ligne rejointe.
    """
    identity = {k: str(fields[k]) for k in ("finish", "language", "condition")
                if fields.get(k) is not None}
    texts = {k: str(fields[k]).strip() for k in ("location", "note")
             if fields.get(k) is not None}
    updates: dict[str, Any] = {} if identity else {k: v or None for k, v in texts.items()}
    if fields.get("quantity") is not None:
        updates["quantity"] = int(fields["quantity"])
    if not identity and not updates:
        return None

    merged = False
    if identity:
        with SessionLocal() as session:
            before = session.execute(text("""
                SELECT quantity FROM user_collection WHERE id = :id AND user_id = :uid
            """), {"id": item_id, "uid": user_id}).scalar()
        moved = reassign_item(user_id, item_id, **identity, **texts)
        if moved is None:
            return None
        merged = moved["merged"]
        if moved["id"] != item_id and "quantity" in updates:
            updates["quantity"] += moved["quantity"] - int(before)
        item_id = moved["id"]
        if not updates:
            return {"id": item_id, "card_name": moved["card_name"],
                    "quantity": moved["quantity"], "merged": merged}

    if updates.get("quantity", 1) <= 0:
        delete_item(user_id, item_id)
        return {"deleted": True, "id": item_id}

    assignments = ", ".join(f"{k} = :{k}" for k in updates)
    params = {**updates, "uid": user_id, "id": item_id}

    with SessionLocal() as session:
        row = session.execute(text(f"""
            UPDATE user_collection SET {assignments}, updated_at = NOW()
            WHERE id = :id AND user_id = :uid
            RETURNING id, card_name, quantity
        """), params).fetchone()
        session.commit()
    invalidate_stats(user_id)
    if row is None:
        return None
    return {"id": row.id, "card_name": row.card_name, "quantity": row.quantity,
            "merged": merged}


def delete_item(user_id: int, item_id: int) -> bool:
    with SessionLocal() as session:
        row = session.execute(text(
            "DELETE FROM user_collection WHERE id = :id AND user_id = :uid RETURNING id"
        ), {"id": item_id, "uid": user_id}).fetchone()
        session.commit()
    invalidate_stats(user_id)
    return row is not None


def clear_collection(user_id: int) -> int:
    with SessionLocal() as session:
        count = session.execute(text(
            "DELETE FROM user_collection WHERE user_id = :uid"
        ), {"uid": user_id}).rowcount
        session.commit()
    invalidate_stats(user_id)
    return count or 0


def bulk_add(user_id: int, entries: list[dict], *, session: Any = None) -> dict:
    """Ajoute une liste d'un bloc. Chaque entrée : name, quantity, set_code…

    `scryfall_id` désigne l'impression ; sans lui, l'édition et le numéro la
    retrouvent. Avec `session`, la liste s'écrit dans la transaction de
    l'appelant : c'est lui qui la valide, puis appelle `invalidate_stats`.

    Renvoie aussi, sous `unknown`, les cartes entrées sans édition.
    """
    if session is None:
        with SessionLocal() as own, own.begin():
            result = bulk_add(user_id, entries, session=own)
        invalidate_stats(user_id)
        return result

    lines: list[dict] = []
    errors: list[str] = []
    for entry in entries:
        name = (entry.get("name") or entry.get("card_name") or "").strip()
        if not name:
            continue
        try:
            quantity = max(1, int(entry.get("quantity", 1)))
        except (TypeError, ValueError):
            errors.append(f"{name} : quantité illisible.")
            continue
        lines.append({**entry, "name": name, "quantity": quantity})

    printings = _printings_by_scryfall(
        session, {ln["scryfall_id"] for ln in lines if ln.get("scryfall_id")})
    cards = _card_ids_by_name(session, {
        ln["name"] for ln in lines
        if not ln.get("set_code") and ln.get("scryfall_id") not in printings})
    rows = [_bulk_row(session, user_id, line, printings, cards) for line in lines]
    if rows:
        session.execute(text(_UPSERT_SQL), rows)
    return {
        "added": len(rows), "copies": sum(row["qty"] for row in rows), "errors": errors,
        "unknown": sorted({row["name"] for row in rows if row["printing_id"] is None}),
    }


def _bulk_row(session: Any, user_id: int, line: dict, printings: dict, cards: dict) -> dict:
    """Les valeurs d'une ligne de liste, impression résolue comme par `add_item`."""
    printing = printings.get(line.get("scryfall_id"))
    if printing:
        found = {**printing._mapping, "printing_id": printing.id}
    elif line.get("set_code"):
        found = {**_resolve_printing(session, line["name"], line["set_code"],
                                     line.get("collector_number"), guess=False),
                 "lang": DEFAULT_LANGUAGE}
    else:
        found = {"printing_id": None, "scryfall_id": None, "card_id": cards.get(line["name"]),
                 "set_code": None, "collector_number": line.get("collector_number"),
                 "lang": DEFAULT_LANGUAGE}

    # Sans langue écrite, celle de l'impression désignée : une promotion qui
    # n'existe qu'en japonais n'est pas un exemplaire anglais.
    language = (line.get("language") or found["lang"]).strip().lower()[:8]
    if found["printing_id"] and language != found["lang"]:
        localized = _localized_printing(session, found["printing_id"], language)
        if localized is not None:
            found["printing_id"], found["scryfall_id"] = localized.id, localized.scryfall_id
    return {
        "uid": user_id, "name": line["name"], "qty": line["quantity"],
        "set": found["set_code"], "num": found["collector_number"],
        "finish": _clean_finish(line.get("finish")), "lang": language,
        "cond": line.get("condition"), "loc": None, "note": None,
        "sid": found["scryfall_id"], "card_id": found["card_id"],
        "printing_id": found["printing_id"],
        "raw": f"{line['quantity']} {line['name']}"
               + (f" ({found['set_code']})" if found["set_code"] else ""),
    }


def _printings_by_scryfall(session: Any, scryfall_ids: set[str]) -> dict[str, Any]:
    """Les impressions que ces identifiants désignent, lues en une fois."""
    if not scryfall_ids:
        return {}
    rows = session.execute(text("""
        SELECT p.id, p.card_id, p.scryfall_id, UPPER(p.set_code) AS set_code,
               p.collector_number, p.lang
        FROM unnest(CAST(:ids AS text[])) AS w(id)
        JOIN scryfall_card_printings p ON p.scryfall_id = w.id
        JOIN scryfall_cards c ON c.id = p.card_id
        -- Cartes d'art (« Card // Card ») : hors du projet.
        WHERE c.type_line NOT LIKE 'Card%'
    """), {"ids": sorted(scryfall_ids)}).fetchall()
    return {row.scryfall_id: row for row in rows}


def _card_ids_by_name(session: Any, names: set[str]) -> dict[str, int | None]:
    """`_resolve_card_id` pour toute une liste, en une lecture.

    Ce qui n'y répond pas est cité par sa seule face avant : ces noms-là, rares,
    se cherchent un par un.
    """
    if not names:
        return {}
    rows = session.execute(text(f"""
        SELECT DISTINCT ON (w.name) w.name, sc.id
        FROM unnest(CAST(:names AS text[])) AS w(name)
        JOIN scryfall_cards sc ON sc.normalized_name = {nom_sql("w.name")}
        WHERE sc.type_line NOT LIKE 'Card%'
        ORDER BY w.name,
                 (EXISTS (SELECT 1 FROM scryfall_card_printings q WHERE q.card_id = sc.id AND q.digital IS NOT TRUE)) DESC,
                 (sc.type_line NOT ILIKE '%Token%') DESC, sc.id
    """), {"names": sorted(names)}).fetchall()
    found = {row.name: row.id for row in rows}
    return found | {name: _resolve_card_id(session, name) for name in names - found.keys()}
