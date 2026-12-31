"""
Parseurs XML : Magic Online .dek et Cockatrice .cod.
Protection XXE intégrée (pas d'entités externes, pas de DTD).
"""

from __future__ import annotations

import re
from xml.etree import ElementTree as ET

from ..models import (
    CanonicalDeckImport,
    CanonicalEntry,
    ImportSource,
    Zone,
)
from .base import BaseParser, DeckBuilder, clean_line
from .csv_parser import parse_quantity

_MAX_XML_BYTES = 2 * 1024 * 1024  # 2 Mo pour XML

# Bannir les entités externes dans le XML
_RE_DECLARATION = re.compile(r"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


def _safe_parse_xml(text: str, result: CanonicalDeckImport) -> ET.Element | None:
    """La racine du fichier, ou None avec l'erreur à montrer. Protégé contre XXE."""
    if _RE_DECLARATION.search(text):
        result.errors.append("Ce fichier XML contient des déclarations refusées par sécurité. "
                             "Exportez la liste en texte.")
        return None
    if len(text.encode("utf-8", errors="replace")) > _MAX_XML_BYTES:
        result.errors.append("Fichier trop lourd : 2 Mo au plus. Exportez la liste en texte.")
        return None
    try:
        return ET.fromstring(text)
    except ET.ParseError:
        result.errors.append("Ce fichier est abîmé. Exportez-le de nouveau, "
                             "ou collez la liste sous forme de texte.")
        return None


def _entry(number: int, element: ET.Element, name: str, quantity: str, zone: Zone) -> CanonicalEntry:
    copies = parse_quantity(element.get(quantity, ""))
    title = clean_line(element.get(name, "")).strip()
    return CanonicalEntry(line_number=number, raw_line=f"{copies} {title}", quantity=copies,
                          raw_name=title, canonical_name=title, zone=zone)


class MtgoDekParser(BaseParser):
    """Parseur Magic Online .dek XML."""

    source_name = "mtgo"
    supported_extensions = [".dek"]
    supported_mime_types = ["application/xml", "text/xml"]

    def can_parse(self, raw: str | bytes) -> int:
        if isinstance(raw, bytes):
            raw = self.decode_bytes(raw)
        # Magic Online écrit « <Deck xmlns:xsd=… ». Tout autre XML arrive ici aussi :
        # il n'y trouvera aucune carte, là où le texte prenait ses balises pour des noms.
        return 95 if re.match(r"\s*<(?:\?xml|Deck\b)", raw) else 0

    def parse(self, raw: str | bytes) -> CanonicalDeckImport:
        if isinstance(raw, bytes):
            raw = self.decode_bytes(raw)

        result = CanonicalDeckImport(
            source=ImportSource.MTGO,
            source_format="Magic Online .dek XML",
        )
        root = _safe_parse_xml(raw, result)
        if root is None:
            return result

        cards = list(root.iter("Cards"))
        result.statistics.lines_received = len(cards)
        builder = DeckBuilder(result)
        for number, element in enumerate(cards, 1):
            aside = element.get("Sideboard", "false").lower() == "true"
            entry = _entry(number, element, "Name", "Quantity",
                           Zone.SIDEBOARD if aside else Zone.MAINBOARD)
            entry.source_identifier = element.get("CatID")
            builder.add(entry)
        return builder.close()


class CockatriceParser(BaseParser):
    """Parseur Cockatrice .cod XML."""

    source_name = "cockatrice"
    supported_extensions = [".cod"]
    supported_mime_types = ["application/xml", "text/xml"]

    def can_parse(self, raw: str | bytes) -> int:
        if isinstance(raw, bytes):
            raw = self.decode_bytes(raw)
        return 99 if "<cockatrice_deck" in raw.lower() else 0

    def parse(self, raw: str | bytes) -> CanonicalDeckImport:
        if isinstance(raw, bytes):
            raw = self.decode_bytes(raw)

        result = CanonicalDeckImport(
            source=ImportSource.COCKATRICE,
            source_format="Cockatrice .cod XML",
        )
        root = _safe_parse_xml(raw, result)
        if root is None:
            return result

        result.deck_name = (root.findtext("deckname") or "").strip() or None
        result.format = (root.findtext("general/format") or "").strip().lower() or None

        cards = [(zone, card) for zone in root.findall("zone") for card in zone.findall("card")]
        result.statistics.lines_received = len(cards)
        builder = DeckBuilder(result)
        for number, (zone, element) in enumerate(cards, 1):
            entry = _entry(number, element, "name", "number",
                           self.detect_zone_header(zone.get("name", "")) or Zone.OTHER)
            # Écrits seulement quand l'illustration a été choisie dans Cockatrice
            entry.set_code = element.get("setShortName", "").upper() or None
            entry.collector_number = element.get("collectorNumber") or None
            entry.scryfall_id = element.get("uuid", "").lower() or None
            builder.add(entry)
        return builder.close()
