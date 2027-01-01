"""Tableau de bord et profil utilisateur.

Le tableau de bord est la page d'accueil. Elle se remplit en trois lectures, de
la plus utile à la plus lente : les decks récents et les chiffres, les gestes
possibles (`accueil.actions`), puis la Buylist. Chacune peut échouer sans
emporter les autres.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import APIRouter, Request
from fastapi.responses import Response
from sqlalchemy import text

from manamind import accueil, collection_store as store
from manamind.auth import COOKIE_NAME, get_current_user
from manamind.db.engine import SessionLocal
from manamind.deck_bracket import BRACKET_NAMES, deck_brackets

from ._shared import _json_response
from .collection_v2 import OUVRABLE_SQL, _resoudre
from .decks_v2 import _ART_SQL, _LEAD_SQL

router = APIRouter()

# Au-delà, on invite explicitement à vérifier la collection.
STALE_AFTER_DAYS = 30

# Decks récents rendus à l'accueil.
RECENT_DECKS = 6


def _user(request: Request) -> dict:
    return get_current_user(mm_token=request.cookies.get(COOKIE_NAME))


def _days_since(iso: str | None) -> int | None:
    if not iso:
        return None
    try:
        moment = datetime.fromisoformat(iso)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - moment).days


def _load_profile(user_id: int) -> dict:
    with SessionLocal() as session:
        row = session.execute(text("""
            SELECT avatar_scryfall_id, avatar_card_name, banner_scryfall_id,
                   banner_card_name, favorite_commander, collection_checked_at,
                   onboarding_dismissed
            FROM user_profiles WHERE user_id = :uid
        """), {"uid": user_id}).fetchone()
    if row is None:
        return {
            "avatar_scryfall_id": None, "avatar_card_name": None,
            "banner_scryfall_id": None, "banner_card_name": None,
            "favorite_commander": None, "collection_checked_at": None,
            "onboarding_dismissed": False,
        }
    return {
        "avatar_scryfall_id": row.avatar_scryfall_id,
        "avatar_card_name": row.avatar_card_name,
        "banner_scryfall_id": row.banner_scryfall_id,
        "banner_card_name": row.banner_card_name,
        "favorite_commander": row.favorite_commander,
        "collection_checked_at": row.collection_checked_at.isoformat()
        if row.collection_checked_at else None,
        "onboarding_dismissed": bool(row.onboarding_dismissed),
    }


def _count(value: int, one: str) -> str | None:
    """« 1 deck », « 1 200 exemplaires », ou rien quand il n'y en a aucun."""
    number = f"{value:,}".replace(",", "\u202f")
    return f"{number} {one}{'s' if value > 1 else ''}" if value else None


def _progress(user: dict, profile: dict, *, copies: int, decks: int,
              opened_sets: int) -> dict:
    """Où en est l'installation : deux jalons, et deux étapes facultatives.

    Un deck et une collection suffisent à toutes les analyses, et chacun se
    passe de l'autre pour commencer. Le profil et les extensions ouvertes
    améliorent l'ensemble sans rien débloquer : les compter laissait
    l'installation « inachevée » chez qui n'en avait pas l'usage.
    """
    identity = bool(
        (user.get("display_name") or "").strip() and profile.get("avatar_scryfall_id")
    )
    steps = [
        {
            "key": "deck",
            "label": "Importer un premier deck",
            "detail": "Pour découvrir ses améliorations possibles, même sans collection.",
            "done": decks > 0,
            "optional": False,
            "value": _count(decks, "deck"),
            "href": "/collection/import?type=deck",
            "cta": "Importer un deck",
        },
        {
            "key": "collection",
            "label": "Importer ma collection",
            "detail": "Pour savoir lesquelles de vos cartes peuvent servir.",
            "done": copies > 0,
            "optional": False,
            "value": _count(copies, "exemplaire"),
            "href": "/collection/import",
            "cta": "Importer",
        },
        {
            "key": "identity",
            "label": "Compléter mon profil",
            "detail": "Un pseudo et une carte fétiche, pour que l’espace soit le vôtre.",
            "done": identity,
            "optional": True,
            "value": user.get("display_name") if identity else None,
            "href": "/profil",
            "cta": "Compléter",
        },
        {
            "key": "sets",
            "label": "Indiquer les extensions que j’ai ouvertes",
            "detail": "Leurs communes et peu communes seront supposées disponibles, "
                      "à vérifier avant de jouer.",
            "done": opened_sets > 0,
            "optional": True,
            "value": _count(opened_sets, "extension"),
            "href": "/collection/boosters",
            "cta": "Sélectionner",
        },
    ]
    needed = [step for step in steps if not step["optional"]]
    done = sum(step["done"] for step in needed)
    return {
        "steps": steps,
        "done": done,
        "total": len(needed),
        "percent": round(done / len(needed) * 100),
        "complete": done == len(needed),
        "dismissed": profile["onboarding_dismissed"],
    }


def _recent_decks(session, user_id: int) -> list:
    """Le dernier deck utilisé, puis les plus récemment créés ou modifiés.

    Aucune date ne dit quand un deck a changé : ceux d'un même import portent
    toutes la même. L'identifiant de ses cartes, lui, croît avec le temps, et le
    plus grand est celui de la dernière ajoutée. Un deck sans carte vient d'être
    créé : il passe devant.

    Un deck est prêt à s'analyser (`ready`) quand il a un commandant et d'autres
    cartes que lui. `ready_decks` les compte tous, récents ou non.
    """
    return session.execute(text(f"""
        WITH recents AS (
            SELECT d.deck_id, d.user_id, d.name, d.commander,
                   COALESCE(d.fetched_at, d.created_at) AS updated_at,
                   COALESCE(c.cards, 0) AS card_count,
                   LOWER(TRIM(COALESCE(d.commander, ''))) NOT IN ('', 'unknown')
                       AND COALESCE(c.cards, 0) > CARDINALITY(STRING_TO_ARRAY(d.commander, ' & '))
                       AS ready,
                   COALESCE(d.deck_id = p.last_deck_id, FALSE) AS last_used,
                   ROW_NUMBER() OVER (
                       ORDER BY COALESCE(d.deck_id = p.last_deck_id, FALSE) DESC,
                                c.last_added DESC NULLS FIRST, d.created_at DESC, d.name
                   ) AS position
            FROM user_moxfield_decks d
            LEFT JOIN user_profiles p ON p.user_id = d.user_id
            LEFT JOIN (
                SELECT deck_id, SUM(quantity) AS cards, MAX(id) AS last_added
                FROM user_deck_cards WHERE user_id = :uid GROUP BY 1
            ) c ON c.deck_id = d.deck_id
            WHERE d.user_id = :uid
        )
        SELECT d.deck_id, d.name, d.commander, d.updated_at, d.card_count, d.last_used,
               d.ready, (SELECT count(*) FROM recents WHERE ready) AS ready_decks,
               lead.name AS lead_commander, art.scryfall_id
        FROM recents d
        {_LEAD_SQL}
        -- Le nom entier, verso compris : c'est ainsi que le catalogue range les
        -- commandants à deux faces.
        {_ART_SQL.format(name_expr="COALESCE(lead.name, d.commander)")}
        WHERE d.position <= :limit
        ORDER BY d.position
    """), {"uid": user_id, "limit": RECENT_DECKS}).fetchall()


def _opened_sets(session, user_id: int) -> int:
    """Les extensions que l'utilisateur a ouvertes, telles que leur page les compte.

    D'anciennes saisies ont laissé des codes sans extension (KMH, DKT…), que
    cette page ne peut ni montrer ni décocher.
    """
    return session.scalar(text(f"""
        SELECT count(*) FROM user_opened_sets o
        WHERE o.user_id = :uid AND EXISTS (
            SELECT 1 FROM scryfall_mtg_sets s
            WHERE LOWER(s.code) = LOWER(o.set_code) AND {OUVRABLE_SQL})
    """), {"uid": user_id}) or 0


@router.get("/api/dashboard")
def api_dashboard(request: Request) -> Response:
    """Decks récents, chiffres de la collection et étapes de l'installation."""
    user = _user(request)
    stats = store.stats(user["id"])
    profile = _load_profile(user["id"])

    with SessionLocal() as session:
        decks = _recent_decks(session, user["id"])
        deck_ids = session.scalars(text(
            "SELECT deck_id FROM user_moxfield_decks WHERE user_id = :uid"
        ), {"uid": user["id"]}).all()
        brackets = deck_brackets(session, user["id"], deck_ids)

        opened_sets = _opened_sets(session, user["id"])

    # Les chiffres sont gardés une minute, et l'import d'un deck ne les périme
    # pas : on revenait à l'accueil pour y lire qu'il restait à en importer un.
    if stats["decks"] != len(deck_ids):
        stats = store.stats(user["id"], use_cache=False)

    days = _days_since(stats["last_update"])
    checked_days = _days_since(profile["collection_checked_at"])
    freshness_days = min(d for d in (days, checked_days) if d is not None) \
        if (days is not None or checked_days is not None) else None

    levels = [bracket["value"] for bracket in brackets.values()]
    return _json_response({
        "user": {
            "id": user["id"],
            "email": user.get("email"),
            "display_name": user.get("display_name"),
            "role": user.get("role"),
        },
        "profile": profile,
        "stats": stats,
        # Une collection vide ne dit pas que l'on n'a rien : on n'en sait rien.
        "collection_known": stats["copies"] > 0,
        "brackets": [{"value": value, "name": name, "decks": levels.count(value)}
                     for value, name in BRACKET_NAMES.items()],
        "progress": _progress(user, profile, copies=stats["copies"], decks=len(deck_ids),
                              opened_sets=opened_sets),
        "freshness": {
            "days": freshness_days,
            "stale": freshness_days is not None and freshness_days >= STALE_AFTER_DAYS,
            "threshold": STALE_AFTER_DAYS,
        },
        "ready_decks": decks[0].ready_decks if decks else 0,
        "decks": [
            {
                "deck_id": d.deck_id,
                "name": d.name or d.commander or "Deck sans nom",
                "commander": d.commander,
                "lead_commander": d.lead_commander,
                "scryfall_id": d.scryfall_id,
                "card_count": int(d.card_count),
                "bracket": brackets[d.deck_id],
                "updated_at": d.updated_at.isoformat() if d.updated_at else None,
                "last": d.last_used,
                "ready": d.ready,
            }
            for d in decks
        ],
    })


@router.get("/api/dashboard/actions")
def api_actions(request: Request) -> Response:
    """Ce qu'il y a à faire : améliorations, nouveautés, cartes inutilisées."""
    user = _user(request)
    with SessionLocal() as session:
        return _json_response(accueil.actions(session, user["id"]))


@router.get("/api/dashboard/shopping")
def api_shopping(request: Request) -> Response:
    """Combien de cartes compte la Buylist, et l'illustration de la première."""
    user = _user(request)
    resume = accueil.achats(user["id"])
    premiere = resume.pop("first")
    carte = _resoudre(user["id"], [premiere], None)[premiere] if premiere else {}
    return _json_response({**resume, "scryfall_id": carte.get("scryfall_id")})


# ── Profil ────────────────────────────────────────────────────────────────────

@router.get("/api/profile")
def api_get_profile(request: Request) -> Response:
    """L'identité et les préférences du compte.

    Chaque page l'appelle pour l'avatar du menu : les chiffres de la
    collection, que /api/dashboard donne déjà, y coûtaient cent millisecondes à
    toutes.
    """
    user = _user(request)
    return _json_response({
        "user": {
            "id": user["id"],
            "email": user.get("email"),
            "display_name": user.get("display_name"),
            "role": user.get("role"),
        },
        "profile": _load_profile(user["id"]),
    })


@router.put("/api/profile")
async def api_update_profile(request: Request) -> Response:
    """Enregistre les seuls champs présents dans la demande."""
    user = _user(request)
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return _json_response({"error": "Corps de requête illisible."}, status_code=400)

    display_name = body.get("display_name")
    fields = {
        key: body.get(key)
        for key in (
            "avatar_scryfall_id", "avatar_card_name",
            "banner_scryfall_id", "banner_card_name",
            "favorite_commander",
        )
        if key in body
    }
    if "onboarding_dismissed" in body:
        # La colonne n'admet pas NULL : une valeur absente vaut « non ».
        fields["onboarding_dismissed"] = bool(body["onboarding_dismissed"])

    with SessionLocal() as session:
        if isinstance(display_name, str) and display_name.strip():
            session.execute(
                text("UPDATE users SET display_name = :name WHERE id = :uid"),
                {"name": display_name.strip()[:40], "uid": user["id"]},
            )

        session.execute(text("""
            INSERT INTO user_profiles (user_id) VALUES (:uid)
            ON CONFLICT (user_id) DO NOTHING
        """), {"uid": user["id"]})

        if fields:
            assignments = ", ".join(f"{k} = :{k}" for k in fields)
            session.execute(
                text(f"UPDATE user_profiles SET {assignments}, updated_at = NOW() "
                     "WHERE user_id = :uid"),
                {**fields, "uid": user["id"]},
            )
        session.commit()

    return _json_response({"ok": True, "profile": _load_profile(user["id"])})


@router.delete("/api/profile")
async def api_delete_account(request: Request) -> Response:
    """Supprime le compte de l'utilisateur connecté, et tout ce qui lui appartient.

    C'est le droit à l'effacement que promet la politique de confidentialité :
    il s'exerce depuis le profil, sans passer par l'administrateur. Les tables
    user_* sont en ON DELETE CASCADE, la collection et les decks partent avec
    le compte. L'adresse e-mail est redemandée, comme dans l'administration,
    pour qu'un clic égaré ne suffise pas.
    """
    user = _user(request)
    body = await request.json()
    confirm = (body.get("confirm_email") or "").strip().lower()
    if confirm != (user.get("email") or "").lower():
        return _json_response(
            {"error": "L’adresse saisie ne correspond pas à votre compte."}, status_code=400)

    with SessionLocal() as session:
        # Le dernier administrateur ne peut pas partir seul : le site resterait
        # sans personne pour le gérer.
        if user.get("role") == "admin":
            others = session.execute(text("""
                SELECT count(*) FROM users
                WHERE role = 'admin' AND is_active AND id <> :uid
            """), {"uid": user["id"]}).scalar_one()
            if others == 0:
                return _json_response(
                    {"error": "Vous êtes le dernier administrateur : nommez-en un autre "
                              "avant de supprimer votre compte."},
                    status_code=400)
        session.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": user["id"]})
        session.commit()

    resp = _json_response({"ok": True})
    resp.delete_cookie(key=COOKIE_NAME, path="/")
    return resp


# Zoom des cartes, en pourcentage : bornes et pas du réglage de l'interface.
CARD_ZOOM_MIN, CARD_ZOOM_MAX, CARD_ZOOM_STEP = 50, 200, 10


@router.get("/api/profile/card-zoom")
def api_get_card_zoom(request: Request) -> Response:
    """Zoom des vignettes de cartes de l'utilisateur, 100 par défaut."""
    user = _user(request)
    with SessionLocal() as session:
        zoom = session.execute(text(
            "SELECT card_zoom FROM user_profiles WHERE user_id = :uid"
        ), {"uid": user["id"]}).scalar()
    return _json_response({"zoom": int(zoom or 100)})


@router.put("/api/profile/card-zoom")
async def api_set_card_zoom(request: Request) -> Response:
    """Enregistre le zoom des vignettes, entre 50 et 200 %, par pas de 10."""
    user = _user(request)
    try:
        zoom = int((await request.json()).get("zoom"))
    except (TypeError, ValueError):
        return _json_response({"error": "Zoom invalide"}, status_code=400)
    if (not CARD_ZOOM_MIN <= zoom <= CARD_ZOOM_MAX) or zoom % CARD_ZOOM_STEP:
        return _json_response(
            {"error": f"Le zoom va de {CARD_ZOOM_MIN} à {CARD_ZOOM_MAX} %, "
                      f"par pas de {CARD_ZOOM_STEP}."}, status_code=400)
    with SessionLocal() as session:
        session.execute(text("""
            INSERT INTO user_profiles (user_id, card_zoom) VALUES (:uid, :zoom)
            ON CONFLICT (user_id) DO UPDATE SET card_zoom = EXCLUDED.card_zoom
        """), {"uid": user["id"], "zoom": zoom})
        session.commit()
    return _json_response({"zoom": zoom})


RECENT_SEARCHES_MAX = 5
RECENT_SEARCH_LEN = 120


def _recent_searches(session, user_id: int) -> list[str]:
    value = session.execute(text(
        "SELECT recent_searches FROM user_profiles WHERE user_id = :uid"
    ), {"uid": user_id}).scalar()
    return [str(term) for term in (value or []) if isinstance(term, str)]


@router.get("/api/profile/recent-searches")
def api_get_recent_searches(request: Request) -> Response:
    """Les dernières recherches de l'utilisateur, la plus récente en tête."""
    user = _user(request)
    with SessionLocal() as session:
        return _json_response({"searches": _recent_searches(session, user["id"])})


@router.post("/api/profile/recent-searches")
async def api_add_recent_search(request: Request) -> Response:
    """Place une recherche en tête de liste.

    Une recherche déjà connue remonte au lieu de se répéter, sans tenir compte
    de la casse : « sol ring » et « Sol Ring » sont la même. La liste garde les
    cinq plus récentes.
    """
    user = _user(request)
    try:
        term = str((await request.json()).get("term") or "").strip()
    except Exception:
        return _json_response({"error": "Corps de requête illisible."}, status_code=400)
    term = " ".join(term.split())[:RECENT_SEARCH_LEN]
    if len(term) < 2:
        return _json_response({"error": "Recherche trop courte"}, status_code=400)
    with SessionLocal() as session:
        current = _recent_searches(session, user["id"])
        searches = [term] + [t for t in current if t.lower() != term.lower()]
        searches = searches[:RECENT_SEARCHES_MAX]
        session.execute(text("""
            INSERT INTO user_profiles (user_id, recent_searches)
            VALUES (:uid, CAST(:searches AS jsonb))
            ON CONFLICT (user_id) DO UPDATE SET recent_searches = EXCLUDED.recent_searches
        """), {"uid": user["id"], "searches": json.dumps(searches, ensure_ascii=False)})
        session.commit()
    return _json_response({"searches": searches})


@router.post("/api/profile/collection-checked")
def api_mark_checked(request: Request) -> Response:
    """L'utilisateur déclare sa collection à jour : remet le compteur à zéro."""
    user = _user(request)
    with SessionLocal() as session:
        session.execute(text("""
            INSERT INTO user_profiles (user_id, collection_checked_at)
            VALUES (:uid, NOW())
            ON CONFLICT (user_id) DO UPDATE SET collection_checked_at = NOW(),
                                                updated_at = NOW()
        """), {"uid": user["id"]})
        session.commit()
    return _json_response({"ok": True, "checked_at": datetime.now(timezone.utc).isoformat()})
