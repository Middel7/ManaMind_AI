"""
Parseur CSV / TSV — détection automatique du séparateur et des colonnes.
Supporte BOM, UTF-8, Windows-1252, virgule, point-virgule, tabulation.
"""

from __future__ import annotations

import csv
import io
import re

from ..models import (
    CanonicalDeckImport,
    CanonicalEntry,
    ImportSource,
    Zone,
)
from .base import BaseParser, DeckBuilder, clean_condition, clean_language, clean_line

# ── Colonnes reconnues ────────────────────────────────────────────────────────

# Noms de colonnes en minuscules, sans accents, tirets et soulignés rendus en
# espaces. Selon le site, « Edition » porte un code ou un nom : elle ne sert que
# si aucune autre colonne ne se dit code.
_COLUMNS: dict[str, tuple[str, ...]] = {
    "quantity": ("quantity", "qty", "count", "amount", "copies",
                 "quantite", "qte", "nombre", "nb", "exemplaires", "nombre d'exemplaires"),
    "name": ("name", "card name", "card", "product name",
             "nom", "nom de la carte", "carte"),
    "set_code": ("set code", "edition code", "expansion code",
                 "code edition", "code de l'edition", "code extension", "code de l'extension"),
    "set": ("set", "edition", "expansion", "extension"),
    "set_name": ("set name", "edition name", "nom de l'edition", "nom de l'extension"),
    "collector_number": ("collector number", "collector's number", "card number", "number", "cn",
                         "numero", "numero de collection", "n°", "no"),
    "language": ("language", "lang", "langue"),
    "condition": ("condition", "card condition", "quality", "etat", "qualite"),
    "foil": ("foil", "is foil", "finish", "printing", "etched", "finition", "brillante"),
    "zone": ("board", "zone", "section", "deck section"),
    "scryfall_id": ("scryfall id", "id scryfall"),
    "oracle_id": ("oracle id", "scryfall oracle id", "id oracle"),
    "cardmarket_id": ("cardmarket id", "id cardmarket"),
}
_COLUMN_OF = {alias: field for field, aliases in _COLUMNS.items() for alias in aliases}

# Une première ligne « sep=, » annonce le séparateur au tableur ; les titres suivent.
_RE_SEPARATOR_HINT = re.compile(r'"?sep=.?"?[;,\t]*\s*$', re.IGNORECASE)

_FOIL = {"true", "yes", "1", "foil", "oui", "vrai", "brillante", "premium"}
_NONFOIL = {"false", "no", "0", "nonfoil", "non-foil", "normal", "non", "faux", "normale"}
_ETCHED = {"etched", "foil etched", "gravee"}


def map_header(header: str) -> str | None:
    """Le champ que désigne un titre de colonne, ou None."""
    key = BaseParser.normalize_name(clean_line(header)).strip(" \"'").lower().replace("’", "'")
    return _COLUMN_OF.get(re.sub(r"[\s_\-]+", " ", key))


def looks_like_csv(fields: set[str]) -> bool:
    """Deux colonnes comprises, ou celle du nom seule : aucune carte ne s'appelle « Nom »."""
    return len(fields) >= 2 or "name" in fields


def detect_separator(header: str) -> str:
    """Le séparateur du fichier, lu dans la ligne de titres.

    Les lignes suivantes trompent : « Krenko, Mob Boss » porte une virgule.
    """
    return max("\t;,", key=header.count)


def read_header(raw: str) -> tuple[list[str], str]:
    """Les titres de colonnes, sans leurs guillemets, et le séparateur."""
    first = next((line for line in raw.splitlines()
                  if line.strip() and not _RE_SEPARATOR_HINT.match(line)), "")[:10_000]
    sep = detect_separator(first)
    return next(csv.reader([first], delimiter=sep), []), sep


def parse_quantity(value: str) -> int:
    """Une case vide vaut un exemplaire ; « 0 » dit au contraire qu'il n'y en a pas."""
    found = re.match(r"\s*(-?\d{1,9})", value)
    return int(found.group(1)) if found else 1


def parse_finish(value: str) -> str | None:
    key = BaseParser.normalize_name(value).lower()
    if key in _ETCHED:
        return "etched"
    if key in _FOIL:
        return "foil"
    return "nonfoil" if key in _NONFOIL else None


class CsvParser(BaseParser):
    source_name = "csv"
    supported_extensions = [".csv", ".tsv"]
    supported_mime_types = ["text/csv", "text/tab-separated-values", "text/plain"]

    def can_parse(self, raw: str | bytes) -> int:
        if isinstance(raw, bytes):
            raw = self.decode_bytes(raw)
        headers, _ = read_header(raw)
        if len(headers) < 2:
            return 0
        mapped = {map_header(h) for h in headers} - {None}
        if looks_like_csv(mapped):
            return 90
        return 40 if mapped else 0

    def parse(self, raw: str | bytes) -> CanonicalDeckImport:
        if isinstance(raw, bytes):
            raw = self.decode_bytes(raw)

        result = CanonicalDeckImport(source=ImportSource.CSV)
        lines = self.split_lines(raw.strip("\n\r "), result.statistics)
        builder = DeckBuilder(result)

        headers, sep = read_header(raw)
        result.source_format = {",": "CSV", ";": "CSV (semicolon)", "\t": "TSV"}[sep]

        field_index: dict[str, int] = {}
        unread: list[str] = []
        for index, header in enumerate(headers):
            field = map_header(header)
            if field is None:
                if header.strip():
                    unread.append(header.strip())
            else:
                field_index.setdefault(field, index)
        field_index.setdefault("set_code", field_index.get("set", field_index.get("set_name", -1)))

        if "name" not in field_index:
            result.errors.append(
                "Aucune colonne de nom de carte dans ce fichier. Nommez-la « Nom » ou « Name », "
                f"puis redéposez-le. Colonnes lues : {', '.join(h.strip() for h in headers)[:200]}.")
            return result
        if "quantity" not in field_index:
            result.warnings.append(
                "Aucune colonne de quantité reconnue : chaque ligne compte pour un exemplaire."
                + (f" Colonnes laissées de côté : {', '.join(unread)}." if unread else ""))

        reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=sep)
        try:
            if _RE_SEPARATOR_HINT.match(lines[0]):
                next(reader, None)
            next(reader, None)
            for row in reader:
                self._add_row(builder, row, reader.line_num, field_index, sep)
        except csv.Error:
            builder.skip(f"Fichier illisible à partir de la ligne {reader.line_num + 1} : "
                         "un guillemet n’y est sans doute pas refermé.")

        return builder.close()

    def _add_row(self, builder: DeckBuilder, row: list[str], line_number: int,
                 field_index: dict[str, int], sep: str) -> None:
        def get(field: str) -> str:
            index = field_index.get(field, -1)
            return clean_line(row[index]).strip() if 0 <= index < len(row) else ""

        if not any(cell.strip() for cell in row):
            return
        name = get("name")
        cardmarket_id = get("cardmarket_id")
        builder.add(CanonicalEntry(
            line_number=line_number,
            raw_line=sep.join(row),
            quantity=parse_quantity(get("quantity")),
            raw_name=name,
            canonical_name=name,
            set_code=get("set_code").upper() or None,
            collector_number=get("collector_number") or None,
            language=clean_language(get("language")),
            condition=clean_condition(get("condition")),
            finish=parse_finish(get("foil")),
            zone=self.detect_zone_header(get("zone")) or Zone.MAINBOARD,
            scryfall_id=get("scryfall_id").lower() or None,
            oracle_id=get("oracle_id").lower() or None,
            cardmarket_product_id=int(cardmarket_id) if cardmarket_id.isdecimal() else None,
        ))
