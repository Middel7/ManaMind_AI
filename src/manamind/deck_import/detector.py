"""Détection automatique du format d'une decklist par analyse du contenu."""

from __future__ import annotations

import re

from .models import DetectionResult, ImportSource
from .parsers.base import BaseParser, opening
from .parsers.csv_parser import looks_like_csv, map_header, read_header

# ── Signatures XML ──────────────────────────────────────────────────────────

_RE_COCKATRICE = re.compile(r"<cockatrice_deck", re.IGNORECASE)
_RE_MTGO_DEK = re.compile(r"<Deck\b.*<Cards\s+CatID=", re.DOTALL | re.IGNORECASE)
_RE_XML_DECL = re.compile(r"<\?xml", re.IGNORECASE)

# ── Signatures Forge ─────────────────────────────────────────────────────────
_RE_FORGE_METADATA = re.compile(r"^\[metadata\]", re.MULTILINE | re.IGNORECASE)
_RE_FORGE_MAIN = re.compile(r"^\[main\]", re.MULTILINE | re.IGNORECASE)
_RE_FORGE_COMMANDER = re.compile(r"^\[commander\]", re.MULTILINE | re.IGNORECASE)

# ── Signatures XMage ─────────────────────────────────────────────────────────
# Ligne type : "1 [CMM:396] Sol Ring"
_RE_XMAGE_LINE = re.compile(r"^\d+\s+\[[A-Z0-9]+:\d+[a-z]?\]\s+\S", re.MULTILINE)

# ── Signatures Arena ─────────────────────────────────────────────────────────
# En-têtes + lignes avec (SET) numéro
_RE_ARENA_HEADER = re.compile(
    r"^(Commander|Deck|Sideboard|Maybeboard)\s*$", re.MULTILINE | re.IGNORECASE
)
_RE_ARENA_LINE = re.compile(r"^\d+x?\s+.+\([A-Z0-9]{2,6}\)\s+\d+", re.MULTILINE)

# ── Signatures MTGO texte ────────────────────────────────────────────────────
_RE_MTGO_SB = re.compile(r"^SB:\s+\d+\s+", re.MULTILINE)

# ── Signatures texte structuré générique ─────────────────────────────────────
_RE_SECTION_HEADER = re.compile(
    r"^(//\s*)?(Commander|Commanders?|Deck|Main|Mainboard|Sideboard|Side|"
    r"Maybeboard|Maybe|Companion|Reserve|Tokens?)\s*:?\s*$",
    re.MULTILINE | re.IGNORECASE,
)
_RE_CARD_LINE = re.compile(r"^\d+x?\s+\S", re.MULTILINE)

# ── JSON ─────────────────────────────────────────────────────────────────────
_RE_JSON_START = re.compile(r"^\s*[\[{]")


def detect(raw: str | bytes) -> DetectionResult:
    """Détecte le format d'une decklist à partir de son contenu brut."""
    text = (BaseParser.decode_bytes(raw) if isinstance(raw, bytes) else raw).strip()
    start = opening(text)
    candidates: list[tuple[int, ImportSource, str, list[str]]] = []  # (score, source, format, reasons)

    # ── 1. XML ───────────────────────────────────────────────────────────────
    if _RE_XML_DECL.match(start) or start.startswith("<"):
        if _RE_COCKATRICE.search(start):
            candidates.append((99, ImportSource.COCKATRICE, "Cockatrice .cod XML", ["<cockatrice_deck> tag found"]))
        elif _RE_MTGO_DEK.search(start):
            candidates.append((99, ImportSource.MTGO, "Magic Online .dek XML", ["<Deck><Cards CatID=> found"]))
        else:
            candidates.append((40, ImportSource.UNKNOWN, "Unknown XML", ["XML declaration found"]))

    # ── 2. Forge .dck ────────────────────────────────────────────────────────
    if _RE_FORGE_METADATA.search(start) and _RE_FORGE_MAIN.search(start):
        reasons = ["[metadata] and [main] sections found"]
        if _RE_FORGE_COMMANDER.search(start):
            reasons.append("[commander] section found")
        candidates.append((98, ImportSource.FORGE, "Forge .dck", reasons))

    # ── 3. XMage .dck ────────────────────────────────────────────────────────
    xmage_matches = _RE_XMAGE_LINE.findall(start)
    if xmage_matches:
        score = min(95, 70 + len(xmage_matches) * 5)
        candidates.append((score, ImportSource.XMAGE, "XMage .dck", [f"{len(xmage_matches)} [SET:num] lines found"]))

    # ── 4. CSV / TSV ─────────────────────────────────────────────────────────
    csv_score, sep = _score_csv(start)
    if csv_score > 0:
        fmt = {",": "CSV", ";": "CSV (semicolon)", "\t": "TSV"}[sep]
        candidates.append((csv_score, ImportSource.CSV, fmt, [f"CSV headers detected, separator={sep!r}"]))

    # ── 5. JSON ──────────────────────────────────────────────────────────────
    if _RE_JSON_START.match(text):
        try:
            import json
            json.loads(text)
            candidates.append((97, ImportSource.JSON, "JSON", ["Valid JSON structure"]))
        except (ValueError, OverflowError, RecursionError):
            pass

    # ── 6. Arena (en-têtes + lignes SET+num) ─────────────────────────────────
    arena_headers = _RE_ARENA_HEADER.findall(start)
    arena_lines = _RE_ARENA_LINE.findall(start)
    if arena_headers and arena_lines:
        score = min(90, 60 + len(arena_lines) * 3)
        candidates.append((score, ImportSource.ARENA, "MTG Arena", [
            f"{len(arena_headers)} section headers",
            f"{len(arena_lines)} Arena-style card lines",
        ]))

    # ── 7. MTGO texte avec SB: ───────────────────────────────────────────────
    sb_matches = _RE_MTGO_SB.findall(start)
    if sb_matches:
        candidates.append((75, ImportSource.MTGO, "Magic Online text", [f"{len(sb_matches)} SB: lines found"]))

    # ── 8. Texte structuré générique ─────────────────────────────────────────
    section_headers = _RE_SECTION_HEADER.findall(start)
    card_lines = _RE_CARD_LINE.findall(start)
    if card_lines:
        score = 30 + min(40, len(card_lines) * 2)
        if section_headers:
            score = min(score + 20, 80)
        candidates.append((score, ImportSource.GENERIC_TEXT, "Generic text", [
            f"{len(card_lines)} card lines",
            f"{len(section_headers)} section headers",
        ]))

    # ── Sélectionner le meilleur candidat ────────────────────────────────────
    if not candidates:
        return DetectionResult(
            source=ImportSource.UNKNOWN,
            source_format="unknown",
            confidence=0,
            reasons=["No recognizable pattern found"],
        )

    candidates.sort(key=lambda c: c[0], reverse=True)
    best_score, best_source, best_format, best_reasons = candidates[0]

    alternatives = [
        {"source": s.value, "format": f, "confidence": sc}
        for sc, s, f, _ in candidates[1:4]
    ]

    return DetectionResult(
        source=best_source,
        source_format=best_format,
        confidence=best_score,
        alternatives=alternatives,
        reasons=best_reasons,
    )


def _score_csv(text: str) -> tuple[int, str]:
    """Le score CSV (0 = pas un CSV) et le séparateur, lus comme le fera le parseur."""
    headers, sep = read_header(text)
    matches = [field for field in map(map_header, headers) if field]
    if len(headers) < 2 or not matches:
        return 0, sep
    if looks_like_csv(set(matches)):
        return 85 + min(10, len(matches) * 3), sep
    return (50 if len(headers) >= 3 else 0), sep
