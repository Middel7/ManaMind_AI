from __future__ import annotations

import json
from pathlib import Path

from .card_commander_matcher import referentiel
from .commanders import commander_spellings, split_commanders
from .diagnostic_deck import DECKS_MIN
from .disponibilite import Inventaire, cle

ROOT = Path(__file__).resolve().parents[2]
DECKLISTS_DIR = ROOT / "data" / "Decklists"
TYPE_AVERAGES_CACHE = ROOT / "data" / "stats" / "deck_type_averages.json"

CARD_TYPES = ["Land", "Creature", "Instant", "Sorcery", "Enchantment", "Artifact", "Planeswalker"]


# ── Normalisation ─────────────────────────────────────────────────────────────

def _normalize(name: str) -> str:
    """Clé de comparaison d'un nom de carte (voir disponibilite.cle).

    Une carte recto-verso s'écrit « A // B » dans une decklist et « A » dans
    les statistiques d'inclusion : comparer les deux écritures telles quelles
    les tenait pour deux cartes différentes. L'écran « Améliorer » proposait
    ainsi d'ajouter des cartes déjà présentes dans le deck, et leurs
    exemplaires passaient pour libres alors qu'ils étaient engagés.
    """
    return cle(name)


def _cmd_norms(commander_name: str) -> set[str]:
    """Retourne l'ensemble des noms normalisés pour un commandant (gère Partner 'A & B')."""
    return {_normalize(n) for n in commander_spellings(commander_name)}


def _cmd_freq_db(commander_name: str) -> dict[str, dict]:
    """
    Retourne { card_norm: {card_name, inclusion_rate, decks_with_card, total_decks} }
    depuis PostgreSQL pour un commandant.
    Pour les Partner ("A & B"), les decks de la paire dès qu'il y en a assez pour
    comparer, comme dans « Améliorer » ; sinon le jeu de decks le plus fourni,
    le sien ou celui d'une moitié.

    Une carte dont les statistiques écrivent mal le nom prend celui du catalogue :
    sans cela, ni le deck ni la collection ne la reconnaissent.
    """
    from sqlalchemy import text as _text
    from manamind.db.engine import SessionLocal as _SessionLocal

    corrections = referentiel().corrections
    best_total = -1
    best_data: dict[str, dict] = {}

    with _SessionLocal() as session:
        for name in commander_spellings(commander_name):
            rows = session.execute(
                _text("""
                    SELECT card_name, inclusion_rate, decks_with_card, total_decks
                    FROM deck_stat_commander
                    WHERE commander = :cmd
                """),
                {"cmd": name},
            ).fetchall()
            if not rows:
                continue
            total = rows[0].total_decks
            if total > best_total:
                best_total = total
                best_data = {}
                for r in rows:
                    card_name = corrections.get(r.card_name, r.card_name)
                    key = _normalize(card_name)
                    # « Anger » et « ANGER » sont la même carte. La dernière lue
                    # l'emportait : 0,4 % au lieu de 80 %.
                    if key in best_data and best_data[key]["inclusion_rate"] >= r.inclusion_rate:
                        continue
                    best_data[key] = {
                        "card_name":       card_name,
                        "inclusion_rate":  r.inclusion_rate,
                        "decks_with_card": r.decks_with_card,
                        "total_decks":     r.total_decks,
                    }
                if total >= DECKS_MIN and len(split_commanders(name)) > 1:
                    break

    return best_data


# ── Cartes de la collection utiles à un deck ──────────────────────────────────

def suggest_from_collection_for_user(user_id: int, top_n: int = 40, commander_filter: str | None = None) -> dict:
    """Les cartes de la collection les plus jouées avec l'un de vos commandants.

    Les cartes proposées peuvent rejoindre un deck sans achat : un exemplaire
    libre, ou une carte supposée par les extensions ouvertes qu'aucun deck
    n'emploie. La règle vit dans manamind.disponibilite.
    """
    from manamind.user_decks import load_config_for_user
    from manamind.db.engine import SessionLocal

    with SessionLocal() as sess:
        inventaire = Inventaire.charger(sess, user_id)

    # Tous les decks servent a mesurer ce qui est deja engage : filtrer avant
    # ce calcul faisait passer pour libre une carte jouee dans un autre deck.
    all_decks = load_config_for_user(user_id)

    deck_cards_index: dict[str, set[str]] = {}
    for deck in all_decks:
        commander = deck.get("commander", "")
        if commander:
            deck_cards_index.setdefault(_normalize(commander), set()).update(
                inventaire.cartes_du_deck(deck["deck_id"]))

    # Le filtre ne joue qu'apres : il choisit les commandants a analyser.
    decks_cfg = all_decks
    if commander_filter:
        decks_cfg = [d for d in all_decks
                     if _normalize(d.get("commander", "")) == _normalize(commander_filter)]
        # Aucun deck ne porte ce commandant : c'est le cas normal de l'ecran de
        # creation, ou l'on choisit un commandant qu'on ne joue pas encore. Sans
        # cette ligne, la boucle ci-dessous ne tournait sur rien et l'ecran
        # annoncait « aucune carte de votre collection ne ressort », alors que
        # la collection et les statistiques du commandant etaient la.
        if not decks_cfg:
            decks_cfg = [{"commander": commander_filter}]

    available = inventaire.utilisables()

    best_per_card: dict[str, dict] = {}
    for deck in decks_cfg:
        commander = deck.get("commander", "")
        if not commander:
            continue
        cmd_norm = _normalize(commander)
        cmd_cards = _cmd_freq_db(commander)
        if not cmd_cards:
            continue
        this_deck = deck_cards_index.get(cmd_norm, set())
        this_cmd_norms = _cmd_norms(commander)
        for card_norm, faits in available.items():
            if card_norm in this_cmd_norms or card_norm in this_deck:
                continue
            if card_norm not in cmd_cards:
                continue
            data = cmd_cards[card_norm]
            ir = data["inclusion_rate"]
            existing = best_per_card.get(card_norm)
            if existing is None or ir > existing["inclusion_rate"]:
                best_per_card[card_norm] = {
                    "card_name":       data["card_name"],
                    "commander":       commander,
                    "inclusion_rate":  ir,
                    "decks_with_card": data["decks_with_card"],
                    "total_decks":     data["total_decks"],
                    "copies_owned":    faits.possedees,
                    "copies_used":     faits.utilisees,
                    # Zero exemplaire connu : la carte n'est que supposee.
                    "source":          "collection" if faits.possedees else "opened_sets",
                    **faits.champs(),
                }

    ranked = sorted(best_per_card.values(), key=lambda r: (-r["inclusion_rate"], r["card_name"]))
    return {
        "results": [{"rank": i + 1, **r} for i, r in enumerate(ranked[:top_n])],
        "stats": {
            "collection_size":    len(inventaire.possedees()),
            "available_cards":    len(available),
            "opened_sets_cards":  sum(1 for f in available.values() if not f.possedees),
            "commanders_checked": len(decks_cfg),
        },
    }


# ── Composition des decks par type ───────────────────────────────────────────

def _classify_card_type(type_line: str) -> str | None:
    """Retourne le premier type principal trouvé dans type_line, None si non classifiable."""
    tl = type_line or ""
    for t in CARD_TYPES:
        if t.lower() in tl.lower():
            return t
    return None


def _load_dfc_land_norms() -> set[str]:
    """
    Retourne tous les noms normalisés (complets et première partie) des cartes
    dont une face est un terrain : face sans mana_cost + type_line contenant 'Land',
    ou type_line de la carte contenant 'Land' sur l'une des parties (ex: 'Instant // Land').
    """
    result: set[str] = set()
    try:
        import sys as _sys
        _sys.path.insert(0, str(ROOT / "src"))
        from manamind.db.engine import SessionLocal as _SessionLocal
        from manamind.db.models.card import Card as _Card
        from manamind.db.models.card_face import CardFace as _CardFace
        from sqlalchemy import select as _select
        with _SessionLocal() as session:
            # Cartes avec une face-terrain (DFC classiques)
            stmt = (
                _select(_Card.normalized_name)
                .join(_CardFace, _CardFace.card_id == _Card.id)
                .where(
                    _CardFace.mana_cost.is_(None),
                    _CardFace.type_line.ilike("%Land%"),
                )
                .distinct()
            )
            for (norm,) in session.execute(stmt).all():
                result.add(norm)
                if "//" in norm:
                    result.add(norm.split("//")[0].strip())

            # MDFC dont le type_line global contient 'Land' sur l'une des parties
            # ex: 'Instant // Land', 'Sorcery // Land'
            stmt2 = (
                _select(_Card.normalized_name)
                .where(_Card.type_line.ilike("% // %land%"))
                .distinct()
            )
            for (norm,) in session.execute(stmt2).all():
                result.add(norm)
                if "//" in norm:
                    result.add(norm.split("//")[0].strip())
    except Exception:
        pass
    return result


def _load_card_type_map() -> dict[str, tuple[str, float | None]]:
    """
    Retourne { normalized_name: (type_principal, mana_value) } pour toutes les cartes de la DB.
    Pour les MDFC, indexe aussi par la première partie du nom.
    """
    try:
        import sys as _sys
        _sys.path.insert(0, str(ROOT / "src"))
        from manamind.db.engine import SessionLocal as _SessionLocal
        from manamind.db.models.card import Card as _Card
        from sqlalchemy import select as _select
        with _SessionLocal() as session:
            stmt = _select(_Card.normalized_name, _Card.type_line, _Card.mana_value)
            rows = session.execute(stmt).all()
            result: dict[str, tuple[str, float | None]] = {}
            for norm, tl, mv in rows:
                if not norm or not tl:
                    continue
                t = _classify_card_type(tl)
                if t:
                    result[norm] = (t, mv)
                    if "//" in norm:
                        first = norm.split("//")[0].strip()
                        if first not in result:
                            result[first] = (t, mv)
            return result
    except Exception:
        return {}


def _count_types_in_deck(
    card_entries: list[tuple[str, int]],
    type_map: dict[str, tuple[str, float | None]],
    dfc_land_norms: set[str],
) -> tuple[dict[str, int], float | None]:
    """
    Compte le nombre de cartes par type et calcule le CMC moyen (hors terrains).
    Retourne (counts, avg_cmc).
    """
    counts: dict[str, int] = {t: 0 for t in CARD_TYPES}
    cmc_total = 0.0
    cmc_count = 0
    for name, qty in card_entries:
        norm = _normalize(name)
        if norm in dfc_land_norms:
            counts["Land"] += qty
            continue
        entry = type_map.get(norm)
        if entry:
            t, mv = entry
            counts[t] += qty
            if t != "Land" and mv is not None:
                cmc_total += mv * qty
                cmc_count += qty
    avg_cmc = round(cmc_total / cmc_count, 2) if cmc_count > 0 else None
    return counts, avg_cmc


def _compute_meta_averages(commander_name: str, type_map: dict[str, str], dfc_land_norms: set[str]) -> dict[str, float] | None:
    """
    Calcule les moyennes de composition par type pour un commandant
    à partir des CSVs dans data/Decklists/[commander]/.
    Retourne None si aucun decklist disponible.
    """
    cmd_dir = DECKLISTS_DIR / commander_name
    if not cmd_dir.exists():
        # Essai insensible à la casse + équivalence "&" / "+" pour les decks Partner
        try:
            name_lower = commander_name.lower()
            # Générer l'alternative avec l'autre séparateur Partner
            if " + " in name_lower:
                name_alt = name_lower.replace(" + ", " & ")
            else:
                name_alt = name_lower.replace(" & ", " + ")
            matches = [
                d for d in DECKLISTS_DIR.iterdir()
                if d.is_dir() and d.name.lower() in (name_lower, name_alt)
            ]
            if matches:
                cmd_dir = matches[0]
            else:
                return None
        except Exception:
            return None

    csv_files = list(cmd_dir.glob("*.csv"))
    if not csv_files:
        return None

    import csv as _csv
    totals: dict[str, float] = {t: 0.0 for t in CARD_TYPES}
    cmc_total = 0.0
    deck_count = 0

    for csv_file in csv_files:
        try:
            card_entries: list[tuple[str, int]] = []
            with open(csv_file, encoding="utf-8-sig", newline="") as f:
                reader = _csv.DictReader(f, delimiter=";")
                for row in reader:
                    name = (row.get("Card Name") or "").strip()
                    if name:
                        try:
                            qty = int(row.get("Quantity") or 1)
                        except (ValueError, TypeError):
                            qty = 1
                        card_entries.append((name, qty))
            if not card_entries:
                continue
            counts, avg_cmc = _count_types_in_deck(card_entries, type_map, dfc_land_norms)
            for t in CARD_TYPES:
                totals[t] += counts[t]
            if avg_cmc is not None:
                cmc_total += avg_cmc
            deck_count += 1
        except Exception:
            continue

    if deck_count == 0:
        return None

    result = {t: round(totals[t] / deck_count, 1) for t in CARD_TYPES}
    result["avg_cmc"] = round(cmc_total / deck_count, 2) if deck_count > 0 else None
    return result


def compute_deck_composition_for_user(user_id: int, commander_name: str) -> dict:
    """Le nombre de cartes de chaque type d'un deck, et sa moyenne chez les autres."""
    from manamind.user_decks import get_deck_cards
    entries = get_deck_cards(user_id, commander_name)
    if not entries:
        return {"commander": commander_name, "my_deck": None, "meta_avg": None, "meta_deck_count": 0, "error": "Deck introuvable"}

    type_map = _load_card_type_map()
    dfc_land_norms = _load_dfc_land_norms()
    cmd_norms_set = _cmd_norms(commander_name)
    my_card_entries = [(name, qty) for name, qty in entries if _normalize(name) not in cmd_norms_set]
    my_counts, my_avg_cmc = _count_types_in_deck(my_card_entries, type_map, dfc_land_norms)

    cache_data: dict = {}
    if TYPE_AVERAGES_CACHE.exists():
        try:
            cache_data = json.loads(TYPE_AVERAGES_CACHE.read_text(encoding="utf-8"))
        except Exception:
            pass
    cache_key = _normalize(commander_name)
    cached_entry = cache_data.get(cache_key)
    if cached_entry:
        meta_avg = cached_entry.get("avg")
        meta_deck_count = cached_entry.get("deck_count", 0)
    else:
        meta_avg = _compute_meta_averages(commander_name, type_map, dfc_land_norms)
        meta_deck_count = 0
        if meta_avg is not None:
            cache_data[cache_key] = {"avg": meta_avg, "deck_count": meta_deck_count}
            try:
                TYPE_AVERAGES_CACHE.parent.mkdir(parents=True, exist_ok=True)
                TYPE_AVERAGES_CACHE.write_text(json.dumps(cache_data, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                pass

    return {
        "commander":       commander_name,
        "my_deck":         my_counts,
        "my_avg_cmc":      my_avg_cmc,
        "meta_avg":        meta_avg,
        "meta_avg_cmc":    meta_avg.get("avg_cmc") if meta_avg else None,
        "meta_deck_count": meta_deck_count,
        "error":           None,
    }
