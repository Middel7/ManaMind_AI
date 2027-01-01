"""Ce que le catalogue sait des cartes d'une liste, lu en quelques requêtes.

Une ligne en coûtait une à quatre, dont une sans index : mille lignes avec
éditions prenaient six minutes. La liste part maintenant d'un bloc, et chaque
requête s'appuie sur un index existant — les tables du catalogue sont partagées,
on ne peut pas leur en ajouter.

Les cartes d'art (« Card // Card ») n'existent pas pour l'application : aucune
requête ne les rend.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

from .parsers.base import BaseParser, clean_line

_SLASHES = re.compile(r"\s*/{1,2}\s*")
_PUNCTUATION_SPACE = re.compile(r" (?=[!?:;»])|(?<=«) ")
_LETTERS = str.maketrans({"’": "'", "œ": "oe", "Œ": "OE", "æ": "ae", "Æ": "AE"})


def fold(name: str) -> str:
    """Le nom tel que le catalogue le range : minuscules, sans accents, « oe » pour « œ »."""
    return BaseParser.normalize_name(clean_line(name).translate(_LETTERS)).lower()


def name_keys(name: str) -> tuple[str, str, str]:
    """Le nom tel quel, ses deux faces, et sa face avant seule.

    Le nom tel quel d'abord : « SP//dr, Piloted by Peni » porte ses barres. Puis
    les deux faces, que chaque site sépare à sa façon.
    """
    whole = fold(name)
    faces = _SLASHES.sub(" // ", whole)
    return whole, faces, faces.split(" // ")[0]


def spellings(name: str) -> set[str]:
    """Le nom en minuscules, sous les formes que les éditions impriment : apostrophe
    courbe ou droite, espace insécable ou non devant la ponctuation."""
    lowered = clean_line(name).strip().lower()
    written = {lowered, _SLASHES.sub(" // ", lowered)}
    written |= {_PUNCTUATION_SPACE.sub("\u00a0", form) for form in written}
    return {form for one in written
            for form in (one, one.replace("'", "’"), one.replace("’", "'"))}


@dataclass(frozen=True)
class Card:
    id: int
    oracle_id: str
    name: str
    rank: int | None = None
    game_changer: bool = False


@dataclass(frozen=True)
class Printing:
    id: int
    scryfall_id: str
    card: Card
    set_code: str
    collector_number: str
    lang: str = "en"
    digital: bool = False
    promo: bool = False
    cardmarket_id: int | None = None


@dataclass(frozen=True)
class Reading:
    """Une carte qu'un nom peut désigner, et les langues où elle le porte."""

    card: Card
    langs: frozenset[str]
    exact: bool = True      # à la casse et à l'apostrophe près, accents compris


_CARD = "c.id AS card_id, c.oracle_id, c.name, c.edhrec_rank, c.game_changer"
_PRINTING = f"""p.id, p.scryfall_id, p.set_code, p.collector_number, p.lang, p.digital,
       p.promo, p.cardmarket_id, {_CARD}"""


def _card(row) -> Card:
    return Card(row.card_id, str(row.oracle_id), row.name, row.edhrec_rank,
                bool(row.game_changer))


def _printing(row) -> Printing:
    return Printing(row.id, row.scryfall_id, _card(row), row.set_code, row.collector_number,
                    row.lang, bool(row.digital), bool(row.promo), row.cardmarket_id)


class Catalogue:
    """Lectures groupées. Chaque méthode prend toute la liste et rend un dictionnaire."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def set_codes(self) -> dict[str, str]:
        """Code d'édition par code et par nom : certains fichiers n'écrivent que le nom."""
        rows = self.session.execute(text("SELECT code, name FROM scryfall_mtg_sets")).fetchall()
        codes = {fold(row.name or ""): row.code for row in rows}
        codes.update({row.code.lower(): row.code for row in rows})
        return codes

    def by_scryfall(self, ids: Iterable[str]) -> dict[str, Printing]:
        rows = self._read(f"""
            SELECT {_PRINTING}
            FROM unnest(CAST(:ids AS text[])) AS w(id)
            JOIN scryfall_card_printings p ON p.scryfall_id = w.id
            JOIN scryfall_cards c ON c.id = p.card_id
            WHERE c.type_line NOT LIKE 'Card%'
        """, ids=sorted(set(ids)))
        return {row.scryfall_id: _printing(row) for row in rows}

    def by_cardmarket(self, ids: Iterable[int]) -> dict[int, list[Printing]]:
        rows = self._read(f"""
            SELECT {_PRINTING}
            FROM unnest(CAST(:ids AS bigint[])) AS w(id)
            JOIN scryfall_card_printings p ON p.cardmarket_id = w.id
            JOIN scryfall_cards c ON c.id = p.card_id
            WHERE c.type_line NOT LIKE 'Card%'
        """, ids=sorted({i for i in ids if 0 < i < 2**62}))
        return _grouped((row.cardmarket_id, _printing(row)) for row in rows)

    def by_number(self, pairs: Iterable[tuple[str, str]]) -> dict[tuple[str, str], list[Printing]]:
        """Impressions par (édition, numéro), les deux en minuscules."""
        wanted = sorted(set(pairs))
        rows = self._read(f"""
            SELECT {_PRINTING}
            FROM unnest(CAST(:sets AS text[]), CAST(:nums AS text[])) AS w(s, n)
            JOIN scryfall_card_printings p ON p.set_code = w.s AND lower(p.collector_number) = w.n
            JOIN scryfall_cards c ON c.id = p.card_id
            WHERE c.type_line NOT LIKE 'Card%'
        """, sets=[s for s, _ in wanted], nums=[n for _, n in wanted])
        return _grouped(((row.set_code, row.collector_number.lower()), _printing(row)) for row in rows)

    def in_sets(self, pairs: Iterable[tuple[int, str]]) -> dict[tuple[int, str], list[Printing]]:
        """Impressions d'une carte dans une édition, par (carte, code en minuscules)."""
        wanted = sorted(set(pairs))
        rows = self._read(f"""
            SELECT {_PRINTING}
            FROM unnest(CAST(:cards AS int[]), CAST(:sets AS text[])) AS w(c, s)
            JOIN scryfall_card_printings p ON p.card_id = w.c AND p.set_code = w.s
            JOIN scryfall_cards c ON c.id = p.card_id
        """, cards=[c for c, _ in wanted], sets=[s for _, s in wanted])
        return _grouped(((row.card_id, row.set_code), _printing(row)) for row in rows)

    def on_paper(self, card_ids: Iterable[int]) -> set[int]:
        """Parmi ces cartes, celles qui ont au moins une impression sur papier."""
        rows = self._read("""
            SELECT DISTINCT p.card_id
            FROM unnest(CAST(:cards AS int[])) AS w(c)
            JOIN scryfall_card_printings p ON p.card_id = w.c
            WHERE p.digital IS NOT TRUE
        """, cards=sorted(set(card_ids)))
        return {row.card_id for row in rows}

    def by_oracle(self, oracle_id: str | None) -> Card | None:
        rows = self._read(f"SELECT {_CARD} FROM scryfall_cards c WHERE c.oracle_id = ANY(:ids)",
                          ids=[oracle_id] if oracle_id else [])
        return _card(rows[0]) if rows else None

    def named(self, names: Iterable[str]) -> dict[str, list[Reading]]:
        """Les cartes que chaque nom désigne tel qu'il est écrit, toutes langues.

        Le nom anglais se lit sans ses accents ; le nom traduit se cherche tel
        qu'imprimé, par l'index du catalogue.
        """
        names = list(dict.fromkeys(names))
        keys = {name: name_keys(name) for name in names}
        whole, fronts = self._english({key for forms in keys.values() for key in forms})
        forms = {name: spellings(name) for name in names}
        printed: dict[str, list[tuple[Card, str]]] = _grouped(
            (row.k, (_card(row), row.lang)) for row in self._read(f"""
                SELECT DISTINCT w.k, p.lang, {_CARD}
                FROM unnest(CAST(:forms AS text[])) AS w(k)
                JOIN scryfall_card_printings p ON lower(p.printed_name) = w.k
                JOIN scryfall_cards c ON c.id = p.card_id
                WHERE c.type_line NOT LIKE 'Card%' AND c.type_line NOT ILIKE 'Token%'
            """, forms=sorted({form for written in forms.values() for form in written})))

        found = {}
        for name in names:
            as_is, faces, front = keys[name]
            # Un nom à deux faces ne désigne jamais une carte qui n'en a qu'une.
            cards = whole.get(as_is) or whole.get(faces) or fronts.get(front) or []
            heads = forms[name] | {form.split(" // ")[0] for form in forms[name]}
            readings = [Reading(card, frozenset({"en"}),
                                card.name.lower().split(" // ")[0] in heads) for card in cards]
            found[name] = merged(readings + [
                Reading(card, frozenset({lang}))
                for form in forms[name] for card, lang in printed.get(form, [])])
        return found

    def loosely_named(self, names: Iterable[str]) -> dict[str, list[Reading]]:
        """Les cartes dont le nom traduit correspond aux accents et à la face près.

        Aucun index ne sert cette recherche : elle parcourt les noms imprimés une
        seule fois, quel que soit le nombre de lignes à retrouver. Elle les replie
        comme `fold`, espaces doublés compris : le catalogue écrit « Vertu  de courage ».
        """
        keys = {name: set(name_keys(name)) for name in names}
        rows = self._read(f"""
            WITH w AS (SELECT DISTINCT unnest(CAST(:keys AS text[])) AS k)
            SELECT DISTINCT w.k, p.lang, {_CARD}
            FROM scryfall_card_printings p
            JOIN w ON w.k = split_part(replace(replace(replace(replace(replace(
                   mm_normalize_name(p.printed_name), chr(160), ' '), '  ', ' '), 'œ', 'oe'),
                   'æ', 'ae'), '’', ''''), ' // ', 1)
            JOIN scryfall_cards c ON c.id = p.card_id
            WHERE p.printed_name IS NOT NULL
              AND c.type_line NOT LIKE 'Card%' AND c.type_line NOT ILIKE 'Token%'
        """, keys=sorted({key for forms in keys.values() for key in forms}))
        cards = _grouped((row.k, Reading(_card(row), frozenset({row.lang}), exact=False))
                         for row in rows)
        return {name: merged([reading for key in forms for reading in cards.get(key, [])])
                for name, forms in keys.items()}

    def similar(self, names: Iterable[str]) -> dict[str, list[tuple[Card, str]]]:
        """Pour un nom introuvable, les cartes au nom le plus proche, anglais ou français.

        Une proposition, jamais une réponse : « Sol Rign » ressemble à Sol Ring,
        mais seul le lecteur sait ce qu'il a voulu écrire.
        """
        names = set(names)
        if not names:
            return {}
        # Le rapprochement vient d'une extension de PostgreSQL : si elle manque, la
        # transaction de l'appelant doit rester utilisable.
        with self.session.begin_nested():
            rows = self._read(f"""
                SELECT w.k, x.*
                FROM unnest(CAST(:names AS text[])) AS w(k)
                CROSS JOIN LATERAL (
                    (SELECT {_CARD}, c.name AS shown, similarity(c.normalized_name, w.k) AS likeness
                     FROM scryfall_cards c
                     WHERE c.normalized_name % w.k
                       AND c.type_line NOT LIKE 'Card%' AND c.type_line NOT ILIKE 'Token%'
                     ORDER BY likeness DESC, c.edhrec_rank NULLS LAST LIMIT 3)
                    UNION ALL
                    (SELECT {_CARD}, p.printed_name AS shown,
                            similarity(p.printed_name, w.k) AS likeness
                     FROM scryfall_card_printings p JOIN scryfall_cards c ON c.id = p.card_id
                     WHERE p.printed_name % w.k AND p.lang = 'fr'
                       AND c.type_line NOT LIKE 'Card%' AND c.type_line NOT ILIKE 'Token%'
                     ORDER BY likeness DESC, c.edhrec_rank NULLS LAST LIMIT 12)
                ) x
                WHERE x.likeness >= 0.4
                ORDER BY w.k, x.likeness DESC, x.edhrec_rank NULLS LAST
            """, names=sorted({fold(name) for name in names}))
        nearest: dict[str, dict[int, tuple[Card, str]]] = defaultdict(dict)
        for row in rows:
            nearest[row.k].setdefault(row.card_id, (_card(row), row.shown))
        return {name: list(nearest[fold(name)].values())[:3] for name in names}

    def leaders(self, oracle_ids: Iterable[str]) -> dict[str, tuple[str, str]]:
        """Type et texte des cartes, pour savoir si elles peuvent commander."""
        rows = self._read("""
            SELECT oracle_id, type_line, COALESCE(oracle_text, '') AS oracle_text
            FROM scryfall_cards WHERE oracle_id = ANY(:ids)
        """, ids=sorted(set(oracle_ids)))
        return {str(row.oracle_id): (row.type_line or "", row.oracle_text) for row in rows}

    def _english(self, keys: set[str]) -> tuple[dict[str, list[Card]], dict[str, list[Card]]]:
        """Cartes par nom anglais entier, puis par face avant."""
        whole = self._read(f"""
            SELECT w.k, {_CARD}, c.type_line ILIKE 'Token%' AS token
            FROM unnest(CAST(:keys AS text[])) AS w(k)
            JOIN scryfall_cards c ON c.normalized_name = w.k
            WHERE c.type_line NOT LIKE 'Card%'
        """, keys=sorted(keys))
        fronts = self._read(f"""
            SELECT w.k, {_CARD}, c.type_line ILIKE 'Token%' AS token
            FROM unnest(CAST(:keys AS text[])) AS w(k)
            JOIN scryfall_cards c ON split_part(c.normalized_name, ' // ', 1) = w.k
            WHERE c.normalized_name LIKE '% // %' AND c.type_line NOT LIKE 'Card%'
        """, keys=sorted(keys))
        return _playable(whole), _playable(fronts)

    def _read(self, sql: str, **params):
        """Lit, sauf quand la liste cherchée est vide : la requête ne rendrait rien."""
        if not all(params.values()):
            return []
        return self.session.execute(text(sql), params).fetchall()


def _grouped(pairs: Iterable[tuple]) -> dict:
    groups: dict = defaultdict(list)
    for key, value in pairs:
        groups[key].append(value)
    return dict(groups)


def _playable(rows) -> dict[str, list[Card]]:
    """Cartes par nom. Un jeton peut porter celui d'une vraie carte (jeton
    « Llanowar Elves ») : la carte jouable l'emporte."""
    return {key: [_card(row) for row in ([r for r in same if not r.token] or same)]
            for key, same in _grouped((row.k, row) for row in rows).items()}


def merged(readings: list[Reading]) -> list[Reading]:
    """Une lecture par carte : langues réunies, exacte si l'une l'est.

    Des dizaines de cartes parodiques partagent leur nom entre variantes : pour
    une collection rangée par nom, elles n'en font qu'une.
    """
    by_name: dict[str, Reading] = {}
    for reading in sorted(readings, key=lambda r: (r.card.rank is None, r.card.rank or 0, r.card.id)):
        known = by_name.get(reading.card.name)
        by_name[reading.card.name] = reading if known is None else Reading(
            known.card, known.langs | reading.langs, known.exact or reading.exact)
    return list(by_name.values())
