"""Nouvelles cartes jouées avec un commandant.

Une carte est « nouvelle » quand sa toute première impression date de moins de
trois mois (ou n'est pas encore sortie : les decks publics adoptent les cartes
dès leur annonce). On garde celles que les decks du commandant jouent déjà,
avec leur taux d'inclusion et leur écart à la moyenne de tous les decks.
"""
from __future__ import annotations

from datetime import date

from .commanders import is_commander

# Fenêtre de nouveauté, en mois, comptée depuis la première impression.
FENETRE_MOIS = 3
# En dessous, une carte jouée par un ou deux decks n'est qu'un essai isolé.
DECKS_MIN = 3
BASIC_LANDS = {"Island", "Plains", "Swamp", "Mountain", "Forest", "Wastes"}

# Les noms récents ne changent qu'avec le catalogue, une fois par jour au plus :
# les calculer coûte un parcours de toutes les impressions (~0,3 s), alors on
# les garde pour la journée.
_recents_du_jour: tuple[date, list[str]] | None = None


def _noms_recents(session) -> list[str]:
    """Noms normalisés des cartes dont la première impression est récente."""
    global _recents_du_jour
    today = date.today()
    if _recents_du_jour and _recents_du_jour[0] == today:
        return _recents_du_jour[1]
    from sqlalchemy import text
    rows = session.execute(text("""
        SELECT sc.normalized_name
        FROM scryfall_cards sc
        JOIN scryfall_card_printings p ON p.card_id = sc.id
        GROUP BY sc.normalized_name
        HAVING MIN(p.released_at) >= CURRENT_DATE - make_interval(months => :mois)
    """), {"mois": FENETRE_MOIS}).fetchall()
    noms = [r[0] for r in rows if r[0]]
    _recents_du_jour = (today, noms)
    return noms


def lift(inclusion_rate: float | None, global_frequency: float | None) -> float | None:
    """Combien de fois la carte est plus jouée avec ce commandant qu'ailleurs."""
    if not inclusion_rate or not global_frequency:
        return None
    return round(inclusion_rate / global_frequency, 2)


def mettre_en_forme(commander: str, rows) -> list[dict]:
    """Lignes SQL → entrées de l'API, commandant et terrains de base écartés."""
    out = []
    for r in rows:
        if r.card_name in BASIC_LANDS or is_commander(commander, r.card_name):
            continue
        rate = float(r.inclusion_rate or 0)
        out.append({
            "card_name": r.card_name,
            "decks": int(r.decks_with_card or 0),
            "total_decks": int(r.total_decks or 0),
            "inclusion_rate": round(rate, 2),
            "lift": lift(rate, float(r.global_frequency or 0)),
        })
    out.sort(key=lambda e: (-e["inclusion_rate"], e["card_name"]))
    return out


def nouvelles_cartes(session, commander: str) -> list[dict]:
    """Nouvelles cartes jouées par au moins DECKS_MIN decks de ce commandant."""
    from sqlalchemy import text
    recents = _noms_recents(session)
    if not recents:
        return []
    # Le nom du commandant vient de nos propres donnees : l'egalite exacte sert
    # l'index ; la comparaison souple ne sert qu'en repli.
    for clause in ("dsc.commander = :cmd",
                   "LOWER(TRIM(dsc.commander)) = LOWER(TRIM(:cmd))"):
        rows = session.execute(text(f"""
            SELECT dsc.card_name, dsc.decks_with_card, dsc.total_decks,
                   dsc.inclusion_rate, g.global_frequency
            FROM deck_stat_commander dsc
            LEFT JOIN deck_stat_global g
                   ON LOWER(BTRIM(g.card_name)) = LOWER(BTRIM(dsc.card_name))
            WHERE {clause}
              AND dsc.decks_with_card >= :min
              AND mm_normalize_name(dsc.card_name) = ANY(CAST(:recents AS TEXT[]))
        """), {"cmd": commander, "min": DECKS_MIN, "recents": recents}).fetchall()
        if rows:
            return mettre_en_forme(commander, rows)
    return []
