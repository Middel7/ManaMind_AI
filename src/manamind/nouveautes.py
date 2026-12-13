"""Nouvelles cartes jouées avec un commandant.

Une carte est « nouvelle » quand sa toute première impression date de moins de
six mois (ou n'est pas encore sortie : les decks publics adoptent les cartes
dès leur annonce). On garde celles que plus de 1 % des decks du commandant
jouent déjà.

Le lift dit combien de fois la carte est plus jouée avec ce commandant que
dans les decks « potentiels » : ceux de tous les commandants dont l'identité
couleur l'admet. Il se lit dans deck_stat_commander seule, que chaque scrape
tient à jour, sans attendre un recalcul des statistiques.

Les deux taux portent sur tous les decks, anciens compris, et non sur ceux
modifiés depuis la sortie de la carte. Les vieux decks diluent le numérateur
et le dénominateur dans la même mesure, et leur rapport n'en bouge guère :
mesuré sur Giada, ×63 au lieu de ×70 pour Seluma, ×6,6 au lieu de ×8,2 pour
Federation Outpost, dans le même ordre.
"""
from __future__ import annotations

import re
from datetime import date

from .commanders import is_commander

# Fenêtre de nouveauté, en mois, comptée depuis la première impression.
FENETRE_MOIS = 6
# Part minimale des decks du commandant qui jouent la carte, en %.
INCLUSION_MIN = 1.0
BASIC_LANDS = {"Island", "Plains", "Swamp", "Mountain", "Forest", "Wastes"}

_PARTS = re.compile(r" & | / ")


# ── Calculs purs ─────────────────────────────────────────────────────────────

def decks_potentiels(decks_par_identite: dict[frozenset, int], identite: set[str]) -> int:
    """Decks, tous commandants confondus, dont l'identité couleur admet la carte."""
    return sum(decks for ci, decks in decks_par_identite.items() if identite <= ci)


def lift(inclusion: float, decks_carte_partout: int, potentiels: int) -> float | None:
    """Inclusion chez ce commandant, rapportée à la part des decks potentiels
    qui jouent la carte."""
    # Les decks qui jouent la carte sont, par construction, des decks
    # potentiels : le plancher evite une part superieure a 100 %.
    potentiels = max(potentiels, decks_carte_partout)
    if not inclusion or not potentiels or not decks_carte_partout:
        return None
    return round(inclusion / (decks_carte_partout / potentiels * 100), 2)


# ── Données de référence, gardées pour la journée ────────────────────────────

_cache: dict[str, tuple[date, object]] = {}


def _du_jour(cle: str, calcul):
    today = date.today()
    hit = _cache.get(cle)
    if hit and hit[0] == today:
        return hit[1]
    valeur = calcul()
    _cache[cle] = (today, valeur)
    return valeur


def _cartes_recentes(session) -> dict[str, set[str]]:
    """{nom normalisé: identité couleur} des cartes récentes."""
    from sqlalchemy import text

    def calcul():
        rows = session.execute(text("""
            SELECT sc.normalized_name, MIN(CAST(sc.color_identity AS TEXT)) AS ci
            FROM scryfall_cards sc
            JOIN scryfall_card_printings p ON p.card_id = sc.id
            GROUP BY sc.normalized_name
            HAVING MIN(p.released_at) >= CURRENT_DATE - make_interval(months => :mois)
        """), {"mois": FENETRE_MOIS}).fetchall()
        return {r.normalized_name: set(re.findall(r"[WUBRGC]", r.ci or ""))
                for r in rows if r.normalized_name}
    return _du_jour("recentes", calcul)


def _decks_par_identite(session) -> dict[frozenset, int]:
    """Decks publics, regroupés par identité couleur de leur commandant.

    Le nombre de decks de chaque commandant se lit dans
    deck_stat_commander_curve (une ligne par commandant), réécrite avec ses
    taux d'inclusion à chaque scrape. Un nom fait de deux commandants
    (« A & B ») réunit leurs deux identités ; un recto-verso n'est cité que
    par sa face avant. Un nom qu'aucune carte ne résout (saisie parasite d'un
    deck public) est écarté.
    """
    from sqlalchemy import text

    def calcul():
        totaux = dict(session.execute(text(
            "SELECT commander, decks FROM deck_stat_commander_curve")).fetchall())
        parts = {n: [p.strip().lower() for p in _PARTS.split(n)] for n in totaux}
        toutes = sorted({p for ps in parts.values() for p in ps})
        ci = {r[0]: set(r[1] or []) for r in session.execute(text(
            "SELECT normalized_name, color_identity FROM scryfall_cards "
            "WHERE normalized_name = ANY(:n)"), {"n": toutes})}
        manquantes = [p for p in toutes if p not in ci]
        if manquantes:
            for r in session.execute(text("""
                SELECT split_part(normalized_name, ' // ', 1), color_identity
                FROM scryfall_cards
                WHERE split_part(normalized_name, ' // ', 1) = ANY(:n)
                  AND type_line NOT LIKE 'Card%'
            """), {"n": manquantes}):
                ci.setdefault(r[0], set(r[1] or []))
        out: dict[frozenset, int] = {}
        for nom, ps in parts.items():
            if all(p in ci for p in ps):
                cle = frozenset().union(*(ci[p] for p in ps))
                out[cle] = out.get(cle, 0) + int(totaux[nom] or 0)
        return out
    return _du_jour("par_identite", calcul)


# ── Lecture ──────────────────────────────────────────────────────────────────

def nouvelles_cartes(session, commander: str) -> list[dict]:
    """Nouvelles cartes jouées par plus de INCLUSION_MIN % des decks de ce
    commandant, de la plus incluse à la moins incluse."""
    from sqlalchemy import text
    recentes = _cartes_recentes(session)
    if not recentes:
        return []

    rows = []
    # Le nom du commandant vient de nos propres donnees : l'egalite exacte sert
    # l'index ; la comparaison souple ne sert qu'en repli.
    for clause in ("dsc.commander = :cmd",
                   "LOWER(TRIM(dsc.commander)) = LOWER(TRIM(:cmd))"):
        rows = session.execute(text(f"""
            SELECT dsc.card_name, dsc.decks_with_card, dsc.inclusion_rate,
                   mm_normalize_name(dsc.card_name) AS norm
            FROM deck_stat_commander dsc
            WHERE {clause}
              AND dsc.inclusion_rate > :min
              AND mm_normalize_name(dsc.card_name) = ANY(CAST(:recentes AS TEXT[]))
        """), {"cmd": commander, "min": INCLUSION_MIN,
               "recentes": list(recentes)}).fetchall()
        if rows:
            break
    if not rows:
        return []

    # Decks qui jouent la carte, tous commandants confondus. deck_stat_global
    # le dit aussi, mais elle n'est recalculee qu'avec un recalcul complet : une
    # carte sortie depuis y paraissait dans une poignee de decks, et son lift
    # s'envolait.
    partout = dict(session.execute(text("""
        SELECT card_name, SUM(decks_with_card)
        FROM deck_stat_commander
        WHERE card_name = ANY(:noms)
        GROUP BY card_name
    """), {"noms": [r.card_name for r in rows]}).fetchall())
    par_identite = _decks_par_identite(session)

    out = []
    for r in rows:
        if r.card_name in BASIC_LANDS or is_commander(commander, r.card_name):
            continue
        inclusion = float(r.inclusion_rate or 0)
        out.append({
            "card_name": r.card_name,
            "decks": int(r.decks_with_card or 0),
            "inclusion_rate": round(inclusion, 2),
            "lift": lift(inclusion, int(partout.get(r.card_name) or 0),
                         decks_potentiels(par_identite, recentes[r.norm])),
        })
    out.sort(key=lambda e: (-e["inclusion_rate"], e["card_name"]))
    return out
