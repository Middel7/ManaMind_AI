"""Parseur XMage .dck — lignes du type '1 [SET:num] Card Name'."""

from __future__ import annotations

import re

from ..models import (
    CanonicalDeckImport,
    CanonicalEntry,
    ImportSource,
    Zone,
)
from .base import BaseParser, DeckBuilder, clean_line

_RE_LINE = re.compile(
    r"""
    ^[ \t]*
    (?P<qty>\d{1,4})\s+
    \[(?P<set>[A-Za-z0-9]+):(?P<num>[^\s\[\]]+)\]\s+
    (?P<name>.+?)\s*$
    """,
    re.VERBOSE | re.MULTILINE,
)
_RE_SB = re.compile(r"^SB:\s+", re.IGNORECASE)
# L'auteur du deck, et la disposition de ses cartes dans l'éditeur
_NOT_CARDS = ("#", "//", "AUTHOR:", "LAYOUT ")


class XMageParser(BaseParser):
    source_name = "xmage"
    supported_extensions = [".dck"]
    supported_mime_types = ["text/plain"]

    def can_parse(self, raw: str | bytes) -> int:
        if isinstance(raw, bytes):
            raw = self.decode_bytes(raw)
        # Ne pas confondre avec Forge (qui commence par [metadata])
        if re.search(r"^\[metadata\]", raw, re.MULTILINE | re.IGNORECASE):
            return 0
        matches = _RE_LINE.findall(raw)
        return min(95, 50 + len(matches) * 10) if matches else 0

    def parse(self, raw: str | bytes) -> CanonicalDeckImport:
        if isinstance(raw, bytes):
            raw = self.decode_bytes(raw)

        result = CanonicalDeckImport(
            source=ImportSource.XMAGE,
            source_format="XMage .dck",
        )
        lines = self.split_lines(raw, result.statistics)
        builder = DeckBuilder(result)
        current_zone = Zone.MAINBOARD

        for lineno, line in enumerate(lines, 1):
            stripped = clean_line(line).strip()
            zone = self.detect_zone_header(stripped) if stripped else None
            if zone is not None:
                current_zone = zone
                builder.zones.add(zone.value)
                continue
            if stripped.startswith("NAME:"):
                result.deck_name = stripped[5:].strip() or None
                continue
            if not stripped or stripped.startswith(_NOT_CARDS):
                continue

            is_sb = bool(_RE_SB.match(stripped))
            m = _RE_LINE.match(_RE_SB.sub("", stripped))
            if not m:
                builder.skip_line(lineno, stripped)
                continue

            name = m.group("name").strip()
            builder.add(CanonicalEntry(
                line_number=lineno,
                raw_line=line.rstrip(),
                quantity=int(m.group("qty")),
                raw_name=name,
                canonical_name=name,
                set_code=m.group("set").upper(),
                collector_number=m.group("num"),
                zone=Zone.SIDEBOARD if is_sb else current_zone,
            ))

        return builder.close()
