"""
Résolution des cartes après parsing, dans le catalogue Scryfall local.

L'indice le plus précis l'emporte : identifiant, puis édition et numéro, puis nom
et édition, puis nom seul, dans n'importe quelle langue. Deux indices qui se
contredisent ne sont jamais départagés en silence : la ligne garde la lecture la
plus probable, et propose l'autre.
"""

from __future__ import annotations

import logging
import re
import time
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy.exc import SQLAlchemyError

from .catalogue import Card, Catalogue, Printing, Reading, fold, merged
from .models import CanonicalDeckImport, CanonicalEntry, ResolutionStatus, Zone
from .review import DEDUCED_TAG, build_review

log = logging.getLogger(__name__)

TRAILING_BLOCK_TAG = "bloc_final"
# Posé par la page sur une ligne corrigée : son nom est celui d'une carte du
# catalogue, choisie par le lecteur. Rien d'autre sur la ligne ne le contredit.
CHOSEN_TAG = "choisie"

_MAX_COMMANDERS = 2
_DECK_SIZE = 100
# Noms introuvables pour lesquels chercher les cartes au nom le plus proche.
_MAX_SUGGESTED = 12


# ── Lecture d'une ligne ───────────────────────────────────────────────────────

@dataclass
class _Candidate:
    """Une carte que la ligne peut désigner, et l'indice qui la désigne."""

    card: Card
    reason: str
    printing: Printing | None = None


@dataclass
class _Line:
    """Une ligne en cours de résolution. Le premier candidat est celui qu'on retient."""

    entry: CanonicalEntry
    status: ResolutionStatus = ResolutionStatus.UNRESOLVED
    confidence: int = 0
    candidates: list[_Candidate] = field(default_factory=list)
    name_unknown: bool = False
    # Ce qui se contredit sur la ligne, dit au lecteur ; vide si tout s'accorde.
    conflict: str = ""


def resolve(deck: CanonicalDeckImport, catalogue: Catalogue | None = None) -> CanonicalDeckImport:
    """Identifie les cartes de la liste et en dresse le bilan. Modifie le deck en place."""
    if catalogue is None:
        from ..db.engine import SessionLocal

        with SessionLocal() as session:
            return resolve(deck, Catalogue(session))

    known = _Known(catalogue, deck.entries)
    lines = [_read(entry, known) for entry in deck.entries]
    _ask_scryfall(lines, catalogue)
    _find_editions(lines, catalogue)
    _close_command_zone(deck, catalogue)
    _infer_commanders(deck, catalogue)
    _suggest(deck.entries, catalogue)

    deck.review = build_review(deck)
    deck.statistics.exact_matches = deck.review["identified"]["lines"]
    deck.statistics.ambiguous_matches = deck.review["ambiguous"]["lines"]
    deck.statistics.unresolved_entries = deck.review["unrecognized"]["lines"]
    return deck


class _Known:
    """Tout ce que le catalogue dit des lignes d'une liste, lu avant d'en décider."""

    def __init__(self, catalogue: Catalogue, entries: list[CanonicalEntry]) -> None:
        self.by_scryfall = catalogue.by_scryfall(
            e.scryfall_id for e in entries if e.scryfall_id)
        self.by_cardmarket = catalogue.by_cardmarket(
            e.cardmarket_product_id for e in entries if e.cardmarket_product_id)
        codes = catalogue.set_codes()
        for entry in entries:
            _read_edition(entry, codes, identified=self.identified(entry) is not None)
        self.by_number = catalogue.by_number(
            (e.set_code.lower(), e.collector_number.lower())
            for e in entries if e.set_code and e.collector_number)
        self.readings = self._read_names(catalogue, entries)
        self.languages = self._spoken_languages(entries)

    @staticmethod
    def _read_names(catalogue: Catalogue, entries: list[CanonicalEntry]) -> dict[str, list[Reading]]:
        names = {name for e in entries if e.raw_name for name, _ in _spoken_names(e.raw_name)}
        readings = catalogue.named(names)
        if all(readings.get(e.raw_name) for e in entries if e.raw_name):
            return readings
        # Un nom manque : la liste est peut-être tapée sans accents. On relit
        # alors aussi ceux qu'on a trouvés en anglais — « Desolation » sans
        # accent est le nom français de Badlands.
        doubtful = [name for name in names
                    if all(reading.langs == {"en"} for reading in readings.get(name, []))]
        for name, loose in catalogue.loosely_named(doubtful).items():
            readings[name] = merged([*readings.get(name, []), *loose])
        return readings

    def _spoken_languages(self, entries: list[CanonicalEntry]) -> list[str]:
        """Les langues de la liste, la plus parlée d'abord ; à défaut le français.

        Seuls votent les noms qui ne désignent qu'une carte.
        """
        votes: dict[str, float] = defaultdict(float)
        for entry in entries:
            readings = self.readings.get(entry.raw_name) or []
            if len(readings) == 1:
                for lang in readings[0].langs:
                    votes[lang] += 1 / len(readings[0].langs)
        ranked = sorted(votes, key=lambda lang: (-votes[lang], lang != "fr", lang))
        return list(dict.fromkeys([*ranked, "fr", "en"]))

    def identified(self, entry: CanonicalEntry) -> Printing | None:
        """L'impression que désigne un identifiant du fichier."""
        found = self.by_scryfall.get(entry.scryfall_id or "")
        return found or _preferred(
            self.by_cardmarket.get(entry.cardmarket_product_id or 0, []), entry.language)

    def numbered(self, entry: CanonicalEntry, names: set[str]) -> Printing | None:
        """L'impression que désignent l'édition et le numéro.

        Le catalogue garde une ligne par langue : six lignes pour TDM 178 sont la
        même carte. Quand un numéro en porte plusieurs, le nom tranche.
        """
        if not entry.set_code or not entry.collector_number:
            return None
        printings = self.by_number.get((entry.set_code.lower(), entry.collector_number.lower()), [])
        if len({p.card.id for p in printings}) > 1:
            printings = [p for p in printings if p.card.name in names]
        return _preferred(printings, entry.language)

    def named(self, entry: CanonicalEntry) -> tuple[list[Reading], Zone | None]:
        """Les cartes que le nom désigne, la plus probable d'abord."""
        for name, zone in _spoken_names(entry.raw_name):
            readings = self.readings.get(name)
            if readings:
                return self._ranked(readings), zone
        return [], None

    def _ranked(self, readings: list[Reading]) -> list[Reading]:
        # « Désolation » écrit avec son accent n'est pas la carte Desolation.
        if any(r.exact and "en" not in r.langs for r in readings):
            readings = [r for r in readings if r.exact]
        spoken = set(self.languages)
        readings = [r for r in readings if r.langs & spoken] or readings
        order = {lang: place for place, lang in enumerate(self.languages)}
        return sorted(readings, key=lambda r: (
            min(order.get(lang, len(order)) for lang in r.langs),
            r.card.rank is None, r.card.rank or 0, r.card.name))


def _read(entry: CanonicalEntry, known: _Known) -> _Line:
    """Rassemble les indices d'une ligne et dit s'ils s'accordent."""
    readings, zone = known.named(entry) if entry.raw_name else ([], None)
    entry.zone = zone or entry.zone
    names = {reading.card.name for reading in readings}
    identified = known.identified(entry)
    printing = identified or known.numbered(entry, names)

    if CHOSEN_TAG in entry.tags:
        readings = [r for r in readings if r.card.name == entry.raw_name][:1] or readings[:1]
        if printing and readings and printing.card.name != readings[0].card.name:
            identified = printing = None
    by_name = [_Candidate(r.card, _name_reason(r, known.languages)) for r in readings[:3]]

    if printing is None:
        entry.scryfall_id = entry.cardmarket_product_id = None
        if len(by_name) > 1:
            shared = "en" not in readings[0].langs | readings[1].langs
            status = ResolutionStatus.PROBABLE_MATCH if shared else ResolutionStatus.AMBIGUOUS
            return _Line(entry, status, 45, by_name)
        if by_name:
            return _Line(entry, ResolutionStatus.EXACT_CARD_UNKNOWN_PRINTING,
                         50 if "en" in readings[0].langs else 60, by_name)
        return _Line(entry, name_unknown=bool(entry.raw_name))

    by_code = _Candidate(printing.card, "identifiant du fichier" if identified else
                         f"{printing.set_code.upper()} {printing.collector_number}", printing)
    if identified:
        exact = _Line(entry, ResolutionStatus.EXACT_IDENTIFIER, 100, [by_code])
    else:
        exact = _Line(entry, ResolutionStatus.EXACT_PRINTING, 95 if entry.raw_name else 85, [by_code])
    if (not entry.raw_name or printing.card.name in names
            or _names_match(entry.raw_name, printing.card.name, shortened=not by_name)):
        return exact
    if not by_name:
        if identified:
            return exact
        return _Line(entry, ResolutionStatus.AMBIGUOUS, 60, [by_code], name_unknown=True,
                     conflict=f"Nom non reconnu. {by_code.reason} désigne « {printing.card.name} ».")

    # Le nom dit une carte, le reste de la ligne une autre. Un identifiant sort
    # d'un logiciel ; un numéro tapé à la main se trompe plus souvent qu'un nom.
    subject = "L’identifiant du fichier" if identified else by_code.reason
    return _Line(entry, ResolutionStatus.AMBIGUOUS, 45,
                 [by_code, *by_name] if identified else [*by_name, by_code],
                 conflict=f"{subject} désigne « {printing.card.name} », pas la carte nommée.")


_RE_ROLE = re.compile(
    r"\s+(?P<role>commander|commandant|companion|compagnon|partner|background)$", re.IGNORECASE)
_RE_LAST_NUMBER = re.compile(r"\s+#?\d[\w★\-]*$")


def _spoken_names(raw_name: str) -> list[tuple[str, Zone | None]]:
    """Le nom écrit, puis ce qu'il en reste sans son dernier mot.

    « Krenko, Mob Boss Commander » désigne un commandant, quand « Siege-Gang
    Commander » est une carte : seul le catalogue tranche, et le nom entier passe
    d'abord. De même pour « Sol Ring 284 » et « Pip-Boy 3000 ».
    """
    names: list[tuple[str, Zone | None]] = [(raw_name, None)]
    role = _RE_ROLE.search(raw_name)
    if role:
        companion = role.group("role").lower().startswith("compa")
        names.append((raw_name[:role.start()].strip(),
                      Zone.COMPANION if companion else Zone.COMMANDER))
    elif number := _RE_LAST_NUMBER.search(raw_name):
        names.append((raw_name[:number.start()].strip(), None))
    return [(name, zone) for name, zone in names if name]


_LANGUAGE_NAMES = {
    "en": "nom anglais", "fr": "nom français", "de": "nom allemand", "es": "nom espagnol",
    "it": "nom italien", "pt": "nom portugais", "ja": "nom japonais", "ko": "nom coréen",
    "ru": "nom russe", "zhs": "nom chinois", "zht": "nom chinois",
}


def _name_reason(reading: Reading, languages: list[str]) -> str:
    lang = next((code for code in ("en", *languages) if code in reading.langs), min(reading.langs))
    return _LANGUAGE_NAMES.get(lang, "nom traduit")


# ── Édition ───────────────────────────────────────────────────────────────────

def _read_edition(entry: CanonicalEntry, codes: dict[str, str], *, identified: bool) -> None:
    """Rapporte l'édition écrite à son code du catalogue, ou l'écarte en le disant."""
    code = codes.get(fold(entry.set_code)) if entry.set_code else None
    if code:
        entry.set_code = code.upper()
    elif identified or not entry.set_code:
        # Un numéro sans édition ne désigne rien, et l'identifiant du fichier dit
        # l'impression mieux qu'un nom d'édition que chaque site écrit à sa façon.
        entry.set_code = entry.collector_number = None
    else:
        _drop_edition(entry, f"Édition « {entry.set_code} » inconnue : elle reste à préciser.")


def _drop_edition(entry: CanonicalEntry, why: str) -> None:
    entry.set_code = entry.collector_number = None
    entry.scryfall_id = entry.cardmarket_product_id = None
    entry.edition_rejected = True
    entry.warnings.append(why)
    if entry.review_state == "identified":
        entry.resolution_status = ResolutionStatus.EXACT_CARD_UNKNOWN_PRINTING


def _preferred(printings: list[Printing], language: str | None) -> Printing | None:
    """L'impression à retenir : dans la langue de la ligne, sinon en anglais, et
    l'ordinaire avant ses variantes — les premiers numéros d'une édition."""
    def rank(p: Printing) -> tuple:
        digits = re.match(r"\d+", p.collector_number or "")
        return (p.digital, p.lang != language, p.lang != "en", p.promo,
                int(digits.group()) if digits else 10**6, p.collector_number or "", p.id)
    return min(printings, key=rank, default=None)


def _find_editions(lines: list[_Line], catalogue: Catalogue) -> None:
    """Cherche l'édition nommée de chaque candidat, puis écrit le résultat des lignes."""
    waiting = [(line.entry, c) for line in lines for c in line.candidates
               if c.printing is None and line.entry.set_code]
    found = catalogue.in_sets((c.card.id, entry.set_code.lower()) for entry, c in waiting)
    for entry, candidate in waiting:
        candidate.printing = _preferred(
            found.get((candidate.card.id, entry.set_code.lower()), []), entry.language)

    on_paper = catalogue.on_paper(
        c.card.id for line in lines for c in line.candidates if c.printing and c.printing.digital)
    for line in lines:
        _apply(line, on_paper)


def _apply(line: _Line, on_paper: set[int]) -> None:
    """Écrit sur l'entrée la carte retenue, son édition et ce qui reste à choisir."""
    entry = line.entry
    entry.resolution_status = line.status
    entry.confidence = line.confidence
    if line.conflict:
        entry.warnings.append(line.conflict)
    if not line.candidates:
        entry.scryfall_id = entry.oracle_id = None
        return

    named_edition = entry.set_code
    digital = [c for c in line.candidates if c.printing and c.printing.digital]
    paper = [c for c in line.candidates if c not in digital or c.card.id in on_paper]
    if not paper:
        entry.canonical_name = line.candidates[0].card.name
        entry.resolution_status = ResolutionStatus.UNSUPPORTED_DIGITAL_CARD
        _drop_edition(entry, "Cette carte n’existe qu’en version numérique.")
        return
    for candidate in digital:
        candidate.printing = None

    # Un nom partagé cesse de l'être si une seule de ces cartes figure dans
    # l'édition citée.
    in_edition = [c for c in paper if c.printing]
    if len(paper) > 1 and len(in_edition) == 1 and not line.conflict:
        paper = in_edition
        entry.resolution_status = ResolutionStatus.EXACT_CARD_UNKNOWN_PRINTING

    chosen = paper[0]
    entry.canonical_name = chosen.card.name
    entry.oracle_id = chosen.card.oracle_id
    if entry.review_state == "ambiguous":
        entry.alternatives = [_option(candidate) for candidate in paper]
    if chosen.printing:
        written = entry.collector_number
        _write_printing(entry, chosen.printing)
        if written and written.lower() != entry.collector_number.lower() and len(paper) == 1:
            entry.warnings.append(f"Numéro {written} absent de {entry.set_code} : "
                                  f"numéro {entry.collector_number} retenu.")
        if entry.resolution_status == ResolutionStatus.EXACT_CARD_UNKNOWN_PRINTING:
            entry.confidence = 70
    elif chosen in digital:
        _drop_edition(entry, "Édition numérique : la carte est gardée, son édition papier "
                             "reste à préciser.")
    elif named_edition and len(paper) == 1:
        _drop_edition(entry, f"Cette carte n’existe pas dans l’édition {named_edition} : "
                             "son édition reste à préciser.")
    elif named_edition:
        entry.set_code = entry.collector_number = None
        entry.edition_rejected = True


def _write_printing(entry: CanonicalEntry, printing: Printing) -> None:
    entry.scryfall_id = printing.scryfall_id
    entry.set_code = printing.set_code.upper()
    entry.collector_number = printing.collector_number
    entry.cardmarket_product_id = printing.cardmarket_id


def _option(candidate: _Candidate) -> dict:
    """Une carte possible, avec tout ce qu'il faut à la page pour la retenir."""
    printing = candidate.printing
    return {
        "name": candidate.card.name,
        "oracle_id": candidate.card.oracle_id,
        "reason": candidate.reason,
        "scryfall_id": printing.scryfall_id if printing else None,
        "set_code": printing.set_code.upper() if printing else None,
        "collector_number": printing.collector_number if printing else None,
    }


# ── Noms d'illustration (Scryfall) ────────────────────────────────────────────

_SCRYFALL_NAMED = "https://api.scryfall.com/cards/named"
_SCRYFALL_TIMEOUT = 4.0
# Un fichier truffé de lignes fantaisistes ne doit pas tenir l'import une minute.
_SCRYFALL_BUDGET = 25
_SCRYFALL_SECONDS = 8.0


def _ask_scryfall(lines: list[_Line], catalogue: Catalogue) -> None:
    """Dernier recours pour un nom absent du catalogue : un nom d'illustration.

    Les séries à thème (Dracula de Crimson Vow, Godzilla d'Ikoria, Secret
    Lair…) impriment des cartes sous un autre nom, que les deckbuilders
    exportent tel quel. Le catalogue ne garde pas ces noms ; Scryfall, si.
    """
    import httpx

    deadline = time.monotonic() + _SCRYFALL_SECONDS
    unknown = [line for line in lines if line.name_unknown and _may_be_a_name(line.entry.raw_name)]
    for line in unknown[:_SCRYFALL_BUDGET]:
        if time.monotonic() > deadline:
            return
        try:
            payload = _fetch_scryfall_named(line.entry.raw_name)
        except httpx.HTTPError as exc:
            # Le réseau fait défaut : les noms suivants n'auraient pas plus de chance.
            log.info("Scryfall injoignable : %s", exc)
            return
        if payload and _flavor_match(payload, line.entry.raw_name):
            _read_flavor_name(line, payload, catalogue)


def _may_be_a_name(raw_name: str) -> bool:
    """Seul part vers Scryfall ce qui ressemble à un nom de carte."""
    return (len(raw_name) <= 150 and bool(re.search(r"[^\W\d_]{2}", raw_name))
            and not re.search(r"@|://|\d{6}", raw_name))


def _read_flavor_name(line: _Line, payload: dict, catalogue: Catalogue) -> None:
    """Retient la carte que Scryfall nomme, si elle figure dans le catalogue."""
    faces = payload.get("card_faces") or [{}]
    card = catalogue.by_oracle(payload.get("oracle_id") or faces[0].get("oracle_id"))
    if card is None:
        return
    entry = line.entry
    if line.candidates and line.candidates[0].card.name == card.name:
        # Le numéro désignait déjà cette carte : le nom ne faisait pas exception.
        line.status, line.confidence, line.conflict = ResolutionStatus.EXACT_PRINTING, 95, ""
        return
    # L'impression qui porte ce nom est celle que possède celui qui la cite ainsi.
    printing = None if entry.set_code else catalogue.by_scryfall([payload.get("id") or ""]).get(
        payload.get("id"))
    line.candidates = [_Candidate(card, "nom d’illustration", printing), *line.candidates]
    if len(line.candidates) > 1:
        line.status, line.confidence = ResolutionStatus.AMBIGUOUS, 45
    elif printing:
        line.status, line.confidence = ResolutionStatus.EXACT_PRINTING, 80
    else:
        line.status, line.confidence = ResolutionStatus.EXACT_CARD_UNKNOWN_PRINTING, 60


def _flavor_match(payload: dict, raw_name: str) -> bool:
    """Le nom cité désigne-t-il bien la carte renvoyée par Scryfall ?

    La recherche approchée de Scryfall renvoie toujours quelque chose : on ne
    retient la réponse que si le nom cité est, à la casse et aux accents près,
    le nom réel de la carte, l'une de ses faces, ou l'un de ses noms
    d'illustration (« Dracula, Blood Immortal » pour Falkenrath Forebear).
    """
    wanted = fold(raw_name)
    faces = payload.get("card_faces") or []
    names = [payload.get("name"), payload.get("flavor_name")]
    names += [f.get("name") for f in faces] + [f.get("flavor_name") for f in faces]
    return any(n and fold(n) == wanted for n in names)


def _fetch_scryfall_named(raw_name: str) -> dict | None:
    """Interroge Scryfall sur un nom ; None s'il ne connaît rien d'approchant."""
    import httpx

    resp = httpx.get(
        _SCRYFALL_NAMED,
        params={"fuzzy": raw_name},
        headers={"Accept": "application/json", "User-Agent": "ManaMind"},
        timeout=_SCRYFALL_TIMEOUT,
    )
    return resp.json() if resp.status_code == 200 else None


# ── Cartes au nom proche ──────────────────────────────────────────────────────

def _suggest(entries: Iterable[CanonicalEntry], catalogue: Catalogue) -> None:
    """Propose, pour les noms introuvables, les cartes au nom le plus proche.

    Rien n'est choisi à la place du lecteur : la ligne reste non reconnue.
    """
    lost = [e for e in entries if e.resolution_status == ResolutionStatus.UNRESOLVED
            and _may_be_a_name(e.raw_name)][:_MAX_SUGGESTED]
    try:
        nearest = catalogue.similar(e.raw_name for e in lost)
    except SQLAlchemyError as exc:
        # Un confort : sans lui, la recherche par nom reste ouverte sur la ligne.
        log.warning("Suggestions indisponibles : %s", exc)
        return
    for entry in lost:
        entry.alternatives = [
            _option(_Candidate(card, "nom proche" if fold(shown) == fold(card.name)
                               else f"« {shown} »"))
            for card, shown in nearest.get(entry.raw_name, [])]


# ── Commandants ───────────────────────────────────────────────────────────────

# Ce que porte une carte qui partage la zone de commandement.
_RE_PAIRS = re.compile(
    r"\b(?:partner|friends forever|choose a background|doctor['’]s companion)\b", re.IGNORECASE)


def _may_pair(type_line: str, oracle_text: str) -> bool:
    return ("Background" in type_line or "Time Lord Doctor" in type_line
            or bool(_RE_PAIRS.search(oracle_text)))


def _close_command_zone(deck: CanonicalDeckImport, catalogue: Catalogue) -> None:
    """Rend au deck principal ce qui suit le commandant sans en être un.

    Beaucoup de listes écrivent « Commandant » puis enchaînent le deck, sans ligne
    vide ni second titre : cent cartes passaient pour des commandants. La première
    le reste, la deuxième aussi si les deux peuvent commander ensemble.
    """
    zone = [e for e in deck.entries if e.zone == Zone.COMMANDER]
    if len(zone) <= _MAX_COMMANDERS:
        return
    cards = catalogue.leaders(str(e.oracle_id) for e in zone[:_MAX_COMMANDERS] if e.oracle_id)
    paired = all(_may_pair(*cards.get(str(e.oracle_id), ("", ""))) for e in zone[:_MAX_COMMANDERS])
    kept = zone[:_MAX_COMMANDERS if paired else 1]
    for entry in zone[len(kept):]:
        entry.zone = Zone.MAINBOARD
    deck.detected_zones = sorted({e.zone.value for e in deck.entries})
    names = " et ".join(e.canonical_name or e.raw_name for e in kept)
    deck.warnings.append(
        f"{len(zone)} lignes se suivent sous « Commandant ». {names} y reste{'nt' if paired else ''}, "
        "les autres rejoignent le deck principal.")


def _commander_candidates(entries: list[CanonicalEntry]) -> list[CanonicalEntry]:
    """Repère les lignes que l'export place à part sans les étiqueter.

    Moxfield ne marque pas les commandants dans ses exports texte, mais les
    isole : en fin de liste après une ligne vide (export MTGO, texte simple),
    ou en tête devant une liste par ailleurs alphabétique (export avec
    éditions). Retourne ces lignes, ou une liste vide si rien ne se détache.
    """
    trailing = [e for e in entries if TRAILING_BLOCK_TAG in e.tags]
    if 0 < len(trailing) <= _MAX_COMMANDERS and len(trailing) < len(entries):
        return trailing

    def _sorted(block: list[CanonicalEntry]) -> bool:
        keys = [fold(e.raw_name) for e in block]
        return keys == sorted(keys)

    if len(entries) < 10 or _sorted(entries):
        return []
    for k in range(1, _MAX_COMMANDERS + 1):
        if _sorted(entries[k:]):
            return entries[:k]
    return []


def _can_lead(type_line: str, oracle_text: str) -> bool:
    """Une carte peut-elle occuper la zone de commandement ?"""
    t = type_line.split("//")[0]
    return (
        ("Legendary" in t and "Creature" in t)
        or "Background" in t
        or "can be your commander" in oracle_text
    )


def _infer_commanders(deck: CanonicalDeckImport, catalogue: Catalogue) -> None:
    """Range en zone commandant les cartes que la liste isole sans le dire.

    Ne fait rien si une zone commandant existe déjà, ou si une des cartes
    isolées ne peut pas être commandant : mieux vaut ne rien déduire que
    d'analyser un deck sous un faux commandant.
    """
    if any(e.zone == Zone.COMMANDER for e in deck.entries):
        return
    main = [e for e in deck.entries if e.zone == Zone.MAINBOARD]
    side = [e for e in deck.entries if e.zone == Zone.SIDEBOARD]
    candidates = _commander_candidates(main)
    # Magic Online, XMage et Cockatrice n'ont pas de zone de commandement : la
    # réserve en tient lieu, et complète les cent cartes du deck.
    if 0 < len(side) <= _MAX_COMMANDERS and sum(e.quantity for e in main + side) == _DECK_SIZE:
        candidates = side
    if not candidates or any(e.quantity != 1 or not e.oracle_id for e in candidates):
        return

    cards = catalogue.leaders(str(e.oracle_id) for e in candidates)
    if not all(_can_lead(*cards.get(str(e.oracle_id), ("", ""))) for e in candidates):
        return

    for e in candidates:
        e.zone = Zone.COMMANDER
        e.tags.append(DEDUCED_TAG)
    deck.format = "commander"
    deck.detected_zones = sorted({e.zone.value for e in deck.entries})


def _normalize_split(name: str) -> str:
    """La face avant d'un nom, normalisée.

    Moxfield écrit « Bloomvine Regent / Claim Territory » avec une seule
    barre, Scryfall « Fire // Ice » avec deux : les deux formes sont admises.
    """
    return fold(re.split(r"\s+/{1,2}\s+|//", name)[0])


def _names_match(provided: str, canonical: str, *, shortened: bool) -> bool:
    """Deux noms se correspondent. `shortened` : l'un peut n'être que le début de l'autre.

    À n'admettre que d'un nom inconnu : « Forest » n'est pas « Forest Bear » écrit
    trop court, et des milliers de noms en commencent ainsi un autre.
    """
    p = _normalize_split(provided)
    c = _normalize_split(canonical)
    return p == c or (shortened and bool(p) and (p.startswith(c) or c.startswith(p)))
