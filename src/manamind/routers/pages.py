"""Router pour les pages HTML et routes admin.

L'arborescence est organisee autour des deux objets que manipule l'utilisateur
— sa collection et ses decks — plutot que par outil. Les anciennes URL, nommees
d'apres les outils, redirigent en permanent vers les nouvelles.
"""
from __future__ import annotations

from urllib.parse import quote, urlencode

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, RedirectResponse

from manamind.routers._shared import ROOT

router = APIRouter()

_NO_CACHE = {"Cache-Control": "no-cache, no-store, must-revalidate"}


def _page(filename: str) -> FileResponse:
    return FileResponse(ROOT / filename, media_type="text/html", headers=_NO_CACHE)


def _improve(request: Request, view: str, **filters: str) -> RedirectResponse:
    """Renvoie vers une vue de « Améliorer un deck », deck désigné compris.

    Analyser, alléger, creuser l'analyse : trois écrans posaient la même question
    au même deck. Ils sont devenus les vues d'un seul ; leurs liens mènent à la
    bonne. Sans mise en cache : l'adresse d'arrivée pourra encore évoluer.
    """
    deck = request.query_params.get("deck")
    query = urlencode({**({"deck": deck} if deck else {}), **filters})
    return RedirectResponse(f"/analyse{'?' + query if query else ''}#{view}",
                            status_code=301, headers=_NO_CACHE)


# ── Collection ────────────────────────────────────────────────────────────────

@router.get("/collection")
def page_collection() -> FileResponse:
    return _page("collection.html")


@router.get("/collection/inutilisees")
def page_collection_unused() -> FileResponse:
    return _page("collection_unused.html")


@router.get("/collection/import")
def page_collection_import() -> FileResponse:
    return _page("collection_import.html")


@router.get("/collection/ajout")
def page_collection_add() -> FileResponse:
    return _page("collection_add.html")


@router.get("/collection/boosters")
def page_collection_boosters() -> FileResponse:
    return _page("collection_boosters.html")


@router.get("/collection/buylist")
def page_collection_buylist() -> FileResponse:
    return _page("collection_buylist.html")


# Les pages se servent a tous ; leurs donnees ne repondent qu'a l'administrateur.
@router.get("/collection/themes")
def page_collection_themes() -> FileResponse:
    return _page("collection_themes.html")


@router.get("/collection/themes/{collection_id}")
def page_collection_theme(collection_id: int) -> FileResponse:
    return _page("collection_theme.html")


@router.get("/collection/commandants")
def page_collection_commanders() -> FileResponse:
    return _page("collection_commanders.html")


@router.get("/collection/commandants/{commander:path}")
def page_collection_commander_build(commander: str) -> FileResponse:
    return _page("collection_commander_build.html")


# ── Decks ─────────────────────────────────────────────────────────────────────
# Les routes litterales sont declarees avant /decks/{deck_id}, sinon elles
# seraient capturees comme des identifiants.

@router.get("/decks")
def page_decks() -> FileResponse:
    return _page("decks.html")


@router.get("/decks/nouveau")
def page_deck_new() -> FileResponse:
    return _page("deck_new.html")


@router.get("/decks/ameliorer", include_in_schema=False)
def redirect_deck_improve(request: Request) -> RedirectResponse:
    """« Améliorer avec ma collection » n'est plus une page à part.

    C'était l'analyse restreinte aux cartes possédées : elle devient le filtre
    « Mes cartes » des cartes à ajouter.
    """
    deck = request.query_params.get("deck")
    if deck:
        return RedirectResponse(
            f"/decks/analyse?deck={quote(deck, safe='')}&run=popular&collection=1",
            status_code=301)
    return RedirectResponse("/decks/analyse?collection=1", status_code=301)


@router.get("/decks/alleger", include_in_schema=False)
def redirect_deck_trim(request: Request) -> RedirectResponse:
    return _improve(request, "retirer")


@router.get("/decks/commandant")
def page_deck_swap() -> FileResponse:
    return _page("deck_swap.html")


@router.get("/decks/commandant/detail")
def page_deck_swap_detail() -> FileResponse:
    return _page("deck_swap_detail.html")


@router.get("/decks/deplacements")
def page_deck_moves() -> FileResponse:
    return _page("deck_moves.html")


@router.get("/decks/analyse", include_in_schema=False)
def redirect_deck_analyze(request: Request) -> RedirectResponse:
    if request.query_params.get("collection") == "1":
        return _improve(request, "ajouter", own="mine")
    return _improve(request, "analyse")


@router.get("/decks/precons")
def page_deck_precons() -> FileResponse:
    return _page("deck_precons.html")


@router.get("/decks/{deck_id}")
def page_deck_detail(deck_id: str) -> FileResponse:
    return _page("deck_detail.html")


# ── Cartes, analyse, profil ───────────────────────────────────────────────────

@router.get("/cartes/commandant")
def page_card_commander() -> FileResponse:
    return _page("card_commander.html")


@router.get("/analyse")
def page_improve() -> FileResponse:
    return _page("improve.html")


@router.get("/analyse/poussee", include_in_schema=False)
def redirect_analysis_deep(request: Request) -> RedirectResponse:
    return _improve(request, "analyse")


@router.get("/profil")
def page_profile() -> FileResponse:
    return _page("profile.html")


@router.get("/admin")
def admin_page() -> FileResponse:
    return _page("admin.html")


# ── Installation sur l'écran d'accueil ────────────────────────────────────────
# Les deux fichiers vivent dans `static/` avec le reste du front, mais se
# servent depuis la racine : un service worker ne contrôle que les URL situées
# sous la sienne, et `/static/js/sw.js` ne verrait jamais passer une navigation
# vers `/decks`. Le manifeste les rejoint par symétrie, avec son type MIME
# propre — `mimetypes` ne connaît pas `.webmanifest` sur toutes les machines.

@router.get("/manifest.webmanifest", include_in_schema=False)
def web_manifest() -> FileResponse:
    return FileResponse(
        ROOT / "static" / "manifest.webmanifest",
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/sw.js", include_in_schema=False)
def service_worker() -> FileResponse:
    return FileResponse(
        ROOT / "static" / "js" / "sw.js",
        media_type="text/javascript",
        headers={
            "Cache-Control": "no-cache",
            # Redondant tant que le fichier est servi depuis la racine, mais
            # c'est ce qui autorisera un jour un autre chemin sans casse.
            "Service-Worker-Allowed": "/",
        },
    )


# ── Redirections depuis l'ancienne arborescence ───────────────────────────────

_LEGACY_REDIRECTS = {
    "/results": "/analyse",
    "/collection-manage": "/collection",
    "/collection-commanders": "/collection/commandants",
    "/deck-config": "/collection/import",
    "/deck-edit": "/decks",
    "/deck-build": "/decks/ameliorer",
    "/deck-trim": "/decks/alleger",
    "/deck-moves": "/decks/deplacements",
    "/deck-select": "/decks/analyse",
    "/commander-suggest": "/cartes/commandant",
    "/commander-swap": "/decks/commandant",
}


def _make_redirect(target: str):
    def _redirect(request: Request) -> RedirectResponse:
        query = request.url.query
        return RedirectResponse(f"{target}?{query}" if query else target, status_code=301)
    return _redirect


for _old, _new in _LEGACY_REDIRECTS.items():
    router.add_api_route(_old, _make_redirect(_new), methods=["GET"], include_in_schema=False)


@router.get("/deck-edit/{deck_id}", include_in_schema=False)
def redirect_deck_edit_detail(deck_id: str) -> RedirectResponse:
    return RedirectResponse(f"/decks/{deck_id}", status_code=301)
