"""Bilan d'une liste vérifiée : ce qui est sûr, ce qui demande un regard, ce qui se perd."""

from __future__ import annotations

from collections.abc import Iterable

from .models import CanonicalDeckImport, CanonicalEntry, Zone

# Posé sur un commandant que la liste ne nomme pas, mais isole.
DEDUCED_TAG = "commandant_deduit"


def build_review(deck: CanonicalDeckImport) -> dict:
    """Compte la liste. `total` est la somme des trois parts.

    Les éditions à préciser traversent ces parts au lieu d'en former une. Elles
    n'empêchent rien, et une simple liste de noms n'en donne aucune : `to_review`
    ne compte que les lignes où l'on attend un choix.
    """
    stats = deck.statistics
    tally = _tally(deck.entries)
    zones = sorted({entry.zone.value for entry in deck.entries})
    return {
        "lines_received": stats.lines_received,
        "lines_analysed": len(deck.entries) + stats.ignored_entries,
        "lines_ignored": stats.ignored_entries,
        "lines_truncated": stats.lines_truncated,
        **tally,
        "commanders": [
            {"name": entry.canonical_name or entry.raw_name, "scryfall_id": entry.scryfall_id,
             "deduced": DEDUCED_TAG in entry.tags}
            for entry in deck.entries if entry.zone == Zone.COMMANDER
        ],
        "to_review": tally["ambiguous"]["lines"] + tally["unrecognized"]["lines"],
        "zones": {zone: _tally(e for e in deck.entries if e.zone.value == zone) for zone in zones},
    }


def _tally(entries: Iterable[CanonicalEntry]) -> dict:
    parts = {part: {"lines": 0, "copies": 0}
             for part in ("total", "identified", "ambiguous", "unrecognized", "unknown_edition")}
    for entry in entries:
        kinds = ["total", entry.review_state]
        if entry.review_state != "unrecognized" and entry.edition_state != "known":
            kinds.append("unknown_edition")
        for kind in kinds:
            parts[kind]["lines"] += 1
            parts[kind]["copies"] += entry.quantity
    return parts
