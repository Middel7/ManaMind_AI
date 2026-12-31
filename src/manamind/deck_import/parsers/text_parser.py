"""
Parseur texte générique — couvre tous les formats texte :
Arena, Moxfield export, MTGO texte, format simple, sections structurées.
"""

from __future__ import annotations

import re

from ..models import (
    CanonicalDeckImport,
    CanonicalEntry,
    ImportSource,
    Zone,
)
from ..resolver import TRAILING_BLOCK_TAG
from .base import BaseParser, DeckBuilder, clean_line

# En-têtes de métadonnées Moxfield/Arena à ignorer silencieusement
_RE_META_NAME = re.compile(r'^(?:Name|Nom)\s*[:\s]\s*"?([^"]+)"?\s*$', re.IGNORECASE)
# « Commandant : Krenko, Mob Boss » : la section et sa carte sur une seule ligne
_RE_NAMED_COMMANDER = re.compile(r"^(?:commanders?|commandants?)\s*:\s*(?=\S)", re.IGNORECASE)
_RE_BRACKET_HEADER = re.compile(r"^\[\s*[^\[\]\d][^\[\]]*\]\s*:?\s*$")
_META_SKIP_LINES = re.compile(
    r'^(About|[AÀ]\s+propos|Description|Format|Deck\s+Description)\s*$',
    re.IGNORECASE,
)
_RE_URL = re.compile(r"^https?://\S+$", re.IGNORECASE)


class TextParser(BaseParser):
    source_name = "generic_text"
    supported_extensions = [".txt", ".dck", ".dek"]
    supported_mime_types = ["text/plain"]

    def can_parse(self, raw: str | bytes) -> int:
        if isinstance(raw, bytes):
            raw = self.decode_bytes(raw)
        lines = [ln for ln in raw.splitlines() if ln.strip()]
        if not lines:
            return 0
        card_lines = sum(1 for ln in lines if self._is_card_line(ln))
        if card_lines == 0:
            return 0
        ratio = card_lines / len(lines)
        return min(70, int(ratio * 100))

    def parse(self, raw: str | bytes) -> CanonicalDeckImport:
        if isinstance(raw, bytes):
            raw = self.decode_bytes(raw)

        result = CanonicalDeckImport(
            source=ImportSource.GENERIC_TEXT,
            source_format="Generic text",
        )
        lines = self.split_lines(raw, result.statistics)
        builder = DeckBuilder(result)

        current_zone = Zone.MAINBOARD
        # Blocs séparés par des lignes vides : sans en-tête de section, le
        # dernier bloc d'un export Moxfield (MTGO, texte simple) porte les
        # commandants. Le résolveur décide s'il s'agit bien de commandants.
        block = 0
        entry_blocks: list[int] = []
        header_seen = False

        for lineno, line in enumerate(lines, start=1):
            stripped = clean_line(line).strip()

            if not stripped:
                if entry_blocks and entry_blocks[-1] == block:
                    block += 1
                # Une ligne vide clôt la section du commandant : beaucoup de
                # listes n'annoncent pas la suite, et le deck entier passait
                # pour ses commandants.
                if current_zone == Zone.COMMANDER and result.entries \
                        and result.entries[-1].zone == Zone.COMMANDER:
                    current_zone = Zone.MAINBOARD
                continue

            # Titre de section, écrit seul ou en commentaire : « // Commandant »
            zone = self.detect_zone_header(stripped)
            # Autre titre entre crochets : un rangement propre à l'utilisateur
            # ([PIOCHE], [RAMP]…), qui ouvre lui aussi le deck principal.
            if zone is None and _RE_BRACKET_HEADER.match(stripped):
                zone = Zone.MAINBOARD
            if zone is not None:
                current_zone = zone
                builder.zones.add(zone.value)
                header_seen = True
                continue

            if stripped.startswith(("//", "#")) or _META_SKIP_LINES.match(stripped) \
                    or not any(char.isalnum() for char in stripped):      # « ----- »
                continue

            # Ligne de métadonnée "Name ..." → nom du deck
            m_name = _RE_META_NAME.match(stripped)
            if m_name:
                result.deck_name = result.deck_name or m_name.group(1).strip()
                continue

            if _RE_URL.match(stripped):
                builder.skip(f"Ligne {lineno} écartée : une adresse web n’est pas une carte. "
                             "Collez les lignes de la liste.")
                continue

            # Ligne carte
            named = _RE_NAMED_COMMANDER.match(stripped)
            parsed = self.parse_card_line(stripped[named.end():] if named else stripped, lineno,
                                          Zone.COMMANDER if named else current_zone)
            if parsed is None:
                builder.skip_line(lineno, stripped)
                continue

            added = builder.add(CanonicalEntry(
                line_number=parsed["line_number"],
                raw_line=stripped,
                quantity=parsed["quantity"],
                raw_name=parsed["raw_name"],
                canonical_name=parsed["raw_name"],
                set_code=parsed["set_code"],
                collector_number=parsed["collector_number"],
                finish=parsed["finish"],
                zone=parsed["zone"],
            ))
            if added:
                entry_blocks.append(block)

        if not header_seen and entry_blocks and entry_blocks[-1] > entry_blocks[0]:
            for entry, entry_block in zip(result.entries, entry_blocks):
                if entry_block == entry_blocks[-1]:
                    entry.tags.append(TRAILING_BLOCK_TAG)

        result.source_format = self._guess_source_format(raw, result)
        return builder.close()

    def _is_card_line(self, line: str) -> bool:
        stripped = line.strip()
        if not stripped:
            return False
        parsed = self.parse_card_line(stripped, 0)
        return parsed is not None and bool(parsed["raw_name"])

    def _guess_source_format(self, raw: str, result: CanonicalDeckImport) -> str:
        """Affine la détection de source entre Arena, MTGO, Moxfield, générique."""
        # Arena : en-têtes + lignes "(SET) num"
        has_arena_headers = bool(re.search(
            r"^(Commander|Commandant|Deck|Sideboard|Réserve)\s*$", raw, re.MULTILINE | re.IGNORECASE
        ))
        has_set_num = any(
            e.set_code and e.collector_number for e in result.entries
        )
        if has_arena_headers and has_set_num:
            result.source = ImportSource.ARENA
            return "MTG Arena"

        # MTGO SB:
        if re.search(r"^SB:\s+", raw, re.MULTILINE):
            result.source = ImportSource.MTGO
            return "Magic Online text"

        if has_set_num:
            result.source = ImportSource.MOXFIELD
            return "Moxfield / structured text"

        return "Generic text"
