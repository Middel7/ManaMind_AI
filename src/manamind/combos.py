"""Combos à deux cartes : la base tirée de Commander Spellbook, et ceux d'un deck.

Les règles du 14 décembre 2026 écartent les combos à deux cartes des brackets 1
à 3. Commander Spellbook, une base tenue par la communauté, publie les siens
dans un fichier réutilisable à deux conditions : citer la source, avec un lien,
partout où ses données s'affichent, et ne pas les vendre. Ce fichier est lu
depuis l'administration (`python -m manamind.combos`) et gardé en base :
afficher un deck n'appelle aucun service, et n'envoie de liste à personne.

Seuls sont gardés les combos de deux cartes nommées. Un combo qui demande en
plus « une créature qui… » n'en est pas un : rien, dans une liste, ne dit quelle
carte y tiendrait ce rôle.

Tous ne pèsent pas autant :

- un combo **détecté** mène à une victoire, à une boucle ou à un verrou, sans
  rien demander qu'une partie ordinaire n'apporte. Il fixe un plancher de
  bracket ;
- un combo **potentiel** demande autre chose — une troisième carte, une
  situation particulière, un commandant que le deck n'a pas — ou produit un
  avantage qui ne conclut pas. Il se signale, sans peser sur le bracket.

Une condition que le classement ne reconnaît pas rend le combo potentiel : dans
le doute, le bracket n'est pas relevé.
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import tempfile
import zlib
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import NamedTuple, TextIO

from sqlalchemy import text

from manamind.commanders import is_commander
from manamind.db.engine import SessionLocal
from manamind.disponibilite import nom_sql

EXPORT_URL = "https://json.commanderspellbook.com/variants.json.gz"
COMBO_URL = "https://commanderspellbook.com/combo/{id}/"
USER_AGENT = "ManaMind"

# En dessous, l'export est tronqué ou a changé de forme : mieux vaut garder la
# base précédente. Il en donne près de quatre mille au 30 décembre 2026.
MIN_COMBOS = 2_000


class SyncError(Exception):
    """La base des combos n'a pas été mise à jour ; le message dit pourquoi."""


# ── Lecture de l'export ──────────────────────────────────────────────────────

_BLOCK = 1 << 20
# Aucune variante n'approche cette taille : au-delà, le fichier n'est pas celui
# que l'on croit, et l'accumuler remplirait la mémoire.
_MAX_ELEMENT = 32 * _BLOCK
_BETWEEN = re.compile(r"[\s,]*")
_VARIANTS = re.compile(r'"variants"\s*:\s*\[')
_HEADER = re.compile(r'"(timestamp|version)"\s*:\s*"([^"]*)"')


def read_export(stream: TextIO) -> tuple[dict[str, str], Iterator[dict]]:
    """L'en-tête de l'export (`timestamp`, `version`), puis ses variantes une à une.

    Décompressé, l'export dépasse 800 Mo : le charger d'un bloc demanderait
    plusieurs gigaoctets de mémoire.
    """
    buffer = ""
    while not (start := _VARIANTS.search(buffer)):
        block = stream.read(_BLOCK)
        if not block or len(buffer) > _MAX_ELEMENT:
            raise ValueError("liste des variantes introuvable")
        buffer += block
    return dict(_HEADER.findall(buffer[:start.start()])), _elements(stream, buffer[start.end():])


def _elements(stream: TextIO, buffer: str) -> Iterator[dict]:
    """Les éléments d'un tableau JSON dont le crochet est déjà ouvert."""
    decoder = json.JSONDecoder()
    position = 0
    while True:
        position = _BETWEEN.match(buffer, position).end()
        if buffer.startswith("]", position):
            return
        try:
            element, position = decoder.raw_decode(buffer, position)
        except ValueError:
            block = stream.read(_BLOCK)
            if not block or len(buffer) - position > _MAX_ELEMENT:
                raise ValueError("variante incomplète") from None
            buffer, position = buffer[position:] + block, 0
        else:
            yield element


# ── Classement d'une variante ────────────────────────────────────────────────

# Approach of the Second Sun gagne seule, à son second lancement : l'autre carte
# de ces combos ne fait que la ramener en main. Les garder classerait au bracket
# 4 tout deck qui la joue avec un tuteur.
EXCLUDED = frozenset({"Approach of the Second Sun"})


def _any(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(f"(?:{pattern})" for pattern in patterns), re.I)


# « @ » tient la place du nom de l'une des deux cartes.
#
# Conditions que les deux cartes remplissent entre elles.
_SELF = _any(
    r"@ (?:is )?attached to @", r"attached to @",
    r"@ (?:is )?(?:enchanting|equipped to|equipping) @",
    r"@ is (?:enchanted|equipped) (?:by|with) @",
    r"@ (?:does not|doesn't) have summoning sickness",
    r"@ and @ (?:do not|don't) have summoning sickness",
    r"(?:without|not having) summoning sickness",
    r"(?:@ is )?paired with @", r"@ is a copy of @", r"as a copy of @",
    r"any (?:color|creature type|card type) (?:is )?chosen (?:with|for|by) @",
    r'with "[^"]+" chosen', r"exiled (?:by|with) @", r"on top of @",
    r"(?:is )?(?:un)?tapped", r"(?:is )?face down", r"imprinted (?:on|by|with) @",
    r"on the battlefield",
)
# Conditions que n'importe quelle partie de Commander apporte d'elle-même.
_COMMON = _any(
    r"you have a way to gain (?:at least )?(?:1 |one )?life",
    r"you have a way to draw (?:a|at least one) card",
    r"you have a way to (?:make (?:an|each) opponent lose (?:at least 1 )?life"
    r"|deal damage to an opponent)",
    r"you control (?:at least one|a|an additional|another|at least one additional)"
    r" (?:other )?creature",
    r"you have enough mana to cast @(?: and @)?",
    r"you control (?:up to |at least )?\w+ lands that can tap (?:to produce|for) [^.]*",
    r"(?:lands you control|you control lands that) can tap to produce [^.]*",
    r"you control at least \w+ mana-producing lands, \w+ of which can produce [^.]*",
    r"@ (?:is )?attached to a basic land you control",
    r"your library (?:is greater than|has more cards than) [^.]*life total",
    r"each opponent has a life total that is less than or equal to their library size",
    r"your life total is at least [1-9]",
    r"you have at least (?:two|three) opponents",
    r"you have (?:a|at least one) card in hand",
)
# La source range ces conditions parmi celles qui « ne demandent en général
# aucune carte particulière ». Wizards a pourtant précisé, le 15 décembre 2026,
# qu'un combo qui attend quatre ou cinq créatures n'en est plus un à deux cartes.
_CROWD = _any(
    r"you control (?:at least )?(?:four|five|six|seven|eight)(?: or more)? (?:creatures|ninjas)",
    r".* spirits you control is at least eight",
    r"you control creatures that can deal at least \d+ combat damage .*",
    r"your starting deck had \d+ or more cards in it",
)

_STATES = ("battlefieldCardState", "exileCardState", "graveyardCardState", "libraryCardState")
# Là où une carte doit déjà se trouver : la source le note à part, sans l'écrire
# parmi ses conditions. La main, le champ de bataille et la zone de commandement
# n'en sont pas : une partie ordinaire y mène.
_AWAY = {"G": "in your graveyard", "E": "in exile", "L": "in your library"}
_ALREADY_EXILED = re.compile(r"\bexiled (?:by|with)\b|\bin exile\b")
_COUNTERS = re.compile(
    r"(?:@ (?:has|with|on the battlefield with) )?(?:with )?(?:at least )?"
    r"(?:a|one|two|three) (\+1/\+1|loyalty)"
    r" counters? on it", re.I)
# Dans le texte d'une carte : elle arrive d'elle-même avec des marqueurs.
_ENTERS_WITH_COUNTERS = r"enters?( the battlefield)? with [^.]*\+1/\+1 counters? on it"

_ENDLESS = re.compile(r"(?:near-)?infinit", re.I)
_LOCK = re.compile(r"\block\b", re.I)
# « You can't lose the game » n'est pas une fin de partie : c'est un verrou.
_END = re.compile(r"(?!you (?:can't|are unable)).*\b(?:wins?|loses?|draw) the game"
                  r"|exile .*library$", re.I)


class _Phrase(NamedTuple):
    """Une phrase de la source, avec et sans les noms des deux cartes."""

    text: str                      # « Helm of the Host attached to Godo »
    masked: str                    # « @ attached to @ »
    cards: tuple[str | None, ...]  # les cartes nommées ; None si le nom vaut pour les deux


def _short_names(name: str) -> set[str]:
    """Les formes sous lesquelles un texte cite une carte : « Godo, Bandit Warlord », « Godo »."""
    names = set()
    for face in name.split(" // "):
        head = face.split(",")[0]
        names |= {face, head}
        names |= {face.split(link)[0] for link in (" the ", " of ", " and ") if link in face}
        words = head.split(" ")
        if len(words) > 1:
            names |= {word for word in (words[0], words[-1]) if len(word) > 3}
    return names


def _phrases(source: str, names: Iterable[str]) -> Iterator[_Phrase]:
    """Les phrases d'un texte de la source, sans leur point final."""
    owners: dict[str, str | None] = {}
    for name in names:
        for short in _short_names(name):
            owners[short] = None if short in owners else name
    longest_first = sorted(owners, key=len, reverse=True)
    pattern = re.compile(rf"(?<!\w)(?:{'|'.join(map(re.escape, longest_first))})(?!\w)")

    # Les noms sont masqués avant la découpe : « Mr. Orfeo » porte un point.
    quoted = iter(pattern.findall(source))
    for line in pattern.sub("@", source).split("\n"):
        # La source oublie parfois l'espace entre deux phrases.
        for part in re.split(r"(?<=\.)\s*(?=[A-Z@\[])", line):
            masked = part.strip().rstrip(".").strip()
            if not masked:
                continue
            start, *rest = masked.split("@")
            words = [next(quoted) for _ in rest]
            spelled = start + "".join(map("".join, zip(words, rest, strict=True)))
            yield _Phrase(spelled, masked, tuple(owners[word] for word in words))


def _names(variant: dict) -> list[str]:
    return [use["card"]["name"] for use in variant["uses"]]


def eligible(variant: dict) -> bool:
    """Deux cartes précises, légales en Commander, et rien d'autre."""
    return (variant["status"] == "OK" and not variant["spoiler"]
            and variant["legalities"]["commander"] and not variant["requires"]
            and len(variant["uses"]) == 2
            and all(use["quantity"] == 1 for use in variant["uses"])
            and EXCLUDED.isdisjoint(_names(variant)))


def nature(variant: dict) -> str:
    """Ce que le combo produit, d'après les résultats que la source lui donne.

    Les règles visent les combos « that create a loop, lock, or win ». `S`
    marque, dans la source, un résultat qui suffit seul ; les autres ne font
    qu'accompagner. La destruction de terrains passe avant tout : le bracket 4
    l'interdit aussi.
    """
    produced = [(p["feature"]["name"], p["feature"]["status"]) for p in variant["produces"]]
    decisive = [name for name, status in produced if status == "S"]
    if any("mass land denial" in name.lower() for name, _ in produced):
        return "land_denial"
    if any(_END.match(name) for name in decisive):
        return "win"
    if any(_ENDLESS.match(name) for name in decisive):
        return "loop"
    if any(_LOCK.search(name) for name, _ in produced):
        return "lock"
    if any(_ENDLESS.match(name) for name, _ in produced):
        return "loop"
    return "other"


def conditions(variant: dict, self_counters: frozenset[str] | set[str] = frozenset()) -> str:
    """Ce que le combo demande en plus de ses deux cartes.

    `none` : rien ; `self` : ce que les deux cartes règlent entre elles ;
    `common` : ce que toute partie apporte ; `external` : autre chose.
    `self_counters` porte les cartes qui arrivent avec leurs marqueurs +1/+1.
    """
    names = _names(variant)
    states = [use[state] for use in variant["uses"] for state in _STATES]
    level = "none"
    for source in (variant["notablePrerequisites"], *states):
        for phrase in _phrases(source or "", names):
            if (_SELF.fullmatch(phrase.masked)
                    or _own_counters(phrase.masked, variant, self_counters)):
                level = "self" if level == "none" else level
            elif _COMMON.fullmatch(phrase.masked):
                level = "common"
            else:
                return "external"

    easy = list(_phrases(variant["easyPrerequisites"] or "", names))
    if any(_CROWD.fullmatch(phrase.masked) for phrase in easy):
        return "external"
    return "common" if easy else level


def _own_counters(masked: str, variant: dict, self_counters: Iterable[str]) -> bool:
    found = _COUNTERS.fullmatch(masked)
    if not found:
        return False
    if found[1].lower() == "loyalty":
        return any("Planeswalker" in (use["card"]["typeLine"] or "") for use in variant["uses"])
    return any(use["card"]["oracleId"] in self_counters for use in variant["uses"])


def _places(variant: dict, said: Iterable[str]) -> list[str]:
    """Les cartes qui ne partent ni de la main, ni du jeu : « Worldgorger Dragon in your graveyard ».

    Rien pour un exil que l'une des phrases `said` donne déjà, avec la carte qui le cause.
    """
    exiled = any(map(_ALREADY_EXILED.search, said))
    places = [(use["card"]["name"].split(" // ")[0], use["zoneLocations"])
              for use in variant["uses"]]
    return [f"{name} {_AWAY[zones[0]]}" for name, zones in places
            if len(zones) == 1 and zones[0] in _AWAY and not (zones[0] == "E" and exiled)]


def combo_row(variant: dict, self_counters: Iterable[str] = frozenset()) -> dict | None:
    """La ligne de `two_card_combos` d'une variante, ou None si elle n'a pas à y être.

    Un effet qui n'est ni une victoire, ni une boucle, ni un verrou ne se garde
    que s'il se suffit : le reste n'apprendrait rien au joueur.
    """
    if not eligible(variant):
        return None
    kind = nature(variant)
    results = [{"name": p["feature"]["name"], "status": p["feature"]["status"]}
               for p in variant["produces"]]
    if kind == "other" and not any(r["status"] == "S" for r in results):
        return None

    names = _names(variant)
    needed = [phrase.text for phrase in _phrases(variant["notablePrerequisites"] or "", names)]
    # L'état d'une carte s'écrit sans la nommer : « without summoning sickness ».
    needed += [f"{use['card']['name'].split(' // ')[0]} {phrase.text}"
               for use in variant["uses"] for state in _STATES
               for phrase in _phrases(use[state] or "", names)]
    easy = [phrase.text for phrase in _phrases(variant["easyPrerequisites"] or "", names)]
    needed += _places(variant, [*needed, *easy])
    prerequisites = [{"text": sentence, "easy": False} for sentence in needed]
    prerequisites += [{"text": sentence, "easy": True} for sentence in easy]

    first, second = (use["card"]["oracleId"] for use in variant["uses"])
    return {
        "id": variant["id"], "oracle_a": first, "oracle_b": second,
        "commander_oracle": next((use["card"]["oracleId"] for use in variant["uses"]
                                  if use["mustBeCommander"]), None),
        "nature": kind, "conditions": conditions(variant, self_counters),
        "prerequisites": prerequisites, "results": results,
        "mana_needed": (variant["manaNeeded"] or "").strip(),
    }


# ── Synchronisation ──────────────────────────────────────────────────────────

def _download(path: Path, etag: str | None) -> str | None:
    """Écrit l'export dans `path` et rend sa marque ; None s'il est inchangé."""
    import httpx

    headers = {"User-Agent": USER_AGENT}
    if etag:
        headers["If-None-Match"] = etag
    try:
        with httpx.stream("GET", EXPORT_URL, headers=headers, timeout=60,
                          follow_redirects=True) as response:
            if response.status_code == httpx.codes.NOT_MODIFIED:
                return None
            response.raise_for_status()
            with path.open("wb") as file:
                # Tels quels : décompressés, ces octets seraient vingt fois plus.
                for block in response.iter_raw():
                    file.write(block)
            return response.headers.get("etag", "")
    except httpx.HTTPStatusError as exc:
        raise SyncError("Commander Spellbook a répondu par une erreur "
                        f"{exc.response.status_code}.") from exc
    except httpx.HTTPError as exc:
        raise SyncError(f"Commander Spellbook est injoignable ({type(exc).__name__}).") from exc


def _read_combos(path: Path, self_counters: set[str]) -> tuple[dict[str, str], list[dict]]:
    try:
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            header, variants = read_export(stream)
            rows = [row for variant in variants if (row := combo_row(variant, self_counters))]
            if not all(row["id"] and row["oracle_a"] and row["oracle_b"] for row in rows):
                raise ValueError("combo sans identifiant")
    except (OSError, EOFError, zlib.error, ValueError, LookupError, TypeError,
            AttributeError) as exc:
        raise SyncError("l'export reçu est incomplet, ou sa forme a changé "
                        f"({type(exc).__name__}).") from exc
    return header, rows


def check_size(count: int, previous: int) -> None:
    """Refuse un export bien plus court que la base qu'il remplacerait."""
    if count < MIN_COMBOS or count < previous / 2:
        raise SyncError(f"l'export ne donne que {count} combos, contre {previous} en base.")


def refresh(*, force: bool = False, log: Callable[[str], None] = print) -> dict:
    """Relit l'export si la source l'a changé, et remplace la base des combos.

    Rien n'est effacé avant que le nouvel export soit lu en entier et jugé
    complet ; le remplacement tient ensuite dans une seule transaction.
    """
    with SessionLocal() as session:
        previous = session.execute(text(
            "SELECT etag, combo_count FROM combo_sync")).one_or_none()
        self_counters = set(session.scalars(text(
            "SELECT oracle_id FROM scryfall_cards WHERE oracle_text ~* :pattern"
        ), {"pattern": _ENTERS_WITH_COUNTERS}))
    if not self_counters:
        raise SyncError("le catalogue des cartes est vide : recommencez une fois qu'il est rempli.")
    known = previous.combo_count if previous else 0

    with tempfile.TemporaryDirectory(prefix="manamind-combos-") as folder:
        path = Path(folder) / "variants.json.gz"
        log("Lecture de l'export de Commander Spellbook…")
        etag = _download(path, previous.etag if previous and not force else None)
        if etag is None:
            with SessionLocal() as session:
                session.execute(text("UPDATE combo_sync SET synced_at = NOW()"))
                session.commit()
            log(f"Déjà à jour : la source n'a pas changé depuis. {known} combos en base.")
            return {"updated": False, "combos": known, "previous": known}
        log(f"{path.stat().st_size / 1e6:.0f} Mo reçus. Tri des combos à deux cartes…")
        header, rows = _read_combos(path, self_counters)

    check_size(len(rows), known)
    with SessionLocal() as session:
        session.execute(text("DELETE FROM two_card_combos"))
        session.execute(text("""
            INSERT INTO two_card_combos (id, oracle_a, oracle_b, commander_oracle, nature,
                                         conditions, prerequisites, results, mana_needed)
            SELECT id, oracle_a, oracle_b, commander_oracle, nature,
                   conditions, prerequisites, results, mana_needed
            FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS r(
                id text, oracle_a text, oracle_b text, commander_oracle text, nature text,
                conditions text, prerequisites jsonb, results jsonb, mana_needed text)
        """), {"rows": json.dumps(rows)})
        session.execute(text("""
            INSERT INTO combo_sync (id, source_version, exported_at, etag, synced_at, combo_count)
            VALUES (1, :version, CAST(:exported AS timestamptz), :etag, NOW(), :count)
            ON CONFLICT (id) DO UPDATE
              SET source_version = EXCLUDED.source_version, exported_at = EXCLUDED.exported_at,
                  etag = EXCLUDED.etag, synced_at = EXCLUDED.synced_at,
                  combo_count = EXCLUDED.combo_count
        """), {"version": header.get("version"), "exported": header.get("timestamp"),
               "etag": etag or None, "count": len(rows)})
        session.commit()
    log(f"Terminé : {len(rows)} combos à deux cartes en base, contre {known} auparavant.")
    return {"updated": True, "combos": len(rows), "previous": known}


# ── En français ──────────────────────────────────────────────────────────────
#
# La source est en anglais. Ses libellés suivent quelques moules : les plus
# fréquents se traduisent ici, à la lecture, et le reste paraît tel quel,
# annoncé comme de l'anglais. La base garde le texte d'origine : compléter ces
# tables ne demande pas de nouvelle synchronisation.

_SYMBOLS = r"(?:\{[^}]+\})+"

# Ce que désignent les libellés, avec l'article qui convient après « de » et « sur ».
_GROUPS = {
    "creatures you control": "vos créatures",
    "lands you control": "vos terrains",
    "artifacts you control": "vos artefacts",
    "permanents you control": "vos permanents",
    "nonland permanents you control": "vos permanents non-terrain",
    "noncreature permanents you control": "vos permanents non-créature",
    "enchanted permanents you control": "vos permanents enchantés",
    "legendary creatures you control": "vos créatures légendaires",
    "nonlegendary creatures you control": "vos créatures non légendaires",
    "nontoken creatures you control": "vos créatures non-jeton",
    "modified creatures you control": "vos créatures modifiées",
    "artifact creatures you control": "vos créatures-artefacts",
    "creature tokens you control": "vos jetons de créature",
    "basic lands you control": "vos terrains de base",
    "creatures and lands you control": "vos créatures et vos terrains",
    "Elves you control": "vos elfes",
    "certain creatures": "certaines créatures",
    "some creatures you control": "certaines de vos créatures",
    "most creatures you control": "la plupart de vos créatures",
    "all creatures": "toutes les créatures",
    "all permanents": "tous les permanents",
    "all artifacts": "tous les artefacts",
    "all lands": "tous les terrains",
    "all tokens you control": "tous vos jetons",
    "a creature": "une créature",
    "a creature token": "un jeton de créature",
}

# Après « Infinite » ou « Near-infinite » : {0} devient « à l’infini » ou
# « presque à l’infini », {1} un groupe de la table ci-dessus.
_ENDLESS_MOLDS = tuple((re.compile(pattern), french) for pattern, french in (
    (r"mana (.+) can produce", "mana {0}, parmi celui que {1} produisent"),
    (r"untap of (.+)", "{1} se dégagent {0}"),
    (r"copies of (.+)", "copies {0} de {1}"),
    (r"\+1/\+1 counters on (.+)", "marqueurs +1/+1 {0} sur {1}"),
))
_ENDLESS_FR = {
    "creature tokens": "jetons de créature {0}",
    "tapped creature tokens": "jetons de créature engagés {0}",
    "artifact tokens": "jetons d’artefact {0}",
    "Treasure tokens": "jetons Trésor {0}",
    "tapped Treasure tokens": "jetons Trésor engagés {0}",
    "untap of creatures": "les créatures se dégagent {0}",
    "mana": "mana {0}",
    "colored mana": "mana coloré {0}",
    "colorless mana": "mana incolore {0}",
    "white mana": "mana blanc {0}",
    "blue mana": "mana bleu {0}",
    "black mana": "mana noir {0}",
    "red mana": "mana rouge {0}",
    "green mana": "mana vert {0}",
    "mana of colors among permanents you control": "mana des couleurs de vos permanents {0}",
    "non-blue mana of colors among permanents you control":
        "mana des couleurs de vos permanents, sauf bleu, {0}",
    "non-white mana of colors among permanents you control":
        "mana des couleurs de vos permanents, sauf blanc, {0}",
    "colored mana that can only be spent to activate abilities":
        "mana coloré {0}, pour activer des capacités seulement",
    "colorless mana that can only be spent to activate abilities":
        "mana incolore {0}, pour activer des capacités seulement",
    "colored mana that can only be spent to cast creature spells":
        "mana coloré {0}, pour lancer des créatures seulement",
    "colorless mana that can't be spent to cast spells from your hand":
        "mana incolore {0}, sauf pour les sorts de votre main",
    "turns": "tours supplémentaires {0}",
    "combat phases": "phases de combat {0}",
    "damage": "blessures {0}",
    "damage to one opponent": "blessures {0} à un adversaire",
    "damage to target player": "blessures {0} à un joueur ciblé",
    "damage to all players": "blessures {0} à tous les joueurs",
    "damage to any target": "blessures {0} à n’importe quelle cible",
    "damage to most creatures": "blessures {0} à la plupart des créatures",
    "damage to creatures": "blessures {0} aux créatures",
    "combat damage": "blessures de combat {0}",
    "combat damage to one opponent": "blessures de combat {0} à un adversaire",
    "lifegain": "gain de points de vie {0}",
    "lifegain triggers": "déclenchements de gain de points de vie {0}",
    "lifeloss": "perte de points de vie {0}",
    "lifeloss for target opponent": "perte de points de vie {0} pour un adversaire ciblé",
    "lifeloss for up to two target opponents":
        "perte de points de vie {0} pour un ou deux adversaires ciblés",
    "lifeloss for all players": "perte de points de vie {0} pour tous les joueurs",
    "card draw": "pioche {0}",
    "card draw for target opponent": "pioche {0} pour un adversaire ciblé",
    "card draw for each opponent": "pioche {0} pour chaque adversaire",
    "card draw for all players": "pioche {0} pour tous les joueurs",
    "card draw for any number of players": "pioche {0} pour autant de joueurs que voulu",
    "draw triggers": "déclenchements de pioche {0}",
    "looting": "pioche puis défausse {0}",
    "rummaging": "défausse puis pioche {0}",
    "self-discard triggers": "déclenchements de défausse {0}",
    "self-mill": "meule {0} de votre bibliothèque",
    "mill": "meule {0}",
    "mill for target opponent": "meule {0} pour un adversaire ciblé",
    "mill for up to two target players": "meule {0} pour un ou deux joueurs ciblés",
    "scry": "regard {0}",
    "scry 1": "regard 1 {0}",
    "surveil": "surveillance {0}",
    "proliferate": "prolifération {0}",
    "commander casts": "lancements du commandant {0}",
    "cascade with mana value equal to the next spell you cast":
        "cascade {0}, à la valeur de mana de votre prochain sort",
    "casts of instants and sorceries in your hand and graveyard":
        "lancements {0} des éphémères et rituels de votre main et de votre cimetière",
    "copies of permanent spells you control": "copies {0} de vos sorts de permanent",
    "copies of instant and sorcery spells on the stack":
        "copies {0} des éphémères et rituels sur la pile",
    "ventures into the dungeon": "progressions dans le donjon {0}",
    "creature ETB": "arrivées de créatures {0}",
    "creature LTB": "départs de créatures {0}",
    "artifact ETB": "arrivées d’artefacts {0}",
    "artifact LTB": "départs d’artefacts {0}",
    "death triggers": "déclenchements de mort de créature {0}",
    "creature sacrifice triggers": "sacrifices de créatures {0}",
    "artifact sacrifice triggers": "sacrifices d’artefacts {0}",
    "magecraft triggers": "éphémères et rituels lancés ou copiés {0}",
    "storm count": "sorts lancés dans le même tour {0}",
    "landfall triggers": "arrivées de terrains {0}",
    "blinking": "allers et retours en exil {0}",
    "blinking of nonland permanents": "allers et retours en exil de permanents non-terrain {0}",
    "energy counters": "marqueurs « énergie » {0}",
    "-1/-1 counters on creatures opponents control":
        "marqueurs -1/-1 {0} sur les créatures adverses",
}

_RESULTS_FR = {
    "Win the game": "vous gagnez la partie",
    "Win the game at the beginning of your next upkeep":
        "vous gagnez la partie au début de votre prochain entretien",
    "Draw the game": "partie nulle",
    "Each opponent loses the game": "chaque adversaire perd la partie",
    "Target opponent loses the game": "un adversaire ciblé perd la partie",
    "Target player loses the game": "un joueur ciblé perd la partie",
    "Target opponent loses the game at the beginning of their next upkeep":
        "un adversaire ciblé perd la partie au début de son prochain entretien",
    "Target player loses the game on each of your turns":
        "un joueur ciblé perd la partie à chacun de vos tours",
    "Each opponent with an even life total loses the game":
        "chaque adversaire au total de points de vie pair perd la partie",
    "You can't lose the game due to having 0 or less life":
        "vous ne perdez plus en tombant à 0 point de vie",
    "Your life total can't be reduced to 0 or less":
        "vos points de vie ne peuvent plus tomber à 0",
    "Infinitely large creature": "créature de taille infinie",
    "Infinitely large creatures you control": "vos créatures ont une taille infinie",
    "Infinitely powerful creature": "créature à la force infinie",
    "Infinitely powerful creatures you control": "vos créatures ont une force infinie",
    "Infinite power and toughness for certain creatures":
        "certaines créatures ont une taille infinie",
    "Put all creature cards from your library onto the battlefield":
        "toutes les créatures de votre bibliothèque arrivent sur le champ de bataille",
    "Put all lands from your hand and library onto the battlefield":
        "les terrains de votre main et de votre bibliothèque arrivent sur le champ de bataille",
    "Put all Equipment cards from your library onto the battlefield":
        "tous les équipements de votre bibliothèque arrivent sur le champ de bataille",
    "You control one opponent on each of their turns":
        "vous contrôlez un adversaire à chacun de ses tours",
    "Gain control of all permanents": "vous prenez le contrôle de tous les permanents",
    "Exile all permanents": "tous les permanents sont exilés",
    "Exile all permanents opponents control": "tous les permanents adverses sont exilés",
    "Exile target opponent's library": "la bibliothèque d’un adversaire ciblé est exilée",
    "Exile each opponent's library": "la bibliothèque de chaque adversaire est exilée",
    "Exile your library": "votre bibliothèque est exilée",
    "Arrange your library in any order": "vous rangez votre bibliothèque à votre guise",
    "Return all nonland permanents to owner's hand each turn":
        "tous les permanents non-terrain retournent en main à chaque tour",
    "Shuffle all hands, graveyards and permanents on the battlefield into their owner's library":
        "mains, cimetières et permanents sont mélangés dans les bibliothèques",
    "Prevent all damage that would be dealt to you":
        "aucune blessure ne vous est plus infligée",
    "Prevent all damage that would be dealt to creatures you control":
        "aucune blessure n’est plus infligée à vos créatures",
    "Prevent all damage that would be dealt to permanents you control":
        "aucune blessure n’est plus infligée à vos permanents",
    "You have protection from everything": "vous avez la protection contre tout",
    "You can't be attacked": "aucune créature ne peut vous attaquer",
    "Creatures can't attack": "les créatures ne peuvent pas attaquer",
    "Creatures can't block": "les créatures ne peuvent pas bloquer",
    "Creatures do not untap": "les créatures ne se dégagent plus",
    "Lands do not untap": "les terrains ne se dégagent plus",
    "Nonbasic lands do not untap": "les terrains non-base ne se dégagent plus",
    "Lands can't enter the battlefield": "aucun terrain ne peut arriver sur le champ de bataille",
    "Players skip their untap steps": "chacun passe son étape de dégagement",
    "Opponents skip their untap steps": "vos adversaires passent leur étape de dégagement",
    "Players can't draw cards": "personne ne peut piocher",
    "Players can't gain life": "personne ne peut gagner de points de vie",
    "Players can't search libraries": "personne ne peut chercher dans une bibliothèque",
    "Opponents can't search libraries":
        "vos adversaires ne peuvent pas chercher dans une bibliothèque",
    "Activated abilities can't be activated": "aucune capacité activée ne peut être activée",
    "Players can only cast one spell per turn": "chacun ne peut lancer qu’un sort par tour",
    "Players can only cast one noncreature spell per turn":
        "chacun ne peut lancer qu’un sort non-créature par tour",
    "Players can't cast creature spells": "personne ne peut lancer de sort de créature",
    "Players can't cast spells from their hand": "personne ne peut lancer de sort depuis sa main",
    "Opponents can't cast spells": "vos adversaires ne peuvent plus lancer de sorts",
    "Opponents can't cast sorcery spells": "vos adversaires ne peuvent plus lancer de rituels",
    "Opponents can't cast instant spells during their turns":
        "vos adversaires ne peuvent plus lancer d’éphémères pendant leurs tours",
    "Counter all spells players cast from their hands":
        "tout sort lancé depuis une main est contrecarré",
    "Counter all spells opponents cast": "tous les sorts adverses sont contrecarrés",
    "Exile all spells players cast from their hand": "tout sort lancé depuis une main est exilé",
    "Exile all spells opponents cast from their hands":
        "tout sort lancé par un adversaire depuis sa main est exilé",
    "Exile all instants and sorceries any player casts":
        "tous les éphémères et rituels lancés sont exilés",
    "Exile all creatures opponents control": "toutes les créatures adverses sont exilées",
    "Destroy all creatures opponents control": "toutes les créatures adverses sont détruites",
    "Destroy any number of creatures opponents control":
        "autant de créatures adverses que voulu sont détruites",
    "Destroy any number of creatures": "autant de créatures que voulu sont détruites",
    "Destroy each creature that enters the battlefield under an opponent's control":
        "chaque créature qui arrive chez un adversaire est détruite",
    "From now on, destroy any creatures opponents control at instant speed":
        "vous pouvez détruire toute créature adverse, à tout moment",
    "Destroy all creatures that enter the battlefield": "chaque créature qui arrive est détruite",
    "Creatures opponents control die upon entering": "les créatures adverses meurent en arrivant",
    "All creatures die upon entering": "toutes les créatures meurent en arrivant",
    "Destroy all lands that enter the battlefield": "chaque terrain qui arrive est détruit",
    "Destroy all lands opponents control": "tous les terrains adverses sont détruits",
    "Destroy all permanents opponents control": "tous les permanents adverses sont détruits",
    "Each opponent sacrifices all permanents they control":
        "chaque adversaire sacrifie tous ses permanents",
    "Return some creature cards from your graveyard to the battlefield":
        "des créatures de votre cimetière reviennent sur le champ de bataille",
    "Return any number of artifacts and/or creatures to their owners' hands":
        "autant d’artefacts et de créatures que voulu retournent en main",
}
# Précisions que la source ajoute à la fin d'un libellé.
_SUFFIXES_FR = {
    " with haste": ", avec la célérité",
    " until end of turn": ", jusqu’à la fin du tour",
}

# En chiffres : un nombre écrit en lettres s'accorderait avec ce qu'il compte.
_NUMBERS = {word: str(count) for count, word in enumerate(
    ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"), 1)}
_NUMBERS["a"] = "1"
_COUNT = rf"({'|'.join(_NUMBERS)}|\d+)"
_KEYWORDS = {"lifelink": "le lien de vie", "deathtouch": "le contact mortel",
             "haste": "la célérité", "vigilance": "la vigilance", "trample": "le piétinement",
             "flying": "le vol", "indestructible": "l’indestructible",
             "double strike": "la double initiative", "infect": "l’infection"}
_KEYWORD = f"({'|'.join(_KEYWORDS)})"

# Conditions : {a} et {b} sont les deux cartes, dans l'ordre où la phrase les
# nomme ; {0} et {1}, ce que le motif capture. Les tournures évitent l'accord :
# on ne connaît pas le genre d'un nom de carte.
_CONDITIONS_FR = tuple((re.compile(pattern, re.I), french) for pattern, french in (
    # Entre les deux cartes.
    (r"@ (?:is )?attached to @", "{a} s’attache à {b}"),
    (r"@ and @ are attached to the same creature", "{a} et {b} s’attachent à la même créature"),
    (r"@ (?:is )?paired with @", "{a} et {b} forment une paire"),
    (r"@ is a copy of @", "{a} copie {b}"),
    (r"@ as a copy of @", "{a} arrive en copiant {b}"),
    (r"@ on top of @", "{a} mute au-dessus de {b}"),
    (r"@ (?:is )?exiled (?:by|with) @", "{b} a exilé {a}"),
    (r"@ imprinted (?:on|by|with) @", "{b} porte l’empreinte de {a}"),
    # La place et l'état d'une carte.
    (r"@ in your graveyard", "{a} est dans votre cimetière"),
    (r"@ in exile", "{a} est en exil"),
    (r"@ in your library", "{a} est dans votre bibliothèque"),
    (r"@ (?:does not have|doesn't have|without) summoning sickness",
     "{a} n’a pas le mal d’invocation"),
    (r"@ and @ (?:do not|don't) have summoning sickness",
     "{a} et {b} n’ont pas le mal d’invocation"),
    (r"@ (?:does not have|without) summoning sickness,? and (?:has|with) "
     rf"power {_COUNT} or greater",
     "{a} n’a pas le mal d’invocation, et sa force est de {0} au moins"),
    (r"@ (?:does not have|without) summoning sickness and cannot be blocked by an opponent",
     "{a} n’a pas le mal d’invocation, et un adversaire n’a pas de quoi bloquer cette créature"),
    (r"@ (?:is )?attached to an opponent", "{a} enchante un adversaire"),
    (r"@ (?:is )?attached to (?:a|any) creature you control",
     "{a} s’attache à l’une de vos créatures"),
    (r"@ (?:is )?attached to your commander", "{a} s’attache à votre commandant"),
    (r"@ (?:is )?attached to a basic land you control",
     "{a} enchante l’un de vos terrains de base"),
    (r"on the battlefield", "sur le champ de bataille"),
    (r"@ (?:is )?face down", "{a} est face cachée"),
    (r"@ (?:is )?untapped", "{a} est en position dégagée"),
    (r"@ (?:is )?tapped", "{a} est en position engagée"),
    (rf"@ is level {_COUNT}", "{a} est au niveau {0}"),
    (rf"@ (?:has|with|on the battlefield with) (?:at least )?{_COUNT}(?: or more)?"
     r" (\+1/\+1|-1/-1) counters?(?: on it)?", "{a} porte des marqueurs {1} ({0} au moins)"),
    (rf"@ (?:has|with) (?:at least )?{_COUNT}(?: or more)? charge counters?(?: on it)?",
     "{a} porte des marqueurs « charge » ({0} au moins)"),
    (rf"@ has at least {_COUNT} loyalty counters? on it", "{a} a au moins {0} de loyauté"),
    (rf"@ has power {_COUNT} or greater|@'s power is at least {_COUNT}",
     "{a} a une force de {0} au moins"),
    (rf"@ (?:has|is) {_KEYWORD}", "{a} a {0}"),
    (r"any color (?:is )?chosen (?:with|for|by) @", "n’importe quelle couleur choisie pour {a}"),
    (r"any creature type (?:is )?chosen (?:with|for|by) @",
     "n’importe quel type de créature choisi pour {a}"),
    # Ce qu'il faut pouvoir faire.
    (r"you have enough mana to cast @", "assez de mana pour lancer {a}"),
    (r"you have enough mana to cast @ and @", "assez de mana pour lancer {a} et {b}"),
    (r"there (?:are|is a) legal target(?:\(s\)|s)? for @", "une cible légale pour {a}"),
    (r"you have a way to draw (?:a|at least one) card", "un moyen de piocher une carte"),
    (r"you have a way to gain (?:at least )?(?:1 |one )?life",
     "un moyen de gagner un point de vie"),
    (r"you have a way to deal damage to an opponent",
     "un moyen d’infliger des blessures à un adversaire"),
    (r"you have a way to make an opponent lose (?:at least 1 )?life",
     "un moyen de faire perdre un point de vie à un adversaire"),
    (r"you have a way to make each opponent lose (?:at least 1 )?life",
     "un moyen de faire perdre un point de vie à chaque adversaire"),
    (r"you have a way to deal damage to @", "un moyen d’infliger des blessures à {a}"),
    (rf"you have a way to give @ {_KEYWORD}", "un moyen de donner {0} à {a}"),
    (r"you have a way to put a (\+1/\+1|-1/-1) counter on @",
     "un moyen de mettre un marqueur {0} sur {a}"),
    (r"you have a way to put a (\+1/\+1|-1/-1) counter on a creature",
     "un moyen de mettre un marqueur {0} sur une créature"),
    (r"you have a way to create a token copy of @", "un moyen de créer un jeton qui copie {a}"),
    (r"you have a way to untap @", "un moyen de dégager {a}"),
    (r"you have a way to kill @", "un moyen de faire mourir {a}"),
    # Ce que vous avez en jeu, en main, en points de vie.
    (r"you control (?:a|at least one) creature", "au moins une créature sous votre contrôle"),
    (r"you control (?:another|an additional|at least one (?:other|additional)) creature",
     "au moins une autre créature sous votre contrôle"),
    (rf"you control at least {_COUNT} (?:other|additional) creatures",
     "au moins {0} autres créatures sous votre contrôle"),
    (rf"you control (?:at least )?{_COUNT}(?: or more)? creatures",
     "au moins {0} créatures sous votre contrôle"),
    (rf"you control a creature with power {_COUNT} or greater",
     "une créature de force {0} ou plus sous votre contrôle"),
    (r"you control a creature that can attack this turn",
     "une créature qui peut attaquer ce tour-ci"),
    (r"you control an? (?:additional )?treasure", "un jeton Trésor sous votre contrôle"),
    (r"you control an indestructible noncreature permanent",
     "un permanent non-créature indestructible sous votre contrôle"),
    (rf"you control (?:at least )?{_COUNT}(?: or more)? lands",
     "au moins {0} terrains sous votre contrôle"),
    (rf"you control at least {_COUNT} mana-producing lands, {_COUNT} of which can produce"
     rf" (?:at least )?({_SYMBOLS})",
     "au moins {0} terrains sous votre contrôle, dont {1} produisent {2}"),
    (rf"you control up to {_COUNT} lands that can tap (?:to produce|for) "
     rf"(?:at least )?({_SYMBOLS})",
     "{1} à produire avec {0} terrains au plus"),
    (rf"(?:lands you control|you control lands that) can tap to produce (?:at least )?({_SYMBOLS})",
     "{0} à produire avec vos terrains"),
    (rf"creatures you control can tap to produce (?:at least )?({_SYMBOLS})",
     "{0} à produire avec vos créatures"),
    (r"you have (?:a|at least one) card in hand", "au moins une carte en main"),
    (r"you have a land card in hand", "un terrain en main"),
    (r"you have a creature card in hand", "une créature en main"),
    (r"you have a sorcery card in hand", "un rituel en main"),
    (r"you have an additional instant or sorcery card in hand"
     r"(?: with valid targets as applicable)?",
     "un autre éphémère ou rituel en main"),
    (r"you have an(other)? instant or sorcery card in hand with .*mana to cast it.*",
     "un autre éphémère ou rituel en main, et de quoi le lancer"),
    (r"you are able to play a land this turn",
     "un terrain que vous pouvez encore jouer ce tour-ci"),
    (rf"(?:your life total is|you have) (?:at least )?{_COUNT}(?: or higher| life)?",
     "au moins {0} points de vie"),
    (rf"you have {_COUNT} or less life", "{0} points de vie au plus"),
    (r"your life total is higher than or equal to an opponent's",
     "au moins autant de points de vie qu’un adversaire"),
    (r"you have more life than an opponent", "plus de points de vie qu’un adversaire"),
    (r"you have the highest life total(?: or are tied for the highest life total)?",
     "le total de points de vie le plus haut de la table"),
    (r"you have the city's blessing", "la bénédiction de la cité"),
    (r"you have max speed", "la vitesse maximale"),
    (r"your library isn't empty", "votre bibliothèque n’est pas vide"),
    (r"no two cards in library share a name", "aucune carte en double dans votre bibliothèque"),
    # Ce qu'il en est des adversaires.
    (rf"you have (?:at least )?{_COUNT}(?: or more)? opponents", "au moins {0} adversaires"),
    (r"your library is greater than opponent life total",
     "votre bibliothèque compte plus de cartes que l’adversaire n’a de points de vie"),
    (r"each opponent has a life total that is less than or equal to their library size",
     "chaque adversaire a autant de cartes en bibliothèque que de points de vie, ou plus"),
    (r"(?:an opponent|opponents) (?:cannot|is unable to|are unable to) block and kill @",
     "un adversaire n’a pas de quoi bloquer et tuer {a}"),
    (r"(?:an opponent|opponents) (?:cannot|is unable to|are unable to) block and kill"
     r" creatures you control", "un adversaire n’a pas de quoi bloquer et tuer vos créatures"),
    (r"(?:an opponent|opponents) (?:cannot|is unable to|are unable to) block @",
     "un adversaire n’a pas de quoi bloquer {a}"),
    (r"(?:an opponent|opponents) (?:cannot|is unable to|are unable to) block creatures you control",
     "un adversaire n’a pas de quoi bloquer vos créatures"),
    (r"an opponent controls no islands", "un adversaire sans île"),
    (r"an opponent controls a creature", "une créature chez un adversaire"),
    (r"there(?: is|'s) a creature on the battlefield", "une créature sur le champ de bataille"),
))

_MANA_FR = tuple((re.compile(rf"({_SYMBOLS}),? {pattern}", re.I), "{0} " + french)
                 for pattern, french in (
    (r"(?:each|every) turn", "à chaque tour"),
    (r"\(?at most\)?", "au plus"),
    (r"at least", "au moins"),
    (r"plus (?:enough mana to pay for )?commander tax,? ?\(?(?:if applicable)?\)?",
     "et la taxe de commandant s’il y a lieu"),
    (r"plus enough mana to cast the copy spell", "et de quoi lancer le sort qui copie"),
    (r"plus enough mana to cast the additional instant or sorcery(?: card)?",
     "et de quoi lancer l’autre éphémère ou rituel"),
    (r"plus (?:the cost of|enough mana to cast) the additional sorcery",
     "et de quoi lancer l’autre rituel"),
    (r"from creature sources", "produits par des créatures"),
))


def result_fr(name: str) -> str | None:
    """Un résultat en français, ou None si ce libellé n'a pas de traduction."""
    if name in _RESULTS_FR:
        return _RESULTS_FR[name]
    for suffix, french in _SUFFIXES_FR.items():
        if name.endswith(suffix) and (start := result_fr(name.removesuffix(suffix))):
            return start + french
    endless = re.fullmatch(r"(Near-i|I)nfinite (.+)", name)
    if not endless:
        return None
    amount = "à l’infini" if endless[1] == "I" else "presque à l’infini"
    if endless[2] in _ENDLESS_FR:
        return _ENDLESS_FR[endless[2]].format(amount)
    for pattern, french in _ENDLESS_MOLDS:
        found = pattern.fullmatch(endless[2])
        if found and found[1] in _GROUPS:
            return french.format(amount, _GROUPS[found[1]])
    return None


def condition_fr(sentence: str, names: Iterable[str]) -> str | None:
    """Une condition en français, ou None si elle ne suit aucun moule connu."""
    phrases = list(_phrases(sentence, names))
    if len(phrases) != 1 or None in phrases[0].cards:
        return None
    phrase = phrases[0]
    cards = dict(zip("ab", (name.split(" // ")[0] for name in phrase.cards), strict=False))
    for pattern, french in _CONDITIONS_FR:
        if found := pattern.fullmatch(phrase.masked):
            words = [_NUMBERS.get(word.lower(), _KEYWORDS.get(word.lower(), word))
                     for word in found.groups() if word]
            return french.format(*words, **cards)
    return None


def mana_fr(needed: str) -> str | None:
    """Le mana demandé, tel quel s'il n'est fait que de symboles."""
    if re.fullmatch(_SYMBOLS, needed):
        return needed
    return next((french.format(found[1]) for pattern, french in _MANA_FR
                 if (found := pattern.fullmatch(needed))), None)


def _text(source: str, french: str | None) -> dict:
    """Un texte et sa langue, pour que l'écran annonce l'anglais comme tel."""
    if french is None:
        return {"text": source, "lang": "en"}
    return {"text": french[0].upper() + french[1:], "lang": "fr"}


# ── Combos d'un deck ─────────────────────────────────────────────────────────

# Les cartes d'un compte, ou d'un seul deck quand `did` est donné. Le commandant
# en fait partie : bien des decks importés ne le portent pas dans leur liste.
# « A / B » se lit comme « A // B », l'écriture du catalogue.
DECK_NAMES_SQL = f"""
    SELECT DISTINCT deck_id, card_name,
           {nom_sql("card_name")} AS nn
    FROM (
        SELECT deck_id, card_name FROM user_deck_cards WHERE user_id = :uid
        UNION ALL
        SELECT d.deck_id, trim(c.name)
        FROM user_moxfield_decks d
        CROSS JOIN LATERAL unnest(string_to_array(d.commander, ' & ') || d.commander) AS c(name)
        WHERE d.user_id = :uid
    ) listed
    WHERE (:did IS NULL OR deck_id = :did)
"""

# Partir des cartes des combos, désignées par leur identifiant oracle, écarte les
# jetons et les cartes d'art qui portent le même nom. Une carte recto verso se
# reconnaît aussi à sa face avant, sauf si une autre carte porte ce nom seul.
_COMBOS_SQL = text(f"""
    WITH names AS MATERIALIZED ({DECK_NAMES_SQL}),
    pieces AS MATERIALIZED (
        SELECT c.oracle_id, c.name, c.normalized_name AS nn
        FROM scryfall_cards c
        JOIN (SELECT oracle_a AS id FROM two_card_combos
              UNION SELECT oracle_b FROM two_card_combos) used ON used.id = c.oracle_id
    ),
    found AS MATERIALIZED (
        SELECT DISTINCT ON (n.deck_id, p.oracle_id) n.deck_id, n.card_name, p.oracle_id, p.name
        FROM names n
        JOIN (
            SELECT oracle_id, name, nn FROM pieces
            UNION ALL
            SELECT d.oracle_id, d.name, split_part(d.nn, ' // ', 1)
            FROM pieces d
            WHERE d.nn LIKE '% // %' AND NOT EXISTS (
                SELECT 1 FROM scryfall_cards other
                WHERE other.normalized_name = split_part(d.nn, ' // ', 1)
                  AND other.type_line NOT LIKE 'Card%' AND other.type_line NOT LIKE '%Token%')
        ) p ON p.nn = n.nn
        ORDER BY n.deck_id, p.oracle_id, n.card_name
    )
    SELECT a.deck_id, a.card_name AS card_a, b.card_name AS card_b,
           a.name AS name_a, b.name AS name_b, d.commander AS deck_commander,
           k.id, k.oracle_a, k.commander_oracle, k.nature, k.conditions,
           k.prerequisites, k.results, k.mana_needed
    FROM two_card_combos k
    JOIN found a ON a.oracle_id = k.oracle_a
    JOIN found b ON b.oracle_id = k.oracle_b AND b.deck_id = a.deck_id
    JOIN user_moxfield_decks d ON d.user_id = :uid AND d.deck_id = a.deck_id
    ORDER BY a.deck_id, a.card_name, b.card_name
""")

# Cartes de la liste que le catalogue ne connaît ni sous ce nom, ni sous celui
# d'une face avant : l'analyse ne peut rien dire d'elles.
_UNKNOWN_SQL = text(f"""
    WITH unmatched AS MATERIALIZED (
        SELECT dc.card_name, {nom_sql("dc.card_name")} AS nn
        FROM user_deck_cards dc
        WHERE dc.user_id = :uid AND dc.deck_id = :did AND NOT EXISTS (
            SELECT 1 FROM scryfall_cards c
            WHERE c.normalized_name = {nom_sql("dc.card_name")})
    )
    SELECT card_name FROM unmatched u
    WHERE NOT EXISTS (
        SELECT 1 FROM scryfall_cards c
        WHERE c.normalized_name LIKE '% // %'
          AND split_part(c.normalized_name, ' // ', 1) = u.nn)
    ORDER BY card_name
""")

# Du plus lourd au plus léger : l'ordre dans lequel la fiche les présente.
NATURES = ("land_denial", "win", "loop", "lock", "other")


def is_detected(kind: str, needs: str, commander_ready: bool = True) -> bool:
    """Ce combo compte-t-il dans le bracket, ou reste-t-il une possibilité ?"""
    return kind != "other" and needs != "external" and commander_ready


def _results(results: list[dict]) -> list[dict]:
    """Les résultats à montrer : les décisifs, ou à défaut ceux qui les accompagnent.

    « Lock » et « Mass Land Denial » sont des étiquettes, que `nature` dit déjà.
    """
    named = [r for r in results if r["name"] not in ("Lock", "Mass Land Denial")]
    shown = [r for r in named if r["status"] == "S"] or \
            [r for r in named if r["status"] == "C"] or named
    return [_text(r["name"], result_fr(r["name"])) for r in shown]


def deck_combos(session, user_id: int, deck_id: str | None = None) -> dict[str, dict]:
    """Combos à deux cartes de chaque deck de l'utilisateur, ou d'un seul.

    Pour chaque deck : `detected`, qui pèsent sur le bracket, et `potential`,
    qui se signalent seulement. Chaque combo nomme ses deux cartes (`cards`)
    comme la liste du deck les écrit.

    `state` vaut `unavailable` tant que la base des combos ou le catalogue sont
    vides : l'absence de combo ne veut alors rien dire. Il vaut `partial` si
    des cartes du deck sont inconnues du catalogue, nommées dans
    `unknown_cards` — recherche faite pour un deck demandé seul, qui figure
    toujours dans la réponse ; sans `deck_id`, un deck sans combo en est absent.
    """
    ready = session.execute(text("""
        SELECT synced_at, EXISTS (SELECT 1 FROM scryfall_cards) AS catalogue
        FROM combo_sync WHERE combo_count > 0
    """)).one_or_none()
    available = bool(ready and ready.catalogue)

    def empty() -> dict:
        return {"state": "ok" if available else "unavailable",
                "synced_at": ready.synced_at.isoformat() if ready else None,
                "unknown_cards": [], "detected": [], "potential": []}

    decks = {deck_id: empty()} if deck_id is not None else {}
    if not available:
        return decks

    params = {"uid": user_id, "did": deck_id}
    for row in session.execute(_COMBOS_SQL, params):
        names = (row.name_a, row.name_b)
        leader = None
        if row.commander_oracle:
            leader = row.card_a if row.commander_oracle == row.oracle_a else row.card_b
        in_command = leader is None or is_commander(row.deck_commander, leader)
        detected = is_detected(row.nature, row.conditions, in_command)
        decks.setdefault(row.deck_id, empty())["detected" if detected else "potential"].append({
            "id": row.id,
            "cards": [row.card_a, row.card_b],
            "nature": row.nature,
            "conditions": row.conditions,
            # La carte qui devrait être le commandant, quand elle ne l'est pas.
            "commander_needed": None if in_command else leader,
            "prerequisites": [{**_text(p["text"], condition_fr(p["text"], names)),
                               "easy": p["easy"]} for p in row.prerequisites],
            "results": _results(row.results),
            "mana_needed": (_text(row.mana_needed, mana_fr(row.mana_needed))
                            if row.mana_needed else None),
            "url": COMBO_URL.format(id=row.id),
        })
    for deck in decks.values():
        for combos in (deck["detected"], deck["potential"]):
            combos.sort(key=lambda combo: NATURES.index(combo["nature"]))

    if deck_id is not None:
        unknown = list(session.scalars(_UNKNOWN_SQL, params))
        decks[deck_id]["unknown_cards"] = unknown
        if unknown:
            decks[deck_id]["state"] = "partial"
    return decks


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Met à jour la base des combos à deux cartes depuis Commander Spellbook.")
    parser.add_argument("--force", action="store_true",
                        help="relire l'export même si la source ne l'a pas changé")
    try:
        refresh(force=parser.parse_args().force)
    except SyncError as exc:
        print(f"Échec : {exc} La base des combos reste telle qu'elle était.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
