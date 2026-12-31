"""Bracket Commander d'un deck : plancher calculé, et choix du joueur.

Règles de la mise à jour du 14 décembre 2026 (brackets toujours en bêta) :
1 Exhibition, 2 Battlecruiser, 3 Clash, 4 High-Power, 5 Unlimited. Elles
fixent un plancher — une carte interdite en dessous d'un niveau y fait monter
le deck — mais pas le niveau lui-même, qui dépend aussi de l'intention du
joueur. Le calcul ne donne donc que ce plancher, en partant du bracket 2 : le
1 ne se déduit pas d'une liste, seul le joueur peut le choisir.

Critères tenus :
- Game Changers (indicateur Scryfall `game_changer`) : 1 à 3 → 3, 4 à 6 → 4,
  au-delà → 5 ;
- mana rapide permanent, une catégorie des Game Changers : interdit en 3,
  1 à 3 cartes → 4, au-delà → 5 ;
- destruction massive de terrains : interdite jusqu'au 4, une carte → 5 ;
- tours supplémentaires : la règle parle d'intention d'en prendre plusieurs ;
  comme Wizards, on la lit « une carte au plus » jusqu'au 3, deux cartes → 4 ;
- combos à deux cartes qui mènent à une boucle, un verrou ou une victoire :
  interdits jusqu'au 3 → 4, ou 5 si le combo détruit les terrains en masse.
  `manamind.combos` dit lesquels comptent, et lesquels restent une possibilité.

La règle vise les combos que le joueur a voulus, ce qu'une liste ne dit pas :
le choix manuel reste là pour en décider.

Les decks récupérés en masse (`bracket_from_names`) se calculent sans les
combos : leur bracket n'est montré sur aucun écran.
"""

from __future__ import annotations

import time
from collections.abc import Iterable

from sqlalchemy import text

from manamind.combos import DECK_NAMES_SQL, deck_combos

BRACKETS = (1, 2, 3, 4, 5)

BRACKET_NAMES = {
    1: "Exhibition", 2: "Battlecruiser", 3: "Clash", 4: "High-Power", 5: "Unlimited",
}

# Game Changers admis : 3 au bracket 3, 6 au bracket 4.
MAX_GAME_CHANGERS_B3 = 3
MAX_GAME_CHANGERS_B4 = 6
# Mana rapide permanent admis au bracket 4 ; le 3 n'en admet aucun.
MAX_FAST_MANA_B4 = 3
# Au-delà d'une carte de tour supplémentaire, on suppose l'intention d'en
# prendre plusieurs : la liste seule ne dit pas si elles s'enchaînent.
MAX_EXTRA_TURNS_B3 = 1

# Catégorie « Permanent Fast Mana » de la liste officielle des Game Changers.
_FAST_MANA_NAMES = (
    "Ancient Tomb", "Chrome Mox", "Gaea's Cradle", "Gemstone Caverns",
    "Grim Monolith", "Lion's Eye Diamond", "Mana Vault", "Mishra's Workshop",
    "Mox Amber", "Mox Diamond", "Mox Opal", "Serra's Sanctum",
)
FAST_MANA = frozenset(name.lower() for name in _FAST_MANA_NAMES)

# Destruction massive de terrains, au sens du système de brackets : détruire,
# exiler ou renvoyer la plupart des terrains, ou empêcher durablement qu'ils se
# dégagent ou produisent le mana voulu. L'étiquette Scryfall « mass land
# denial » ne sert pas : elle n'est posée que sur une partie du catalogue, et
# range parmi ces cartes Liliana of the Veil ou Harbinger of the Seas.
MASS_LAND_DENIAL = frozenset(name.lower() for name in (
    "Acid Rain", "Apocalypse", "Armageddon", "Back to Basics",
    "Bearer of the Heavens", "Blood Moon", "Boil", "Boiling Seas",
    "Burning Sands", "Catastrophe", "Choke", "Contamination", "Death Cloud",
    "Decree of Annihilation", "Desolation Angel", "Destructive Flow",
    "Devastating Dreams", "Devastation", "Epicenter", "Fall of the Thran",
    "Flashfires", "Global Ruin", "Hokori, Dust Drinker", "Impending Disaster",
    "Infernal Darkness", "Jokulhaups", "Keldon Firebombers", "Magus of the Moon",
    "Mana Vortex", "Myojin of Infinite Rage", "Obliterate", "Ravages of War",
    "Razia's Purification", "Realm Razer", "Rising Waters", "Ritual of Subdual",
    "Ruination", "Static Orb", "Stasis", "Sunder", "Tectonic Break",
    "Thoughts of Ruin", "Tsunami", "Wildfire", "Winter Moon", "Winter Orb",
    "Worldfire", "Worldpurge", "Worldslayer",
))

# Repère les cartes qui donnent un tour supplémentaire d'après leur texte,
# disponible pour tout le catalogue. « Players can't take extra turns »
# (Stranglehold) n'y répond pas : il y faut un article avant « extra ».
_EXTRA_TURN_RE = r"takes? (an|one|two|three|x|that many) extra turns?"
# Cartes dont le texte répond au motif sans donner de tour à leur joueur :
# le tour revient à un adversaire, ou la carte est un plan, hors deck.
EXTRA_TURN_EXCLUDED = frozenset(name.lower() for name in (
    "Eon Frolicker", "Emrakul, the Promised End", "Otaria",
))

FLAG_KEYS = ("game_changers", "fast_mana", "mass_land_denial", "extra_turns")


def computed_bracket(game_changers: int, fast_mana: int, mass_land_denial: int,
                     extra_turns: int, two_card_combos: int = 0) -> int:
    """Plancher de bracket d'après les comptes de cartes sensibles et de combos.

    Le mana rapide permanent fait partie des Game Changers : une carte de
    cette catégorie compte dans les deux.
    """
    if (mass_land_denial or game_changers > MAX_GAME_CHANGERS_B4
            or fast_mana > MAX_FAST_MANA_B4):
        return 5
    if (game_changers > MAX_GAME_CHANGERS_B3 or fast_mana
            or extra_turns > MAX_EXTRA_TURNS_B3 or two_card_combos):
        return 4
    if game_changers:
        return 3
    return 2


def _front(name: str) -> str:
    return name.split(" // ", 1)[0].lower()


def deck_flags(session, user_id: int, deck_id: str | None = None) -> dict[str, dict]:
    """Cartes sensibles de chaque deck de l'utilisateur, ou d'un seul.

    Renvoie, par deck, les noms de ses Game Changers, de ses cartes de
    mana rapide permanent, de ses cartes de destruction massive de terrains
    et de ses tours supplémentaires. Un deck sans aucune de ces cartes est
    absent du résultat.
    """
    # Les noms du deck sont normalisés une seule fois dans le CTE : la jointure
    # sur la colonne normalized_name reste alors un hash join.
    rows = session.execute(text(f"""
        WITH names AS ({DECK_NAMES_SQL}),
        matched AS (
            SELECT n.deck_id, n.card_name, c.game_changer, c.oracle_text
            FROM names n
            JOIN scryfall_cards c ON c.normalized_name = n.nn
            UNION ALL
            -- « Tergrid, God of Fright » seule est la carte à deux faces. Le
            -- repli s'en tient aux Game Changers, qu'un index désigne : aucune
            -- carte à deux faces ne donne de tour supplémentaire.
            SELECT n.deck_id, n.card_name, c.game_changer, c.oracle_text
            FROM names n
            JOIN scryfall_cards c ON split_part(c.normalized_name, ' // ', 1) = n.nn
            WHERE c.game_changer AND c.normalized_name LIKE '% // %'
        )
        SELECT deck_id, card_name,
               bool_or(COALESCE(game_changer, false)) AS game_changer,
               bool_or(COALESCE(oracle_text, '') ~* :extra) AS extra_turn,
               lower(split_part(card_name, ' // ', 1)) = ANY(:mld) AS land_denial
        FROM matched
        GROUP BY deck_id, card_name
        HAVING bool_or(COALESCE(game_changer, false))
            OR bool_or(COALESCE(oracle_text, '') ~* :extra)
            OR lower(split_part(card_name, ' // ', 1)) = ANY(:mld)
        ORDER BY card_name
    """), {"uid": user_id, "did": deck_id, "extra": _EXTRA_TURN_RE,
           "mld": sorted(MASS_LAND_DENIAL)}).fetchall()

    flags: dict[str, dict] = {}
    seen: set[tuple[str, str]] = set()
    for row in rows:
        front = _front(row.card_name)
        extra = row.extra_turn and front not in EXTRA_TURN_EXCLUDED
        if not (row.game_changer or row.land_denial or extra):
            continue
        # Le commandant s'écrit parfois autrement que dans la liste : une face
        # ici, deux là. C'est la même carte, elle ne compte qu'une fois.
        if (row.deck_id, front) in seen:
            continue
        seen.add((row.deck_id, front))
        entry = flags.setdefault(row.deck_id, {key: [] for key in FLAG_KEYS})
        if row.game_changer:
            entry["game_changers"].append(row.card_name)
            if front in FAST_MANA:
                entry["fast_mana"].append(row.card_name)
        if row.land_denial:
            entry["mass_land_denial"].append(row.card_name)
        if extra:
            entry["extra_turns"].append(row.card_name)
    return flags


def manual_brackets(session, user_id: int) -> dict[str, int]:
    """Brackets choisis à la main par l'utilisateur, par deck."""
    rows = session.execute(text("""
        SELECT deck_id, bracket FROM user_deck_bracket WHERE user_id = :uid
    """), {"uid": user_id}).fetchall()
    return {row.deck_id: int(row.bracket) for row in rows}


def bracket_summary(flags: dict | None, manual: int | None, *,
                    combos: dict | None = None, detail: bool = False) -> dict:
    """Bracket retenu pour un deck : le choix du joueur, sinon le calcul.

    `combos` est l'entrée du deck dans `deck_combos` ; seuls ses combos
    détectés comptent. Avec `detail`, la réponse porte de quoi expliquer le
    calcul : les cartes et les combos en cause, et dans `floors` le plancher que
    chaque critère imposerait à lui seul.
    """
    flags = flags or {key: [] for key in FLAG_KEYS}
    counts = {key: len(flags.get(key, [])) for key in FLAG_KEYS}
    detected = combos["detected"] if combos else []
    against_lands = sum(combo["nature"] == "land_denial" for combo in detected)

    computed = computed_bracket(
        **{**counts, "mass_land_denial": counts["mass_land_denial"] + against_lands},
        two_card_combos=len(detected))
    value = manual or computed
    summary = {
        "value": value,
        "name": BRACKET_NAMES[value],
        "computed": computed,
        "manual": manual is not None,
    }
    if detail:
        none = dict.fromkeys(FLAG_KEYS, 0)
        summary.update({key: flags.get(key, []) for key in FLAG_KEYS})
        summary["combos"] = combos
        summary["floors"] = {
            **{key: computed_bracket(**{**none, key: count}) for key, count in counts.items()},
            "combos": computed_bracket(**{**none, "mass_land_denial": against_lands},
                                       two_card_combos=len(detected)),
        }
    return summary


def deck_brackets(session, user_id: int, deck_ids: Iterable[str]) -> dict[str, dict]:
    """Le bracket de chacun de ces decks, tel que tous les écrans le montrent.

    La liste, le tableau de bord et la fiche (`bracket_detail`) passent par le
    même calcul : chacun le composait de son côté, et un critère ajouté à l'un
    aurait manqué aux autres.
    """
    flags = deck_flags(session, user_id)
    combos = deck_combos(session, user_id)
    manual = manual_brackets(session, user_id)
    return {deck_id: bracket_summary(flags.get(deck_id), manual.get(deck_id),
                                     combos=combos.get(deck_id))
            for deck_id in deck_ids}


def bracket_detail(session, user_id: int, deck_id: str) -> dict:
    """Le bracket d'un deck et ce qui l'explique, pour sa fiche."""
    return bracket_summary(
        deck_flags(session, user_id, deck_id).get(deck_id),
        manual_brackets(session, user_id).get(deck_id),
        combos=deck_combos(session, user_id, deck_id)[deck_id], detail=True)


def compatible_game_changers(session, identity: list[str],
                             commander: str | None = None) -> list[dict]:
    """Game Changers jouables sous cette identité de couleur.

    Triés par taux d'inclusion avec ce commandant quand il est connu, puis
    par nom : les plus joués à ses côtés d'abord.
    """
    rows = session.execute(text("""
        WITH gc AS (
            SELECT name, bool_or(name = ANY(:fast)) AS fast
            FROM scryfall_cards
            WHERE game_changer AND color_identity::text[] <@ CAST(:identity AS text[])
            GROUP BY name
        )
        SELECT gc.name, gc.fast, MAX(s.inclusion_rate) AS inclusion_rate
        FROM gc
        LEFT JOIN deck_stat_commander s
          ON s.commander = :commander AND s.card_name = gc.name
        GROUP BY gc.name, gc.fast
        ORDER BY MAX(s.inclusion_rate) DESC NULLS LAST, gc.name
    """), {"identity": [c.upper() for c in identity], "commander": commander or "",
           "fast": list(_FAST_MANA_NAMES)}).fetchall()
    return [{"card_name": r.name, "fast_mana": bool(r.fast),
             "inclusion_rate": float(r.inclusion_rate) if r.inclusion_rate is not None else None}
            for r in rows]


# ── Decks récupérés en masse ──────────────────────────────────────────────────

def sensitive_cards(conn) -> dict[str, frozenset[str]]:
    """Cartes sensibles du catalogue : nom en minuscules → critères touchés.

    Chaque carte paraît sous son nom complet et sous sa face avant, les deux
    formes que prennent les listes de decks. Sert aux decks récupérés, trop
    nombreux pour la requête par utilisateur de `deck_flags`.
    """
    rows = conn.execute(text("""
        SELECT name, bool_or(COALESCE(game_changer, false)) AS game_changer,
               bool_or(COALESCE(oracle_text, '') ~* :extra) AS extra_turn
        FROM scryfall_cards
        WHERE COALESCE(game_changer, false) OR COALESCE(oracle_text, '') ~* :extra
        GROUP BY name
    """), {"extra": _EXTRA_TURN_RE}).fetchall()
    cards: dict[str, set[str]] = {}
    for row in rows:
        keys: set[str] = set()
        if row.game_changer:
            keys.add("game_changers")
            if _front(row.name) in FAST_MANA:
                keys.add("fast_mana")
        if row.extra_turn and _front(row.name) not in EXTRA_TURN_EXCLUDED:
            keys.add("extra_turns")
        if keys:
            for name in {row.name.lower(), _front(row.name)}:
                cards.setdefault(name, set()).update(keys)
    for name in MASS_LAND_DENIAL:
        cards.setdefault(name, set()).add("mass_land_denial")
    return {name: frozenset(keys) for name, keys in cards.items()}


def bracket_from_names(names, sensitive: dict[str, frozenset[str]]) -> int:
    """Plancher de bracket d'une liste de noms de cartes, combos non comptés."""
    counts = dict.fromkeys(FLAG_KEYS, 0)
    for name in {n.lower() for n in names}:
        for key in sensitive.get(name, ()):
            counts[key] += 1
    return computed_bracket(*(counts[key] for key in FLAG_KEYS))


_CACHE: dict = {}
_CACHE_TTL_S = 6 * 3600


def cached_sensitive_cards(engine) -> dict[str, frozenset[str]] | None:
    """`sensitive_cards`, relue toutes les six heures ; None sans catalogue."""
    if _CACHE and time.monotonic() - _CACHE["at"] < _CACHE_TTL_S:
        return _CACHE["cards"]
    try:
        with engine.connect() as conn:
            cards = sensitive_cards(conn)
    except Exception:
        return None
    _CACHE.update(cards=cards, at=time.monotonic())
    return cards
