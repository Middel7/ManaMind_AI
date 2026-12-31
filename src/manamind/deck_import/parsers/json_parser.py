"""
Parseur JSON — un tableau de cartes, ou un objet qui les range par zone, en une
seule liste, ou des deux façons à la fois.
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

# Propriétés qui désignent chacune une zone : {"commanders": [...], "mainboard": [...]}
_ZONE_PROPS = {
    "commander": Zone.COMMANDER, "commanders": Zone.COMMANDER,
    "companion": Zone.COMPANION, "companions": Zone.COMPANION,
    "mainboard": Zone.MAINBOARD, "main": Zone.MAINBOARD,
    "sideboard": Zone.SIDEBOARD, "side": Zone.SIDEBOARD, "maybeboard": Zone.MAYBEBOARD,
}
_LEADERS = (Zone.COMMANDER, Zone.COMPANION)
# Celles qui portent la liste entière, commandant compris ou non
_LIST_PROPS = ("cards", "entries", "deck")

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


def _card(item: Any) -> dict:
    """Une carte du fichier : un objet, ou son nom seul."""
    return item if isinstance(item, dict) else {"name": item} if isinstance(item, str) else {}


def _name(item: Any) -> str:
    return _get(_card(item), _NAME_KEYS)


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
            item = _card(item)
            name = _name(item)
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
        props = {key.lower(): value for key, value in data.items()}
        result.deck_name = _get(props, ("name", "deck_name", "deckname")) or None
        result.format = _get(props, ("format",)).lower() or None

        def zoned(*zones: Zone) -> list[tuple[Any, Zone | None]]:
            return [(item, zone) for prop, zone in _ZONE_PROPS.items() if zone in zones
                    for item in self._listed(props.get(prop), alone=zone in _LEADERS)]

        leaders, main = zoned(*_LEADERS), zoned(Zone.MAINBOARD)
        if not main:
            # La liste entière tient lieu de deck principal. Le commandant y figure
            # souvent une seconde fois : il ne compte pas double.
            apart = {_name(item).casefold() for item, _ in leaders} - {""}
            whole = next(filter(None, (self._listed(props.get(prop)) for prop in _LIST_PROPS)), [])
            main = [(item, None) for item in whole if _name(item).casefold() not in apart]
        return [*leaders, *main, *zoned(Zone.SIDEBOARD, Zone.MAYBEBOARD)] or None

    @staticmethod
    def _listed(value: Any, *, alone: bool = False) -> list:
        """Les cartes d'une propriété. `alone` : elle peut n'en porter qu'une, sans crochets."""
        if isinstance(value, list):
            return value
        return [value] if alone and _name(value) else []
