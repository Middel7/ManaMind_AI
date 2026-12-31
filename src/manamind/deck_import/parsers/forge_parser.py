"""Parseur Forge .dck — fichier INI-like avec sections [metadata], [main], etc."""

from __future__ import annotations

import re

from ..models import (
    CanonicalDeckImport,
    CanonicalEntry,
    ImportSource,
    Zone,
)
from .base import BaseParser, DeckBuilder, clean_line

_RE_SECTION = re.compile(r"^\[([^\]]+)\]$")
# « 1 Sol Ring+|CMM|2 » : la seconde illustration de Sol Ring dans CMM, en foil.
# Lu comme un numéro de collection, ce rang désignait une autre carte à chaque ligne.
_RE_CARD = re.compile(
    r"""
    ^(?P<qty>\d{1,4})\s+
    (?P<name>[^|]+?)(?P<foil>\+)?
    (?:\|(?P<set>[A-Za-z0-9]+))?
    (?:\|\d{1,2}(?=\||$))?                 # rang de l'illustration
    (?:\|\[?(?P<num>[^\s|\[\]#]+)\]?)?     # numéro de collection
    (?:\|.*)?$
    """,
    re.VERBOSE,
)


class ForgeParser(BaseParser):
    source_name = "forge"
    supported_extensions = [".dck"]
    supported_mime_types = ["text/plain"]

    def can_parse(self, raw: str | bytes) -> int:
        if isinstance(raw, bytes):
            raw = self.decode_bytes(raw)
        has_metadata = bool(re.search(r"^\[metadata\]", raw, re.MULTILINE | re.IGNORECASE))
        has_main = bool(re.search(r"^\[main\]", raw, re.MULTILINE | re.IGNORECASE))
        if has_metadata and has_main:
            return 98
        if has_metadata:
            return 60
        return 0

    def parse(self, raw: str | bytes) -> CanonicalDeckImport:
        if isinstance(raw, bytes):
            raw = self.decode_bytes(raw)

        result = CanonicalDeckImport(
            source=ImportSource.FORGE,
            source_format="Forge .dck",
        )
        lines = self.split_lines(raw, result.statistics)
        builder = DeckBuilder(result)
        current_zone: Zone | None = None

        for lineno, line in enumerate(lines, 1):
            stripped = clean_line(line).strip()
            if not stripped or stripped.startswith("#") or stripped.startswith("//"):
                continue

            # Métadonnées ?
            sec = _RE_SECTION.match(stripped)
            if sec:
                name = sec.group(1)
                current_zone = (None if name.lower() == "metadata"
                                else self.detect_zone_header(name) or Zone.OTHER)
                if current_zone not in (None, Zone.OTHER):
                    builder.zones.add(current_zone.value)
                continue

            # Métadonnée Name= ?
            if current_zone is None:
                if stripped.lower().startswith("name="):
                    result.deck_name = stripped[5:].strip()
                elif stripped.lower().startswith("format="):
                    result.format = stripped[7:].strip().lower()
                continue

            if current_zone == Zone.TOKEN:
                continue

            m = _RE_CARD.match(stripped)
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
                set_code=(m.group("set") or "").upper() or None,
                collector_number=m.group("num") or None,
                finish="foil" if m.group("foil") else None,
                zone=current_zone,
            ))

        return builder.close()
