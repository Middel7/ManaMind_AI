"""Route : ce qu'un deck pourrait jouer, ce qu'il pourrait retirer, ce qui le distingue."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from manamind.auth import get_current_user
from manamind.db.engine import SessionLocal
from manamind.recommandations import recommander
from manamind.routers._shared import _json_response

router = APIRouter()


@router.get("/api/v2/decks/{deck_id}/recommendations")
def api_deck_recommendations(deck_id: str, user: dict = Depends(get_current_user)) -> Response:
    """L'analyse d'un deck du compte : un seul appel sert toutes les vues de la page."""
    with SessionLocal() as session:
        analyse = recommander(session, user["id"], deck_id)
    if analyse is None:
        raise HTTPException(status_code=404, detail="Deck introuvable")
    return _json_response(analyse)
