"""Router commander-swap — route /api/commander-swap.

Propose des commandants alternatifs pour une decklist existante, classés selon
la valeur en euros des cartes qu'ils conserveraient.
"""
from __future__ import annotations

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response

from manamind.auth import COOKIE_NAME, get_current_user
from manamind.commander_swap import (
    DEFAULT_MIN_INCLUSION, DEFAULT_STAPLE_THRESHOLD, MISSING_MIN_INCLUSION, suggest_swaps,
)
from manamind.routers._shared import _json_response, limiter
from manamind.user_decks import resolve_deck

router = APIRouter()


@router.get("/api/commander-swap")
@limiter.limit("60/minute")
def api_commander_swap(
    request: Request,
    commander: str = Query(default="", description="Commandant actuel, sans l'identifiant du deck"),
    deck: str = Query(default="", description="Deck visé, quand l'écran le connaît"),
    candidate: str = Query(default="", description="Détail de ce seul commandant"),
    top: int = Query(default=10, ge=1, le=25),
    sort: str = Query(default="value", pattern="^(value|affinity)$"),
    max_colors: int = Query(default=5, ge=1, le=5),
    min_decks: int = Query(default=0, ge=0, le=10000),
    staple_threshold: float = Query(default=DEFAULT_STAPLE_THRESHOLD, ge=0.0, le=100.0),
    min_inclusion: float = Query(default=DEFAULT_MIN_INCLUSION, ge=DEFAULT_MIN_INCLUSION, le=100.0),
    missing_min_inclusion: float = Query(default=MISSING_MIN_INCLUSION, ge=DEFAULT_MIN_INCLUSION,
                                         le=100.0),
) -> Response:
    """
    Classe les commandants qui tireraient le meilleur parti des cartes de ce deck.

    - sort="value"    : valeur EUR conservée (brut) ;
    - sort="affinity" : valeur EUR pondérée par le taux d'inclusion réel ;
    - max_colors      : limite le nombre de couleurs de l'identité proposée ;
    - min_decks       : écarte les commandants connus par moins de decks ;
    - staple_threshold: au-delà de ce % de présence tous decks confondus, une
                        carte est neutre et sort du score ;
    - min_inclusion   : en deçà de ce % de présence dans les decks du candidat,
                        la carte ne compte pas comme conservée ;
    - missing_min_inclusion : au-delà de ce % de présence, une carte absente du
                        deck fait partie de ce qu'il faudrait y ajouter ;
    - candidate       : un seul commandant, avec le détail de ses cartes.

    `deck` vise un deck précis : deux decks peuvent porter le même commandant,
    et les chercher par nom mélangeait leurs cartes. Son commandant se lit alors
    dans le deck, et peut manquer : c'est justement ce que l'on cherche.
    """
    user = get_current_user(mm_token=request.cookies.get(COOKIE_NAME))
    if not deck.strip() and not commander.strip():
        return _json_response({"error": "Choisissez d’abord un deck."}, status_code=400)
    vise = resolve_deck(user["id"], deck.strip() or None, commander.strip())
    if vise is None:
        return _json_response({"error": "Ce deck est introuvable. Il a peut-être été supprimé."},
                              status_code=404)

    deck_id, actuel = vise
    resultat = suggest_swaps(
        user_id=user["id"], commander=actuel, top=top, staple_threshold=staple_threshold,
        sort=sort, max_colors=max_colors, min_inclusion=min_inclusion,
        missing_min_inclusion=missing_min_inclusion, deck_id=deck_id, min_decks=min_decks,
        candidate=candidate.strip() or None)
    if candidate.strip() and not resultat["candidates"]:
        return _json_response({"error": f"Aucune statistique pour « {candidate.strip()} »."},
                              status_code=404)
    return _json_response(resultat)
