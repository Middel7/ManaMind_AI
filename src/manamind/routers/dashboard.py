"""Tableau de bord et profil utilisateur.

Le dashboard est la page d'accueil : il montre l'etat de la collection, ce qui
manque pour en tirer parti, et relance sur la mise a jour quand elle date.
"""

from __future__ import annotations

import json

from datetime import datetime, timezone

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response
from sqlalchemy import text

from manamind import collection_store as store
from manamind.auth import COOKIE_NAME, get_current_user
from manamind.db.engine import SessionLocal
from manamind.deck_bracket import (
    BRACKET_NAMES, bracket_summary, deck_flags, manual_brackets,
)

from ._shared import _json_response

router = APIRouter()

# Au-dela, on invite explicitement a verifier la collection.
STALE_AFTER_DAYS = 30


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


def _progress(user: dict, profile: dict, stats: dict, sets_ouverts: int = 0) -> dict:
    """Quatre jalons, dans l'ordre ou l'on s'installe.

    Le profil ouvre la marche : c'est le geste le plus court, et il nomme la
    personne avant que l'outil ne lui parle de ses cartes. Viennent ensuite la
    collection, puis un premier deck — l'analyse croise les deux. Les extensions
    ouvertes ferment le parcours : elles n'ont de sens qu'une fois la collection
    la, puisqu'elles la completent des communes et peu communes que l'on possede
    sans les avoir saisies.
    """
    has_identity = bool(
        (user.get("display_name") or "").strip() and profile.get("avatar_scryfall_id")
    )
    steps = [
        {
            "key": "identity",
            "label": "Compléter mon profil",
            "detail": "Un pseudo et une carte fétiche, pour que l'espace soit le vôtre.",
            "done": has_identity,
            "value": user.get("display_name") if has_identity else None,
            "href": "/profil",
            "cta": "Compléter",
        },
        {
            "key": "collection",
            "label": "Importer ma collection",
            "detail": "Débloque toutes les analyses croisant vos cartes et vos decks.",
            "done": stats["copies"] > 0,
            "value": f"{stats['copies']} exemplaires" if stats["copies"] else None,
            "href": "/collection/import",
            "cta": "Importer",
        },
        {
            "key": "deck",
            "label": "Ajouter un premier deck",
            "detail": "Permet de savoir quelles cartes vous dorment entre les mains.",
            "done": stats["decks"] > 0,
            "value": f"{stats['decks']} decks" if stats["decks"] else None,
            "href": "/decks",
            "cta": "Ajouter un deck",
        },
        {
            "key": "sets",
            "label": "Sélectionner les extensions que j'ai ouvertes",
            "detail": "Celles dont vous possédez les communes et peu communes, "
                      "sans avoir à les saisir une par une.",
            "done": sets_ouverts > 0,
            "value": f"{sets_ouverts} extensions" if sets_ouverts else None,
            "href": "/collection/boosters",
            "cta": "Sélectionner",
        },
    ]
    done = sum(1 for step in steps if step["done"])
    return {
        "steps": steps,
        "done": done,
        "total": len(steps),
        "percent": round(done / len(steps) * 100),
        "complete": done == len(steps),
    }


@router.get("/api/dashboard")
def api_dashboard(request: Request) -> Response:
    user = _user(request)
    stats = store.stats(user["id"])
    profile = _load_profile(user["id"])

    with SessionLocal() as session:
        decks = session.execute(text("""
            SELECT d.deck_id, d.name, d.commander,
                   COALESCE(d.fetched_at, d.created_at) AS updated_at,
                   COALESCE(cards.n, 0) AS card_count
            FROM user_moxfield_decks d
            LEFT JOIN LATERAL (
                SELECT SUM(dc.quantity) AS n
                FROM user_deck_cards dc
                WHERE dc.user_id = d.user_id
                  AND mm_normalize_name(dc.commander) = mm_normalize_name(d.commander)
            ) cards ON TRUE
            WHERE d.user_id = :uid
            ORDER BY COALESCE(d.fetched_at, d.created_at) DESC NULLS LAST
            LIMIT 6
        """), {"uid": user["id"]}).fetchall()

        # Lu ici plutot que dans store.stats : ce compte ne sert qu'au parcours
        # d'installation, et la table tient dans un index.
        # Decks par bracket, au meme sens que la page des decks : le choix du
        # joueur prime, sinon le calcul d'apres les cartes.
        deck_ids = session.scalars(text(
            "SELECT deck_id FROM user_moxfield_decks WHERE user_id = :uid"
        ), {"uid": user["id"]}).all()
        flags = deck_flags(session, user["id"])
        manual = manual_brackets(session, user["id"])
        brackets = {str(value): 0 for value in BRACKET_NAMES}
        for deck_id in deck_ids:
            value = bracket_summary(flags.get(deck_id), manual.get(deck_id))["value"]
            brackets[str(value)] += 1

        sets_ouverts = session.scalar(text(
            "SELECT count(*) FROM user_opened_sets WHERE user_id = :uid"
        ), {"uid": user["id"]}) or 0

    days = _days_since(stats["last_update"])
    checked_days = _days_since(profile["collection_checked_at"])
    freshness_days = min(d for d in (days, checked_days) if d is not None) \
        if (days is not None or checked_days is not None) else None

    return _json_response({
        "user": {
            "id": user["id"],
            "email": user.get("email"),
            "display_name": user.get("display_name"),
            "role": user.get("role"),
        },
        "profile": profile,
        "stats": stats,
        "brackets": [
            {"value": int(value), "name": BRACKET_NAMES[int(value)], "decks": count}
            for value, count in brackets.items()
        ],
        "progress": _progress(user, profile, stats, sets_ouverts),
        "freshness": {
            "days": freshness_days,
            "stale": freshness_days is not None and freshness_days >= STALE_AFTER_DAYS,
            "threshold": STALE_AFTER_DAYS,
        },
        "decks": [
            {
                "deck_id": d.deck_id,
                "name": d.name or d.commander,
                "commander": d.commander,
                "card_count": int(d.card_count or 0),
                "updated_at": d.updated_at.isoformat() if d.updated_at else None,
            }
            for d in decks
        ],
    })


@router.get("/api/dashboard/highlights")
def api_highlights(request: Request, limit: int = Query(8, ge=1, le=30)) -> Response:
    """Cartes à mettre en avant : les rares et mythiques qui dorment."""
    user = _user(request)
    return _json_response({
        "dormant": store.dormant_items(user["id"], limit),
    })


# ── Profil ────────────────────────────────────────────────────────────────────

@router.get("/api/profile")
def api_get_profile(request: Request) -> Response:
    user = _user(request)
    return _json_response({
        "user": {
            "id": user["id"],
            "email": user.get("email"),
            "display_name": user.get("display_name"),
            "role": user.get("role"),
        },
        "profile": _load_profile(user["id"]),
        "stats": store.stats(user["id"]),
    })


@router.put("/api/profile")
async def api_update_profile(request: Request) -> Response:
    user = _user(request)
    body = await request.json()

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
            {"error": "L'adresse saisie ne correspond pas à votre compte."}, status_code=400)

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
        return _json_response({"error": "Corps JSON invalide"}, status_code=400)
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
    """L'utilisateur declare sa collection a jour : remet le compteur a zero."""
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
