"""
Parseur JSON — un tableau de cartes, ou un objet qui les range par zone, en une
seule liste, ou des deux façons à la fois.
Validation de structure stricte pour éviter l'injection via JSON malformé.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any

from ...commanders import split_commanders
from ..catalogue import name_keys
from ..models import (
    CanonicalDeckImport,
    CanonicalEntry,
    ImportSource,
    Zone,
)
from .base import (
    MAX_LINES, BaseParser, DeckBuilder, clean_condition, clean_language, clean_line,
)
from .csv_parser import parse_finish, parse_quantity

_MAX_JSON_BYTES = 1 * 1024 * 1024  # 1 Mo

Row = tuple[Any, Zone | None]      # une carte du fichier, et la zone que sa propriété désigne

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

# Alias de champs dans un objet carte JSON, tels que `_props` les écrit
_NAME_KEYS = ("name", "cardname", "card", "productname")
_QTY_KEYS = ("quantity", "qty", "count", "amount", "copies")
_SET_KEYS = ("set", "setcode", "edition", "expansion")
_NUM_KEYS = ("collectornumber", "cardnumber", "number", "cn")
_ZONE_KEYS = ("board", "zone", "section")
_FOIL_KEYS = ("foil", "isfoil", "finish", "printing")
_LANG_KEYS = ("language", "lang")
_COND_KEYS = ("condition", "quality")
_SCRY_KEYS = ("scryfallid", "id")
_OID_KEYS = ("oracleid",)
_CM_KEYS = ("cardmarketid",)


def _props(obj: dict) -> dict:
    """Les propriétés sans capitales ni tirets : « setCode » vaut « set_code »."""
    return {re.sub(r"[ _-]", "", key).lower(): value for key, value in obj.items()}


def _get(obj: dict, keys: tuple[str, ...]) -> str:
    """La première valeur renseignée parmi ces clés, en texte ; « » si aucune."""
    value = next((obj[key] for key in keys if obj.get(key) is not None), "")
    if isinstance(value, bool):
        return "true" if value else "false"
    return clean_line(str(value)).strip() if isinstance(value, (str, int, float)) else ""


def _card(item: Any) -> dict:
    """Une carte du fichier : un objet, ou une ligne écrite comme dans une liste collée."""
    if isinstance(item, str):
        line = BaseParser.parse_card_line(item, 0) or {"raw_name": item, "zone": Zone.MAINBOARD}
        item = {**line, "name": line["raw_name"], "zone": line["zone"].value}
    return _props(item) if isinstance(item, dict) else {}


def _name(item: Any) -> str:
    return _get(_card(item), _NAME_KEYS)


def _face(item: Any) -> str:
    """Ce qui reconnaît une carte d'une ligne à l'autre, avec ou sans son verso."""
    return name_keys(_name(item))[2]


def _details(item: Any) -> int:
    """Combien de choses une ligne dit de l'exemplaire, en plus de son nom."""
    card = _card(item)
    return sum(bool(_get(card, keys)) for keys in (
        _SET_KEYS, _NUM_KEYS, _FOIL_KEYS, _LANG_KEYS, _COND_KEYS, _SCRY_KEYS))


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

        stats = result.statistics
        stats.lines_received = len(cards) + stats.lines_truncated
        builder = DeckBuilder(result)
        for number, (item, zone) in enumerate(cards, 1):
            card = _card(item)
            name = _get(card, _NAME_KEYS)
            cardmarket_id = _get(card, _CM_KEYS)
            builder.add(CanonicalEntry(
                line_number=number,
                raw_line=item if isinstance(item, str) else json.dumps(item, ensure_ascii=False),
                quantity=parse_quantity(_get(card, _QTY_KEYS)),
                raw_name=name,
                canonical_name=name,
                set_code=_get(card, _SET_KEYS).upper() or None,
                collector_number=_get(card, _NUM_KEYS) or None,
                language=clean_language(_get(card, _LANG_KEYS)),
                condition=clean_condition(_get(card, _COND_KEYS)),
                finish=parse_finish(_get(card, _FOIL_KEYS)),
                zone=zone or self.detect_zone_header(_get(card, _ZONE_KEYS)) or Zone.MAINBOARD,
                scryfall_id=_identifier(_get(card, _SCRY_KEYS)),
                oracle_id=_identifier(_get(card, _OID_KEYS)),
                cardmarket_product_id=int(cardmarket_id) if re.fullmatch(r"\d{1,9}", cardmarket_id) else None,
            ))
        return builder.close()

    def _cards(self, data: Any, result: CanonicalDeckImport) -> list[Row] | None:
        """Les cartes du fichier et la zone que leur propriété désigne, ou None."""
        if isinstance(data, list):
            return [(item, None) for item in self._listed(data, result)]
        if not isinstance(data, dict):
            return None
        props = _props(data)
        result.deck_name = _get(props, ("name", "deckname")) or None
        result.format = _get(props, ("format",)).lower() or None

        def zoned(*zones: Zone) -> list[Row]:
            return [(item, zone) for prop, zone in _ZONE_PROPS.items() if zone in zones
                    for item in self._listed(props.get(prop), result, alone=zone in _LEADERS)]

        # Sans deck principal à part, la liste entière en tient lieu.
        main = zoned(Zone.MAINBOARD) or [(item, None) for item in next(
            filter(None, (self._listed(props.get(prop), result) for prop in _LIST_PROPS)), [])]
        return [*self._once(zoned(*_LEADERS), main),
                *zoned(Zone.SIDEBOARD, Zone.MAYBEBOARD)] or None

    @staticmethod
    def _once(leaders: list[Row], main: list[Row]) -> list[Row]:
        """Les cartes mises à part, puis les autres : le commandant que la liste répète
        ne compte pas double.

        De ses deux lignes reste la plus détaillée : l'une n'est souvent qu'un nom,
        quand l'autre dit l'édition et la finition.
        """
        listed = [(_face(item), item, zone) for item, zone in main]
        rows: dict[str | int, list] = defaultdict(list)
        for face, item, _ in listed:
            rows[face].append(item)
        apart: dict[str | int, Zone | None] = {}
        for position, (item, zone) in enumerate(leaders):
            # « A & B » sont deux commandants si la liste porte l'un et l'autre :
            # un seul nom peut aussi contenir un « & ».
            pair = split_commanders(_name(item))
            two = len(pair) == 2 and all(_face(name) in rows for name in pair)
            for one in pair if two else [item]:
                face = _face(one) or position      # sans nom, une ligne n'en répète aucune
                rows[face].append(one)
                apart.setdefault(face, zone)
        return [*((max(rows[face], key=_details), zone) for face, zone in apart.items()),
                *((item, zone) for face, item, zone in listed if face not in apart)]

    @staticmethod
    def _listed(value: Any, result: CanonicalDeckImport, *, alone: bool = False) -> list:
        """Les cartes d'une propriété, bornées ; celles qui dépassent sont comptées.

        `alone` : elle peut n'en porter qu'une, sans crochets.
        """
        if not isinstance(value, list):
            return [value] if alone and _name(value) else []
        result.statistics.lines_truncated += len(value[MAX_LINES:])
        return value[:MAX_LINES]
