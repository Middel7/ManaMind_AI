"""Interface commune pour tous les parseurs de decklists."""

from __future__ import annotations

import re
import unicodedata
from abc import ABC, abstractmethod

from ..models import CanonicalDeckImport, CanonicalEntry, Zone

# ── Constantes globales ──────────────────────────────────────────────────────

MAX_FILE_BYTES = 5 * 1024 * 1024   # 5 Mo
MAX_LINES = 5_000
MAX_QUANTITY = 1_000
MAX_ENTRIES = 2_000
MAX_NAME = 255                     # la longueur que le catalogue donne à un nom

# ── Titres de section ────────────────────────────────────────────────────────

_SECTIONS: list[tuple[Zone, str]] = [
    (Zone.COMMANDER, r"commanders?|command\s+zone|commandants?|zone\s+de\s+commandement"),
    # « Nom » : le titre d'une colonne de tableur, collée seule.
    (Zone.MAINBOARD, r"deck|main(?:\s*(?:board|deck))?|deck\s+principal|cartes?|cards?|nom|name"),
    (Zone.SIDEBOARD, r"side(?:\s*board)?|sb|r[eé]serve"),
    (Zone.MAYBEBOARD, r"maybe(?:\s*board)?|considering|ideas|peut-?[eê]tre|[aà]\s+envisager|id[eé]es"),
    (Zone.COMPANION, r"companion|compagnon"),
    (Zone.TOKEN, r"tokens?|emblems?|attractions?|stickers?|lessons?|jetons?|embl[eè]mes?"),
    # Un rangement par type de carte ouvre le deck principal : ignoré, il
    # laissait toute la suite dans la section précédente, souvent celle du
    # commandant.
    (Zone.MAINBOARD,
     r"cr[eé]atures?|[eé]ph[eé]m[eè]res?|rituels?|artefacts?|enchantements?|planeswalkers?|batailles?|sorts?"
     r"|terrains?(?:\s+(?:de\s+base|non[\s-]base))?"
     r"|instants?|sorcer(?:y|ies)|artifacts?|enchantments?|battles?|spells?|(?:(?:non)?basic\s+)?lands?"),
]


def _header(words: str) -> re.Pattern:
    """Un titre de section : « Commandant », « // Créatures (28) », « [Réserve] : »…

    Le compte se place avant ou après. Aucune carte du catalogue ne porte un de
    ces mots pour nom entier.
    """
    count = r"\s*[:(\-–]?\s*\d{1,4}(?:\s*(?:cartes?|cards?))?\s*\)?"
    return re.compile(
        rf"^[\s/#*=_\-–—\[•]*(?:\d{{1,4}}\s+(?:{words})|(?:{words})(?:{count})?)[\s*=_\-–—\]:]*$",
        re.IGNORECASE,
    )


_ZONE_HEADERS: list[tuple[re.Pattern, Zone]] = [(_header(words), zone) for zone, words in _SECTIONS]

# ── Lignes de carte ──────────────────────────────────────────────────────────

_RE_CARD = re.compile(
    r"""
    ^\s*
    (?:[-–•·*]\s+)?                                   # puce d'une liste
    (?:                                               # quantité : 4, 4x, 4 x, 4×, x4, 4*
        (?P<qty>\d{1,4})(?:[xX×]\s*|\s+(?:[xX×]\s+)?)
      | [xX×]\s?(?P<qty_x>\d{1,4})\s+
      | (?P<qty_star>\d{1,4})\*\s*
    )?
    (?P<name>[^\[\]()\r\n]+?)
    # Édition entre () ou [], puis son numéro, dedans ou derrière. Sans édition,
    # un nombre final appartient au nom : « Pip-Boy 3000 ».
    (?:
        \s*[(\[]\s*(?P<set>[A-Za-z0-9]{2,8})\s*[:\-]?\s*(?P<num_in>[^\s()\[\]]+)?\s*[)\]]
        (?:\s+(?![xX×]\d+\s*$)(?P<num_out>\S{0,8}[\d★]\S{0,8}))?
    )?
    # Marqueur de commandant : en toutes lettres il lui faut ses astérisques,
    # sans quoi « Siege-Gang Commander » perdrait la fin de son nom.
    (?:\s+(?P<marker>\*(?:CMDR|COMMANDER|COMMANDANT|CMPN|COMPANION|COMPAGNON|PARTNER|BACKGROUND)\*|CMDR|CMPN))?
    # quantité derrière le nom : « Forêt x10 », ou colonne d'un tableur
    (?:(?:\s+[xX×]\s?|\t\s*)(?P<qty_after>\d{1,4}))?
    \s*$
    """,
    re.VERBOSE | re.IGNORECASE,
)

# « Forêt (10) » : aucune édition n'a un code fait de seuls chiffres.
_RE_QTY_PAREN = re.compile(r"^(?P<name>[^\[\]()\r\n]*[^\[\]()\r\n\s])\s*\(\s*(?P<qty>\d{1,4})\s*\)$")
_RE_STARTS_WITH_QTY = re.compile(r"^(?:[-–•·*]\s+)?(?:\d{1,4}\s*[xX×*]?\s|[xX×]\s?\d)")

# Un numéro de collection porte un chiffre, mais pas toujours en tête : The List
# écrit « C18-222 », les decks de championnat « bh4 », certaines variantes « 82† ».
_RE_COLLECTOR = re.compile(r"^\S{0,8}[\d★]\S{0,8}$")

# SB: préfixe (MTGO / XMage)
_RE_SB_PREFIX = re.compile(r"^SB:\s+", re.IGNORECASE)

# Annotations de type MTG en fin de ligne : [Sorcery], [Creature], [Commander{top}], etc.
_RE_TYPE_ANNOTATION = re.compile(
    r"\s*\[\s*(?:Creature|Instant|Sorcery|Enchantment|Artifact|Land|Planeswalker|Battle|Tribal"
    r"|Legendary\s+\w+.*?|Basic\s+Land.*?"
    r"|Commander(?:\{[^}]*\})?|Commandant(?:\{[^}]*\})?)\s*\]\s*$",
    re.IGNORECASE,
)
# Archidekt range chaque carte derrière son édition : « (cmm) 396 [Ramp] », et
# y ajoute ses étiquettes : « ^Have,#37d67a^ ».
_RE_CATEGORY = re.compile(r"(?<=[\w★)])\s+\[(?P<category>[^\[\]]+)\]\s*$")
_RE_LABEL = re.compile(r"\s*\^[^^]*\^\s*$")

# Annotations pipe-séparées en fin de ligne : |Commander|top|, |foil|, |top|", etc.
_RE_PIPE_ANNOTATION = re.compile(r'\s*\|[A-Za-z][^\r\n]*$')

_RE_COMMANDER_WORD = re.compile(r"\b(?:commander|commandant|cmdr)\b", re.IGNORECASE)

# Foil annotation *F* ou [FOIL] etc.
_RE_FOIL = re.compile(r"\*[Ff]\*|\[foil\]", re.IGNORECASE)
_RE_ETCHED = re.compile(r"\*[Ee]\*|\[etched\]", re.IGNORECASE)

_SPACES = re.compile(r"[^\S \t]")
_BLANKS = re.compile(r"[ \t]{2,}")
# Caractères sans dessin, et ceux de contrôle que la base de données refuse.
_INVISIBLE = re.compile("[\u200b\u200c\u200d\u2060\ufeff\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_line(line: str) -> str:
    """La ligne telle qu'on la lit à l'écran.

    Un fichier passé par macOS écrit « é » en deux caractères, et le français
    imprimé porte des espaces insécables : aucun nom de carte ne se retrouve
    sous ces formes. Une suite de blancs n'en vaut qu'un : dix mille espaces
    arrêtaient l'analyse sept secondes, et le site entier avec elle.
    """
    line = _INVISIBLE.sub("", _SPACES.sub(" ", unicodedata.normalize("NFC", line)))
    return _BLANKS.sub(lambda run: "\t" if "\t" in run.group() else " ", line)


def opening(text: str) -> str:
    """Le début du texte, en lignes courtes : assez pour en reconnaître le format.

    Les signatures se cherchaient dans tout le fichier, une fois par format.
    """
    return "\n".join(line[:2_000] for line in text.splitlines()[:MAX_LINES])


# ── Langue et état ───────────────────────────────────────────────────────────

_LANGUAGES = {
    "en": ("english", "anglais"), "fr": ("french", "francais"),
    "de": ("german", "deutsch", "allemand"), "es": ("spanish", "espanol", "espagnol", "sp"),
    "it": ("italian", "italiano", "italien"), "pt": ("portuguese", "portugais"),
    "ja": ("japanese", "japonais", "jp"), "ko": ("korean", "coreen", "kr"),
    "ru": ("russian", "russe"), "ph": ("phyrexian", "phyrexien"),
    "zhs": ("zh", "zh-cn", "zh-hans", "cs", "chinese", "chinois", "chinese (s)", "s-chinese",
            "chinese simplified", "simplified chinese", "chinois simplifie"),
    "zht": ("zh-tw", "zh-hant", "ct", "chinese (t)", "t-chinese",
            "chinese traditional", "traditional chinese", "chinois traditionnel"),
}
_LANGUAGE_CODES = {alias: code for code, aliases in _LANGUAGES.items() for alias in (code, *aliases)}


def clean_language(value: str | None) -> str | None:
    """Le code de langue du catalogue : « French », « Français » et « fr_FR » → « fr »."""
    key = BaseParser.normalize_name(value or "").lower().replace("_", "-")
    if not key:
        return None
    return _LANGUAGE_CODES.get(key) or _LANGUAGE_CODES.get(re.split(r"[- (]", key)[0], key[:8])


def clean_condition(value: str | None) -> str | None:
    """L'état tel qu'écrit, sauf Near Mint et Mint, que toutes les échelles notent NM.

    Les autres degrés ne se recouvrent pas d'une échelle à l'autre : les
    traduire changerait l'état d'un exemplaire que personne n'a regardé.
    """
    text = (value or "").strip()
    key = re.sub(r"[\s_\-]+", " ", text).lower()
    return "NM" if key in {"near mint", "nearmint", "mint", "nm"} else text[:40] or None


# ── Assemblage ───────────────────────────────────────────────────────────────

def _spaced(number: int) -> str:
    return f"{number:,}".replace(",", "\u202f")      # « 2 000 », comme partout à l'écran


class DeckBuilder:
    """Assemble la liste d'un parseur : bornes, comptes et zones au même endroit.

    Chaque format appliquait les siennes, et une ligne perdue n'était comptée
    nulle part.
    """

    def __init__(self, deck: CanonicalDeckImport) -> None:
        self.deck = deck
        self.zones: set[str] = set()

    def add(self, entry: CanonicalEntry) -> bool:
        """Ajoute une ligne. False si elle est écartée ou au-delà de la limite."""
        stats = self.deck.statistics
        if not entry.raw_name or len(entry.raw_name) > MAX_NAME:
            self.skip(f"Ligne {entry.line_number} écartée : pas de nom de carte.")
            return False
        if entry.quantity < 1:
            self.skip(f"Ligne {entry.line_number} écartée : aucun exemplaire ({entry.raw_name}).")
            return False
        if len(self.deck.entries) >= MAX_ENTRIES:
            stats.lines_truncated += 1
            return False
        if entry.quantity > MAX_QUANTITY:
            entry.quantity = MAX_QUANTITY
            entry.warnings.append(f"Quantité ramenée à {_spaced(MAX_QUANTITY)}, le maximum par ligne.")
        self.deck.entries.append(entry)
        self.zones.add(entry.zone.value)
        stats.cards_detected += 1
        stats.copies_detected += entry.quantity
        return True

    def skip(self, message: str) -> None:
        """Compte une ligne qui portait quelque chose, mais pas une carte."""
        self.deck.unread.append(message)
        self.deck.statistics.ignored_entries += 1

    def skip_line(self, number: int, line: str) -> None:
        self.skip(f"Ligne {number} non lue : « {line[:80]} »")

    def close(self) -> CanonicalDeckImport:
        """Termine la liste : zones, format, et ce que la limite a laissé dehors."""
        lost = self.deck.statistics.lines_truncated
        if lost:
            self.deck.errors.append(
                f"Liste trop longue : seules les {_spaced(MAX_ENTRIES)} premières lignes sont lues "
                f"({_spaced(lost)} de trop). Importez la suite dans une seconde liste.")
        elif not self.deck.entries and not self.deck.errors:
            self.deck.errors.append(
                "Aucune carte dans cette liste. Écrivez une carte par ligne : « 1 Anneau solaire ».")
        if Zone.COMMANDER.value in self.zones:
            self.deck.format = self.deck.format or "commander"
        self.deck.detected_zones = sorted(self.zones)
        return self.deck


class BaseParser(ABC):
    """Interface commune pour tous les parseurs."""

    source_name: str = "unknown"
    supported_extensions: list[str] = []
    supported_mime_types: list[str] = []

    @abstractmethod
    def can_parse(self, raw: str | bytes) -> int:
        """Retourne un score 0-100 indiquant la confiance de parsing."""
        ...

    @abstractmethod
    def parse(self, raw: str | bytes) -> CanonicalDeckImport:
        """Parse le contenu brut et retourne un modèle canonique."""
        ...

    # ── Utilitaires partagés ─────────────────────────────────────────────────

    @staticmethod
    def normalize_name(name: str) -> str:
        """Normalise un nom de carte : NFD, suppress diacritiques, strip."""
        nfd = unicodedata.normalize("NFD", name)
        return "".join(c for c in nfd if unicodedata.category(c) != "Mn").strip()

    @staticmethod
    def decode_bytes(raw: bytes) -> str:
        if raw.startswith(b"\xef\xbb\xbf"):
            return raw[3:].decode("utf-8", errors="replace")
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):      # « Texte Unicode » d'Excel
            return raw.decode("utf-16", errors="replace")
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode("cp1252", errors="replace")

    @staticmethod
    def split_lines(raw: str, stats) -> list[str]:
        """Les lignes du fichier, bornées ; celles qui dépassent sont comptées."""
        # `splitlines`, comme `opening` : un traitement de texte sépare parfois ses
        # lignes autrement que par un retour, et la liste n'en ferait plus qu'une.
        lines = raw.splitlines()
        stats.lines_received = len(lines)
        stats.lines_truncated += sum(1 for line in lines[MAX_LINES:] if line.strip())
        return lines[:MAX_LINES]

    @staticmethod
    def detect_zone_header(line: str) -> Zone | None:
        stripped = clean_line(line).strip()
        for pattern, zone in _ZONE_HEADERS:
            if pattern.match(stripped):
                return zone
        return None

    @staticmethod
    def parse_card_line(
        line: str,
        line_number: int,
        default_zone: Zone = Zone.MAINBOARD,
    ) -> dict | None:
        """
        Parse une ligne de carte au format texte générique.
        Retourne un dict avec les champs extraits, ou None si la ligne n'est pas une carte.
        """
        original = line
        line = clean_line(line)
        if len(line) > 1_000:                 # aucune carte n'est si longue
            return None
        # SB: préfixe
        is_sb = bool(_RE_SB_PREFIX.match(line))
        if is_sb:
            line = _RE_SB_PREFIX.sub("", line)
            default_zone = Zone.SIDEBOARD

        # Annotations foil / etched
        finish = None
        if _RE_ETCHED.search(line):
            finish = "etched"
        elif _RE_FOIL.search(line):
            finish = "foil"
        line = _RE_FOIL.sub("", _RE_ETCHED.sub("", line)).strip()

        # Annotations de fin de ligne. Le rangement d'Archidekt peut nommer une
        # zone, et celles entre crochets ou barres désigner le commandant.
        zone = default_zone
        line = _RE_LABEL.sub("", line)
        category = _RE_CATEGORY.search(line)
        if category and re.search(r"\([A-Za-z0-9]{2,8}\)", line):
            named = BaseParser.detect_zone_header(re.split(r"[{,]", category.group("category"))[0])
            zone = named or zone
            line = line[:category.start()].strip()
        for pattern in (_RE_TYPE_ANNOTATION, _RE_PIPE_ANNOTATION):
            annotation = pattern.search(line)
            if annotation and _RE_COMMANDER_WORD.search(annotation.group()):
                zone = Zone.COMMANDER
            line = pattern.sub("", line).strip()

        in_parens = _RE_QTY_PAREN.match(line)
        if in_parens and not _RE_STARTS_WITH_QTY.match(line):
            line = f"{in_parens.group('qty')} {in_parens.group('name')}"

        m = _RE_CARD.match(line)
        if not m:
            return None

        written = m.group("qty") or m.group("qty_x") or m.group("qty_star") or m.group("qty_after")
        # Retire les tirets de queue (format « Nom - SET - num »)
        raw_name = m.group("name").strip().rstrip(" -").strip()
        if not raw_name:
            return None

        set_code = (m.group("set") or "").upper() or None
        col_num = (m.group("num_in") or m.group("num_out") or "").strip() or None
        if set_code and set_code.isdigit():
            set_code = col_num = None
        # Refuse un numéro qui n'est pas plausible (ex. : un second mot du nom)
        if col_num and not _RE_COLLECTOR.match(col_num):
            col_num = None

        marker = (m.group("marker") or "").lower().strip("*")
        if marker in {"cmpn", "companion", "compagnon"}:
            zone = Zone.COMPANION
        elif marker:
            zone = Zone.COMMANDER

        return {
            "line_number": line_number,
            "raw_line": original.rstrip(),
            "quantity": int(written) if written else 1,
            "raw_name": raw_name,
            "set_code": set_code,
            "collector_number": col_num,
            "finish": finish,
            "zone": zone,
            "is_sb_prefixed": is_sb,
        }
