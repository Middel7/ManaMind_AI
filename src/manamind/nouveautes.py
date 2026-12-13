"""Nouvelles cartes jouées avec un commandant.

Une carte est « nouvelle » quand sa toute première impression date de moins de
six mois (ou n'est pas encore sortie : les decks publics adoptent les cartes
dès leur annonce).

Une carte récente ne peut figurer que dans les decks modifiés depuis sa
sortie. Ses deux mesures se rapportent donc à ces decks-là seulement :

- l'inclusion : part des decks du commandant, touchés depuis la sortie, qui la
  jouent ;
- le lift : cette inclusion, divisée par sa part dans les decks « potentiels »,
  ceux de tous les commandants dont l'identité couleur l'admet, touchés depuis
  sa sortie. Un lift de 5 dit qu'elle est cinq fois plus jouée avec ce
  commandant qu'ailleurs, là où elle aurait pu l'être.

Les décomptes de decks par jour viennent de deck_stat_commander_daily, remplie
avec les statistiques (scripts/mox_to_stats.py).
"""
from __future__ import annotations

import re
from bisect import bisect_left
from datetime import date, timedelta

from .commanders import is_commander

# Fenêtre de nouveauté, en mois, comptée depuis la première impression.
FENETRE_MOIS = 6
# Part minimale des decks récents du commandant qui jouent la carte, en %.
INCLUSION_MIN = 1.0
# Les decks publics adoptent une carte dès son annonce, quelques semaines avant
# sa sortie : les decks touchés pendant ces semaines comptent comme potentiels.
AVANT_SORTIE = timedelta(days=28)
# Profondeur du décompte quotidien : la fenêtre, plus la saison d'annonces,
# plus une marge.
JOURS_RETENUS = 400
BASIC_LANDS = {"Island", "Plains", "Swamp", "Mountain", "Forest", "Wastes"}

_PARTS = re.compile(r" & | / ")


# ── Remplissage (poste de travail, avec les statistiques) ────────────────────

def refresh_daily(session, commander: str) -> None:
    """Réécrit le décompte quotidien des decks de ce commandant.

    Un deck compte au jour de sa dernière modification. Seuls les
    JOURS_RETENUS derniers jours sont gardés.
    """
    from sqlalchemy import text
    session.execute(text("DELETE FROM deck_stat_commander_daily WHERE commander = :cmd"),
                    {"cmd": commander})
    session.execute(text("""
        INSERT INTO deck_stat_commander_daily (commander, day, decks)
        SELECT :cmd, day, COUNT(*)
        FROM (
            SELECT deck_id, MAX(date_modified)::date AS day
            FROM deck_cards
            WHERE commander = :cmd
            GROUP BY deck_id
        ) d
        WHERE day >= CURRENT_DATE - :jours
        GROUP BY day
    """), {"cmd": commander, "jours": JOURS_RETENUS})


# ── Calculs purs ─────────────────────────────────────────────────────────────

class Jours:
    """Decks par jour, pour compter ceux modifiés depuis une date."""

    def __init__(self, par_jour: dict[date, int] | None = None):
        items = sorted((par_jour or {}).items())
        self.jours = [d for d, _ in items]
        # suffixes[i] = decks des jours i et suivants
        self.suffixes = [0] * (len(items) + 1)
        for i in range(len(items) - 1, -1, -1):
            self.suffixes[i] = self.suffixes[i + 1] + items[i][1]

    def depuis(self, debut: date) -> int:
        return self.suffixes[bisect_left(self.jours, debut)]


def debut_potentiel(premiere_sortie: date) -> date:
    """Premier jour où un deck a pu jouer la carte."""
    return premiere_sortie - AVANT_SORTIE


def decks_potentiels(par_identite: dict[frozenset, Jours], identite: set[str],
                     debut: date) -> int:
    """Decks, tous commandants confondus, qui pouvaient jouer la carte :
    identité couleur qui la contient, modifiés depuis `debut`."""
    return sum(jours.depuis(debut) for ci, jours in par_identite.items()
               if identite <= ci)


def mesurer(decks_carte: int, decks_commandant: int,
            decks_carte_partout: int, potentiels: int,
            ponderation: float = 1.0) -> tuple[float, float | None]:
    """(inclusion en %, lift) d'une carte récente chez un commandant.

    `ponderation` reporte la décote des précons (taux pondéré sur taux brut,
    tel que deck_stat_commander le calcule) : une carte de la boîte, que les
    listes sorties telles quelles jouent toutes, n'en sort pas en tête.
    """
    # Une date de modification mal renseignee peut laisser un deck qui joue la
    # carte hors du decompte : le plancher garde le taux sous 100 %.
    decks_commandant = max(decks_commandant, decks_carte)
    if decks_commandant <= 0:
        return 0.0, None
    inclusion = decks_carte / decks_commandant * 100 * ponderation
    # Les decks qui jouent la carte sont, par construction, des decks
    # potentiels : le plancher evite un taux superieur a 100 %.
    potentiels = max(potentiels, decks_carte_partout)
    if not potentiels or not decks_carte_partout:
        return inclusion, None
    ailleurs = decks_carte_partout / potentiels * 100
    return inclusion, round(inclusion / ailleurs, 2)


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


def _cartes_recentes(session) -> dict[str, tuple[date, set[str]]]:
    """{nom normalisé: (première sortie, identité couleur)} des cartes récentes."""
    from sqlalchemy import text

    def calcul():
        rows = session.execute(text("""
            SELECT sc.normalized_name, MIN(p.released_at) AS sortie,
                   MIN(CAST(sc.color_identity AS TEXT)) AS ci
            FROM scryfall_cards sc
            JOIN scryfall_card_printings p ON p.card_id = sc.id
            GROUP BY sc.normalized_name
            HAVING MIN(p.released_at) >= CURRENT_DATE - make_interval(months => :mois)
        """), {"mois": FENETRE_MOIS}).fetchall()
        return {r.normalized_name: (r.sortie, set(re.findall(r"[WUBRGC]", r.ci or "")))
                for r in rows if r.normalized_name}
    return _du_jour("recentes", calcul)


def _identites_commandants(session) -> dict[str, frozenset]:
    """Identité couleur de chaque commandant des statistiques.

    Un nom fait de deux commandants (« A & B ») réunit leurs deux identités ;
    un recto-verso n'est cité que par sa face avant. Un nom qu'aucune carte ne
    résout (saisie parasite d'un deck public) est écarté.
    """
    from sqlalchemy import text

    def calcul():
        noms = [r[0] for r in session.execute(text(
            "SELECT DISTINCT commander FROM deck_stat_commander_daily"))]
        parts = {n: [p.strip().lower() for p in _PARTS.split(n)] for n in noms}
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
        return {n: frozenset().union(*(ci[p] for p in ps))
                for n, ps in parts.items() if all(p in ci for p in ps)}
    return _du_jour("identites", calcul)


def _jours_par_identite(session) -> dict[frozenset, Jours]:
    """Decks par jour, regroupés par identité couleur du commandant."""
    from sqlalchemy import text

    def calcul():
        identites = _identites_commandants(session)
        cumul: dict[frozenset, dict[date, int]] = {}
        for commander, day, decks in session.execute(text(
                "SELECT commander, day, decks FROM deck_stat_commander_daily")):
            ci = identites.get(commander)
            if ci is None:
                continue
            jours = cumul.setdefault(ci, {})
            jours[day] = jours.get(day, 0) + decks
        return {ci: Jours(j) for ci, j in cumul.items()}
    return _du_jour("par_identite", calcul)


# ── Lecture ──────────────────────────────────────────────────────────────────

def nouvelles_cartes(session, commander: str) -> list[dict]:
    """Nouvelles cartes jouées par plus de INCLUSION_MIN % des decks récents
    de ce commandant, de la plus incluse à la moins incluse."""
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
            SELECT dsc.commander, dsc.card_name, dsc.decks_with_card,
                   dsc.total_decks, dsc.inclusion_rate,
                   mm_normalize_name(dsc.card_name) AS norm
            FROM deck_stat_commander dsc
            WHERE {clause}
              AND mm_normalize_name(dsc.card_name) = ANY(CAST(:recentes AS TEXT[]))
        """), {"cmd": commander, "recentes": list(recentes)}).fetchall()
        if rows:
            break
    if not rows:
        return []

    nom_exact = rows[0].commander
    # Decks qui jouent la carte, tous commandants confondus. deck_stat_global
    # le dit aussi, mais elle n'est recalculee qu'avec un recalcul complet : une
    # carte sortie depuis y paraissait dans une poignee de decks, et son lift
    # s'envolait. deck_stat_commander, elle, suit chaque scrape.
    partout = dict(session.execute(text("""
        SELECT card_name, SUM(decks_with_card)
        FROM deck_stat_commander
        WHERE card_name = ANY(:noms)
        GROUP BY card_name
    """), {"noms": [r.card_name for r in rows]}).fetchall())
    jours_cmd = Jours({r.day: r.decks for r in session.execute(text(
        "SELECT day, decks FROM deck_stat_commander_daily WHERE commander = :cmd"),
        {"cmd": nom_exact})})
    par_identite = _jours_par_identite(session)

    out = []
    for r in rows:
        if r.card_name in BASIC_LANDS or is_commander(commander, r.card_name):
            continue
        sortie, identite = recentes[r.norm]
        debut = debut_potentiel(sortie)
        brut = (r.decks_with_card or 0) / (r.total_decks or 1) * 100
        inclusion, lift = mesurer(
            int(r.decks_with_card or 0), jours_cmd.depuis(debut),
            int(partout.get(r.card_name) or 0), decks_potentiels(par_identite, identite, debut),
            ponderation=min(1.0, float(r.inclusion_rate or 0) / brut) if brut else 1.0)
        if inclusion <= INCLUSION_MIN:
            continue
        out.append({
            "card_name": r.card_name,
            "decks": int(r.decks_with_card or 0),
            "inclusion_rate": round(inclusion, 2),
            "lift": lift,
            "released_at": sortie.isoformat(),
        })
    out.sort(key=lambda e: (-e["inclusion_rate"], e["card_name"]))
    return out
