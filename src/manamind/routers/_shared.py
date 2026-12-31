"""Variables et utilitaires partagés entre tous les routers."""
from __future__ import annotations
import json as _json
import os as _os
from pathlib import Path
from fastapi.responses import Response
from slowapi import Limiter
from slowapi.util import get_remote_address

# ROOT pointe vers la racine du projet (4 niveaux au-dessus de _shared.py)
# src/manamind/routers/_shared.py → root
ROOT = Path(__file__).resolve().parents[3]
UPLOADS_DIR = ROOT / "uploads"
OUTPUTS_DIR = ROOT / "outputs"

_DEBUG = _os.environ.get("DEBUG", "").lower() in ("1", "true")
_SECURE_COOKIE = _os.environ.get("HTTPS_ENABLED", "").lower() in ("1", "true", "yes")

# Instance unique du rate-limiter — importée dans server.py pour éviter les doublons
limiter = Limiter(key_func=get_remote_address)


def _json_response(data: dict, status_code: int = 200) -> Response:
    """JSONResponse avec support UTF-8 complet (pas d'échappement ASCII)."""
    return Response(
        # Un titre coupé au milieu d'un emoji ne s'écrit pas en UTF-8.
        content=_json.dumps(data, ensure_ascii=False).encode("utf-8", "replace"),
        status_code=status_code,
        media_type="application/json; charset=utf-8",
    )


def preferred_printing_first(printing_alias: str, card_key_expr: str) -> str:
    """Fragment ORDER BY qui place l'edition retenue par l'utilisateur en tete.

    Une carte a plusieurs impressions, et chaque ecran en choisissait une par
    heuristique — la plus recente, hors Secret Lair, Marvel Universe et
    promotions. Quand
    l'utilisateur en a designe une, c'est elle qu'il veut voir, partout : ce
    fragment se glisse au debut du ORDER BY qui departageait les impressions,
    et le reste ne sert plus que de defaut.

    La requete hote doit lier :uid. `card_key_expr` donne le nom normalise de
    la carte, replie sur sa face avant — de preference une colonne deja
    calculee (c.normalized_name) plutot qu'un appel a mm_normalize_name, qui
    ferait de la jointure une boucle imbriquee.
    """
    return f"""(
        {printing_alias}.scryfall_id = (
            SELECT pref.scryfall_id
            FROM user_preferred_printings pref
            WHERE pref.user_id = :uid
              AND pref.card_key = {card_key_expr}
        )
    ) DESC NULLS LAST"""
