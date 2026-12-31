"""Disponibilité des cartes d'un compte : possédées, engagées, libres, supposées.

Une seule définition pour toute l'application. Chaque écran avait la sienne —
un exemplaire par deck ici, par commandant là, autant que la liste en cite dans
la buylist — et la même carte passait pour libre sur l'un, engagée sur l'autre.

Cinq notions restent séparées, parce qu'elles ne disent pas la même chose :

- la **présence dans un deck** : ce que cite une liste, possédé ou non ;
- la **possession** : ce qui est enregistré dans la collection ;
- la **disponibilité** : les exemplaires possédés qu'aucun deck n'engage ;
- la **certitude sur l'édition** : un exemplaire peut être possédé sans que
  l'on sache de quelle édition il s'agit ;
- la **supposition** : les communes et peu communes des extensions que
  l'utilisateur dit avoir ouvertes. Elles ne comptent jamais comme possédées ;
  elles restent à vérifier.

Règle de réservation : un deck engage autant d'exemplaires que sa liste en
cite. Pour une carte jouée en un exemplaire, c'est un par deck, comme partout
jusqu'ici. Pour un terrain de base, c'est le compte réel : « un par deck »
annonçait libres des Forêts déjà rangées dans vingt boîtes. La buylist suivait
déjà cette règle.

Ce module établit les faits et le statut ; les mots et les couleurs vivent dans
l'interface (`MM.availability`, dans static/js/mm.js).
"""
from __future__ import annotations

import time
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from mtgdb.db.models.card import normalize_card_name
from sqlalchemy import bindparam, text

# ── Statuts ───────────────────────────────────────────────────────────────────

LIBRE = "free"          # un exemplaire confirmé est libre
UTILISEE = "taken"      # possédée, mais tous les exemplaires sont engagés
SUPPOSEE = "assumed"    # aucune trace, sinon une extension ouverte : à vérifier
ABSENTE = "missing"     # aucun exemplaire, aucune supposition
INCONNUE = "unknown"    # collection vide : ne rien savoir n'est pas « absente »

STATUTS = (LIBRE, UTILISEE, SUPPOSEE, ABSENTE, INCONNUE)

# Raretés que l'on suppose acquises en ouvrant une extension : on en tire
# plusieurs par booster, au contraire d'une rare donnée.
RARETES_SUPPOSEES = ("common", "uncommon")


def cle(nom: str | None) -> str:
    """Clé de comparaison d'un nom de carte : sans accents, sans casse, face avant.

    Une carte recto verso s'écrit « A // B » dans le catalogue, « A » dans
    beaucoup de listes comme dans les statistiques, et « A / B » dans certains
    exports. Aucun nom du catalogue ne contient de barre simple entourée
    d'espaces : couper dessus aussi est sans risque.
    """
    nom = nom or ""
    # Seul un nom accentué a besoin de la normalisation Unicode : la réserver à
    # ceux-là retire un tiers du temps de « Mes achats ».
    simple = nom.strip().lower() if nom.isascii() else normalize_card_name(nom)
    return simple.split(" // ")[0].split(" / ")[0].strip()


def nom_sql(expression: str) -> str:
    """Le nom entier tel que le catalogue l'écrit : « A / B » s'y lit « A // B ».

    Se compare à `scryfall_cards.normalized_name`. Sans lui, la fiche d'une carte
    ainsi notée dans un deck répondait « Carte inconnue ».
    """
    return f"replace(mm_normalize_name({expression}), ' / ', ' // ')"


def cle_sql(expression: str) -> str:
    """La même clé, calculée par PostgreSQL sur une colonne ou un paramètre.

    À n'appeler que d'un côté d'une jointure : des deux, le planificateur
    tombe dans une boucle imbriquée sur toute la collection.
    """
    return f"split_part(split_part(mm_normalize_name({expression}), ' // ', 1), ' / ', 1)"


@dataclass(frozen=True)
class Faits:
    """Ce que l'on sait d'une carte pour un compte."""

    possedees: int = 0
    utilisees: int = 0
    supposee: bool = False
    sans_edition: int = 0
    collection_renseignee: bool = True
    nb_decks: int = 0

    @property
    def libres(self) -> int:
        """Exemplaires possédés qu'aucun deck n'engage."""
        return max(0, self.possedees - self.utilisees)

    @property
    def utilisable(self) -> bool:
        """Peut rejoindre un deck sans rien acheter.

        Un exemplaire libre, ou une carte supposée qu'aucun deck n'emploie
        encore : au-delà, l'exemplaire que l'on suppose est déjà pris.
        """
        if self.possedees:
            return self.libres > 0
        return self.supposee and not self.utilisees

    @property
    def statut(self) -> str:
        """Le statut principal, un seul par carte."""
        if self.possedees:
            return LIBRE if self.libres else UTILISEE
        if self.supposee:
            return SUPPOSEE
        return ABSENTE if self.collection_renseignee else INCONNUE

    def champs(self) -> dict[str, Any]:
        """Les champs que toute réponse d'API ajoute à une carte.

        `opened` garde son nom d'origine : c'est la supposition tirée des
        extensions ouvertes. `unknown_printing` compte les exemplaires dont
        l'édition reste à préciser. `used` peut dépasser `owned` : ce sont les
        exemplaires que réclament les decks, présents ou non. `deck_count` dit
        combien de decks citent la carte, ce que `used` ne permet pas de
        déduire quand l'un d'eux en joue plusieurs.
        """
        return {
            "owned": self.possedees,
            "used": self.utilisees,
            "free": self.libres,
            "opened": self.supposee,
            "unknown_printing": self.sans_edition,
            "deck_count": self.nb_decks,
            "status": self.statut,
        }


# ── Cartes des extensions ouvertes ────────────────────────────────────────────

# Le contenu d'une extension parue ne bouge presque plus, et le relire coûtait
# 0,3 s à chaque suggestion. Rangé par jeu d'extensions, et non par compte :
# ouvrir une extension de plus change la clé, donc rien n'est à invalider.
_EXTENSIONS_TTL = 3600.0
_EXTENSIONS_MAX = 64
_extensions: dict[tuple[str, ...], tuple[float, dict[str, str]]] = {}

_CARTES_EXTENSIONS_SQL = text("""
    SELECT DISTINCT c.name
    FROM scryfall_card_printings p
    JOIN scryfall_cards c ON c.id = p.card_id
    WHERE p.set_code IN :codes
      AND p.rarity IN :raretes
      AND p.lang = 'en'
      -- Cartes d'art (« Card // Card ») : hors du projet.
      AND c.type_line NOT LIKE 'Card%'
      -- Les rééquilibrages d'Arena (« A-… ») n'existent dans aucun booster.
      AND p.digital IS NOT TRUE
""").bindparams(bindparam("codes", expanding=True), bindparam("raretes", expanding=True))


def cartes_des_extensions(session, codes: Iterable[str]) -> dict[str, str]:
    """{clé: nom} des communes et peu communes de ces extensions."""
    jeu = tuple(sorted({(code or "").strip().lower() for code in codes} - {""}))
    if not jeu:
        return {}
    connu = _extensions.get(jeu)
    if connu and time.monotonic() - connu[0] < _EXTENSIONS_TTL:
        return connu[1]
    lignes = session.execute(_CARTES_EXTENSIONS_SQL, {
        "codes": list(jeu), "raretes": list(RARETES_SUPPOSEES)}).fetchall()
    cartes = {cle(ligne.name): ligne.name for ligne in lignes}
    if len(_extensions) >= _EXTENSIONS_MAX:
        _extensions.clear()
    _extensions[jeu] = (time.monotonic(), cartes)
    return cartes


def extensions_ouvertes(session, user_id: int) -> list[str]:
    """Codes des extensions que l'utilisateur déclare avoir ouvertes."""
    return [ligne.set_code for ligne in session.execute(text(
        "SELECT set_code FROM user_opened_sets WHERE user_id = :uid"
    ), {"uid": user_id}).fetchall()]


# ── Inventaire d'un compte ────────────────────────────────────────────────────

_POSSESSION_SQL = text(f"""
    SELECT {cle_sql("uc.card_name")} AS cle,
           SUM(uc.quantity) AS exemplaires,
           SUM(CASE WHEN uc.printing_id IS NULL THEN uc.quantity ELSE 0 END) AS sans_edition
    FROM user_collection uc
    WHERE uc.user_id = :uid
    GROUP BY 1
""")

_ENGAGEMENT_SQL = text(f"""
    SELECT {cle_sql("dc.card_name")} AS cle,
           -- MAX et non SUM : un deck importé peut citer la même carte sous ses
           -- deux écritures, « A » et « A // B ». Additionnées, elles
           -- engageaient deux exemplaires pour une seule carte.
           dc.deck_id, MAX(COALESCE(dc.quantity, 1)) AS exemplaires
    FROM user_deck_cards dc
    WHERE dc.user_id = :uid
      -- Les cartes d'un deck supprimé restent en table : comptées, elles
      -- retenaient des exemplaires pour un deck qui n'est plus.
      AND EXISTS (
          SELECT 1 FROM user_moxfield_decks d
          WHERE d.user_id = dc.user_id AND d.deck_id = dc.deck_id
      )
    GROUP BY 1, 2
""")


class Inventaire:
    """Ce qu'un compte possède et engage, lu une fois pour toute une requête.

    Deux agrégats sur les tables du compte, sans jointure de noms : de 20 à
    60 ms selon la collection, quel que soit le nombre de cartes demandées
    ensuite. Le lire carte par carte relançait un parcours complet à chacune.
    """

    def __init__(self, possedees: dict[str, int], engagees: dict[str, dict[str, int]],
                 sans_edition: dict[str, int] | None = None,
                 supposees: dict[str, str] | None = None) -> None:
        self._possedees = possedees
        self._engagees = engagees
        self._sans_edition = sans_edition or {}
        self._supposees = supposees or {}

    @classmethod
    def charger(cls, session, user_id: int) -> Inventaire:
        possedees: dict[str, int] = {}
        sans_edition: dict[str, int] = {}
        for ligne in session.execute(_POSSESSION_SQL, {"uid": user_id}):
            possedees[ligne.cle] = int(ligne.exemplaires or 0)
            if ligne.sans_edition:
                sans_edition[ligne.cle] = int(ligne.sans_edition)

        engagees: dict[str, dict[str, int]] = {}
        for ligne in session.execute(_ENGAGEMENT_SQL, {"uid": user_id}):
            engagees.setdefault(ligne.cle, {})[ligne.deck_id] = int(ligne.exemplaires or 0)

        return cls(possedees, engagees, sans_edition,
                   cartes_des_extensions(session, extensions_ouvertes(session, user_id)))

    @property
    def renseignee(self) -> bool:
        """Au moins une carte est enregistrée.

        Une collection vide ne dit pas que l'utilisateur n'a rien : il ne l'a
        peut-être pas encore saisie. Ses cartes ne sont alors ni possédées ni
        absentes — on n'en sait rien.
        """
        return bool(self._possedees)

    def faits(self, nom: str | None) -> Faits:
        """Les faits d'une carte, citée sous l'une ou l'autre de ses écritures."""
        return self._faits(cle(nom))

    def _faits(self, k: str) -> Faits:
        decks = self._engagees.get(k, {})
        return Faits(
            possedees=self._possedees.get(k, 0),
            utilisees=sum(decks.values()),
            supposee=k in self._supposees,
            sans_edition=self._sans_edition.get(k, 0),
            collection_renseignee=self.renseignee,
            nb_decks=len(decks),
        )

    def champs(self, nom: str | None, deck_id: str | None = None) -> dict[str, Any]:
        """Les champs d'API d'une carte (voir Faits.champs).

        Avec `deck_id`, `deck_quantity` dit combien ce deck en cite : l'écran
        n'a plus à comparer des noms, dont les deux écritures d'une carte
        recto verso.
        """
        champs = self.faits(nom).champs()
        if deck_id is not None:
            champs["deck_quantity"] = self._engagees.get(cle(nom), {}).get(deck_id, 0)
        return champs

    def completer(self, cartes: list[dict], nom: str = "card_name",
                  deck_id: str | None = None) -> list[dict]:
        """Ajoute leurs champs de disponibilité à des cartes déjà décrites."""
        for carte in cartes:
            carte.update(self.champs(carte.get(nom), deck_id))
        return cartes

    def decks(self, nom: str | None) -> dict[str, int]:
        """{deck_id: exemplaires} des decks qui citent la carte."""
        return dict(self._engagees.get(cle(nom), {}))

    def cartes_du_deck(self, deck_id: str) -> set[str]:
        """Clés des cartes que cite un deck."""
        return {k for k, decks in self._engagees.items() if deck_id in decks}

    def utilisables(self) -> dict[str, Faits]:
        """{clé: faits} de toutes les cartes qui peuvent rejoindre un deck sans achat."""
        cles = self._possedees.keys() | self._supposees.keys()
        faits = {k: self._faits(k) for k in cles}
        return {k: f for k, f in faits.items() if f.utilisable}

    def cles_de_statut(self, statut: str) -> list[str]:
        """Clés des cartes possédées qui portent ce statut (libre ou utilisée)."""
        return [k for k in self._possedees if self._faits(k).statut == statut]

    def cles_en_deck(self, en_deck: bool) -> list[str]:
        """Clés des cartes possédées qu'un deck cite, ou qu'aucun ne cite."""
        return [k for k in self._possedees if (k in self._engagees) is en_deck]

    def bilan(self) -> dict[str, int]:
        """Nombre de cartes différentes par situation, et éditions à préciser.

        `idle` ne compte que les cartes possédées qu'aucun deck ne cite :
        « libre » en compte d'autres, jouées dont il reste un exemplaire.
        """
        statuts = [self._faits(k).statut for k in self._possedees]
        return {
            "cards": len(self._possedees),
            "free": statuts.count(LIBRE),
            "taken": statuts.count(UTILISEE),
            "idle": len(self.cles_en_deck(False)),
            "assumed": sum(1 for k in self._supposees if k not in self._possedees),
            "unknown_printing": sum(self._sans_edition.values()),
        }

    def possedees(self) -> dict[str, int]:
        """{clé: exemplaires} de la collection."""
        return dict(self._possedees)

    def supposees(self) -> dict[str, str]:
        """{clé: nom} des cartes supposées, confirmées ou non par ailleurs."""
        return dict(self._supposees)
