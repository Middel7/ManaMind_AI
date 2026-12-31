"""
Parseur JSON — accepte tableau ou objet avec propriétés cards/entries/deck/mainboard.
Validation de structure stricte pour éviter l'injection via JSON malformé.
"""

from __future__ import annotations

import json
import re
from typing import Any

from ..models import (
    CanonicalDeckImport,
    CanonicalEntry,
    ImportSource,
    Zone,
)
from .base import BaseParser, DeckBuilder, clean_condition, clean_language, clean_line
from .csv_parser import parse_finish, parse_quantity

_MAX_JSON_BYTES = 1 * 1024 * 1024  # 1 Mo

# Propriétés de liste reconnues dans un objet JSON
_LIST_PROPS = ["cards", "entries", "deck", "mainboard", "main", "sideboard", "maybeboard"]
# Celles qui désignent chacune une zone : {"mainboard": [...], "sideboard": [...]}
_ZONE_PROPS = ["commander", "mainboard", "main", "sideboard", "side", "maybeboard", "companion"]

# Alias de champs dans un objet carte JSON
_NAME_KEYS = ("name", "card_name", "card", "cardname", "product_name")
_QTY_KEYS = ("quantity", "qty", "count", "amount", "copies")
_SET_KEYS = ("set", "set_code", "edition", "expansion")
_NUM_KEYS = ("collector_number", "card_number", "number", "cn")
_ZONE_KEYS = ("board", "zone", "section")
_FOIL_KEYS = ("foil", "is_foil", "finish", "printing")
_LANG_KEYS = ("language", "lang")
_COND_KEYS = ("condition", "quality")
_SCRY_KEYS = ("scryfall_id", "id")
_OID_KEYS = ("oracle_id",)
_CM_KEYS = ("cardmarket_id",)


def _get(obj: dict, keys: tuple[str, ...]) -> str:
    """La première valeur renseignée parmi ces clés, en texte ; « » si aucune."""
    value = next((obj[key] for key in keys if obj.get(key) is not None), "")
    if isinstance(value, bool):
        return "true" if value else "false"
    return clean_line(str(value)).strip() if isinstance(value, (str, int, float)) else ""


def _identifier(value: str) -> str | None:
    """Un identifiant Scryfall, ou None : « id » désigne souvent tout autre chose."""
    return value.lower() if len(value) == 36 else None


class JsonParser(BaseParser):
    source_name = "json"
    supported_extensions = [".json"]
    supported_mime_types = ["application/json"]

    def can_parse(self, raw: str | bytes) -> int:
        if isinstance(raw, bytes):
            raw = self.decode_bytes(raw)
        # Même abîmé ou sans carte : ce parseur dira ce qui cloche, celui du texte y
        # lirait des noms. Un titre de section, « [Commander] », ouvre aussi un crochet.
        return 95 if re.match(r'\s*(?:\{|\[\s*[{\["])', raw) else 0

    def parse(self, raw: str | bytes) -> CanonicalDeckImport:
        if isinstance(raw, bytes):
            raw = self.decode_bytes(raw)

        result = CanonicalDeckImport(
            source=ImportSource.JSON,
            source_format="JSON",
        )
        if len(raw.encode("utf-8", errors="replace")) > _MAX_JSON_BYTES:
            result.errors.append("Fichier JSON trop lourd : 1 Mo au plus. "
                                 "Coupez la liste en deux, ou exportez-la en CSV.")
            return result

        try:
            data = json.loads(raw)
        except (ValueError, OverflowError, RecursionError):
            result.errors.append("Ce fichier JSON est abîmé. Exportez-le de nouveau, "
                                 "ou collez la liste sous forme de texte.")
            return result

        cards = self._cards(data, result)
        if cards is None:
            result.errors.append("Aucune liste de cartes dans ce fichier JSON. "
                                 "Exportez votre liste en texte ou en CSV.")
            return result

        result.statistics.lines_received = len(cards)
        builder = DeckBuilder(result)
        for number, (item, zone) in enumerate(cards, 1):
            if not isinstance(item, dict):
                item = {}
            name = _get(item, _NAME_KEYS)
            cardmarket_id = _get(item, _CM_KEYS)
            builder.add(CanonicalEntry(
                line_number=number,
                raw_line=json.dumps(item, ensure_ascii=False),
                quantity=parse_quantity(_get(item, _QTY_KEYS)),
                raw_name=name,
                canonical_name=name,
                set_code=_get(item, _SET_KEYS).upper() or None,
                collector_number=_get(item, _NUM_KEYS) or None,
                language=clean_language(_get(item, _LANG_KEYS)),
                condition=clean_condition(_get(item, _COND_KEYS)),
                finish=parse_finish(_get(item, _FOIL_KEYS)),
                zone=zone or self.detect_zone_header(_get(item, _ZONE_KEYS)) or Zone.MAINBOARD,
                scryfall_id=_identifier(_get(item, _SCRY_KEYS)),
                oracle_id=_identifier(_get(item, _OID_KEYS)),
                cardmarket_product_id=int(cardmarket_id) if cardmarket_id.isdecimal() else None,
            ))
        return builder.close()

    def _cards(self, data: Any, result: CanonicalDeckImport) -> list[tuple[Any, Zone | None]] | None:
        """Les cartes du fichier et la zone que leur propriété désigne, ou None."""
        if isinstance(data, list):
            return [(item, None) for item in data]
        if not isinstance(data, dict):
            return None
        result.deck_name = _get(data, ("name", "deck_name", "deckName")) or None
        result.format = _get(data, ("format",)).lower() or None
        zoned = [prop for prop in _ZONE_PROPS if isinstance(data.get(prop), list)]
        if zoned:
            return [(item, self.detect_zone_header(prop)) for prop in zoned for item in data[prop]]
        flat = next((data[prop] for prop in _LIST_PROPS
                     if isinstance(data.get(prop), list) and data[prop]), None)
        return None if flat is None else [(item, None) for item in flat]
