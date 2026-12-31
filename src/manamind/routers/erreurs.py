"""Réponses d'erreur de l'application : en français, au même format partout.

Sans elles, FastAPI, Starlette et slowapi répondent en anglais, et une adresse
inconnue affiche un JSON brut à la place d'une page.
"""
from __future__ import annotations

import json
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, Response
from slowapi.errors import RateLimitExceeded
from starlette.exceptions import HTTPException

_MESSAGES = {
    401: "Votre session a expiré : reconnectez-vous.",
    403: "Vous n’avez pas accès à cette page.",
    404: "Introuvable.",
    405: "Action non prise en charge : rechargez la page.",
    413: "Contenu trop volumineux.",
}
_PANNE = "Une erreur est survenue. Réessayez dans un instant."
# Une adresse d'API ou un fichier attendent une réponse de machine, pas une page.
_HORS_PAGES = ("/api/", "/auth/", "/admin/", "/static/", "/uploads/", "/outputs/", "/data/")


def _reponse(message: str, status_code: int, headers: dict | None = None) -> Response:
    return Response(
        json.dumps({"error": message}, ensure_ascii=False),
        status_code=status_code, headers=headers,
        media_type="application/json; charset=utf-8")


def _veut_une_page(request: Request) -> bool:
    return (request.method in ("GET", "HEAD")
            and "text/html" in request.headers.get("accept", "")
            and not request.url.path.startswith(_HORS_PAGES))


def installer(app: FastAPI, page_introuvable) -> None:
    """Branche les gestionnaires. `page_introuvable` : chemin du HTML de la 404."""

    @app.exception_handler(HTTPException)
    async def _http(request: Request, exc: HTTPException) -> Response:
        if exc.status_code in (204, 304):
            return Response(status_code=exc.status_code, headers=exc.headers)
        if exc.status_code == 404 and _veut_une_page(request):
            return FileResponse(page_introuvable, status_code=404, media_type="text/html",
                                headers={"Cache-Control": "no-store"})
        message = exc.detail
        # Sans `detail`, Starlette met le libellé anglais du code HTTP.
        if not isinstance(message, str) or message == HTTPStatus(exc.status_code).phrase:
            message = _MESSAGES.get(exc.status_code, _PANNE)
        return _reponse(message, exc.status_code, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> Response:
        # Une adresse de page mal formée (« /collection/themes/abc ») est une page perdue.
        if _veut_une_page(request):
            return FileResponse(page_introuvable, status_code=404, media_type="text/html",
                                headers={"Cache-Control": "no-store"})
        champs = dict.fromkeys(str(e["loc"][-1]) for e in exc.errors() if e.get("loc"))
        return _reponse(f"Demande refusée, valeur à revoir : {', '.join(champs)}."
                        if champs else "Demande refusée.", 422)

    @app.exception_handler(RateLimitExceeded)
    async def _debit(request: Request, exc: RateLimitExceeded) -> Response:
        attente = exc.limit.limit.get_expiry()
        duree = ("une minute" if attente <= 60 else "une heure" if attente <= 3600 else "demain")
        fin = "Réessayez demain." if duree == "demain" else f"Patientez {duree} avant de réessayer."
        return _reponse(f"Trop de tentatives. {fin}", 429, {"Retry-After": str(attente)})

    @app.exception_handler(Exception)
    async def _panne(request: Request, exc: Exception) -> Response:
        # Starlette relève l'exception après cette réponse : elle reste journalisée.
        return _reponse(_PANNE, 500)
