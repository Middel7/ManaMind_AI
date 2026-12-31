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

Une carte se reconnaît à sa face avant, la seule que citent les statistiques.
Comparée sous son nom entier, « Bilbo, Luckwearer // … » n'était jamais
proposée, comme quarante autres cartes recto verso de l'année.
"""
from __future__ import annotations

import logging
import re
import threading
from collections import defaultdict
from collections.abc import Iterable
from datetime import date

from mtgdb.db.models.card import normalize_card_name
from sqlalchemy import text

from .commanders import SEPARATOR, is_commander, split_commanders
from .db.engine import SessionLocal

logger = logging.getLogger(__name__)

# Fenêtre de nouveauté, en mois, comptée depuis la première impression.
FENETRE_MOIS = 6
# Part minimale des decks du commandant qui jouent la carte, en %.
INCLUSION_MIN = 1.0

_PARTS = re.compile(r" & | / ")


# ── Calculs purs ─────────────────────────────────────────────────────────────

def compacte(nom: str | None) -> str:
    """Clé d'un nom cité par les statistiques : sa face avant, lettres et chiffres.

    Ces noms ont parfois perdu une espace (« Summon:Fenrir ») ou en ont gagné
    une (« Dr. Mc Coy ») : comparés tels quels, ils désignaient une carte que
    rien ne reconnaissait, ni le deck qui la joue ni la collection.
    """
    return "".join(c for c in normalize_card_name(nom or "").split("//")[0] if c.isalnum())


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


def ecritures(commandant: str) -> tuple[list[str], list[str]]:
    """Les noms sous lesquels les statistiques peuvent porter ce commandant.

    D'abord ceux qui le désignent en entier : tel quel, puis par ses seules
    faces avant (« Esika, God of the Tree // The Prismatic Bridge » y est rangé
    sous « Esika, God of the Tree »). Ensuite, pour une paire, ses moitiés.
    """
    moities = split_commanders(commandant)
    faces = [moitie.split(" // ")[0].strip() for moitie in moities]
    entiers = list(dict.fromkeys(
        nom.lower() for nom in (commandant.strip(), SEPARATOR.join(faces)) if nom))
    parts = list(dict.fromkeys(nom.lower() for nom in (*moities, *faces))) \
        if len(moities) > 1 else []
    return entiers, parts


def nouveautes_des_decks(decks: Iterable[dict], dans: dict[str, set[str]],
                         taux: dict[str, list[tuple[str, float]]],
                         recentes: dict[str, tuple[str, set[str]]],
                         seuil: float) -> list[dict]:
    """Les nouvelles cartes que jouent les commandants de ces decks et qui n'y sont pas.

    Une ligne par carte et par deck : chaque commandant qui joue la carte dans
    au moins `seuil` % de ses decks a la sienne, à son propre taux. C'est la
    liste de la page des achats, et le nombre que l'accueil annonce.

    `dans` donne les clés compactes des cartes de chaque deck, `taux` le
    résultat de `taux_par_commandant`.
    """
    lignes = []
    for deck in decks:
        vues = set(dans.get(deck["deck_id"], ()))
        for nom, part in taux.get(deck["commander"], ()):
            cle = compacte(nom)
            if (part < seuil or cle not in recentes or cle in vues
                    or is_commander(deck["commander"], nom)):
                continue
            # Une carte citée sous deux écritures n'a qu'une ligne par deck.
            vues.add(cle)
            lignes.append({
                "card_name": recentes[cle][0],
                "inclusion_rate": round(part, 1),
                "deck_id": deck["deck_id"], "deck_name": deck["name"],
                "commander": deck["commander"],
            })
    lignes.sort(key=lambda r: (-r["inclusion_rate"], r["card_name"], r["deck_name"]))
    return lignes


# ── Données de référence, gardées pour la journée ────────────────────────────

_cache: dict[str, tuple[date, object]] = {}
_en_cours: set[str] = set()
_verrou = threading.Lock()


def _du_jour(session, cle: str, calcul):
    """Une donnée de référence, relue une fois par jour.

    Le lendemain, celle de la veille sert encore pendant que la nouvelle se
    calcule à part : ces lectures prennent une seconde, plusieurs quand la base
    est froide, et c'est le premier visiteur du matin qui les attendait.
    """
    connue = _cache.get(cle)
    if connue is None:
        valeur = calcul(session)
        _cache[cle] = (date.today(), valeur)
        return valeur
    if connue[0] != date.today():
        with _verrou:
            libre = cle not in _en_cours
            _en_cours.add(cle)
        if libre:
            threading.Thread(target=_renouveler, args=(cle, calcul), daemon=True).start()
    return connue[1]


def _renouveler(cle: str, calcul) -> None:
    try:
        with SessionLocal() as session:
            _cache[cle] = (date.today(), calcul(session))
    except Exception:
        # La donnée de la veille reste servie ; la prochaine lecture réessaie.
        logger.exception("Référence du jour non relue : %s", cle)
    finally:
        with _verrou:
            _en_cours.discard(cle)


def _cartes_recentes(session) -> dict[str, tuple[str, set[str]]]:
    """{clé compacte: (nom officiel, identité couleur)} des cartes récentes.

    Les cartes d'art et les jetons reprennent le nom d'une carte sans en être
    une impression : « Cryptic Command // Cryptic Command » faisait passer
    Cryptic Command pour une nouveauté.
    """
    def calcul(session):
        # Les impressions d'abord regroupées par carte : par face, sur un nom
        # calculé, leur demi-million de lignes prenait deux fois plus de temps.
        rows = session.execute(text("""
            WITH sorties AS (
                SELECT card_id, MIN(released_at) AS premiere
                FROM scryfall_card_printings
                GROUP BY 1
            )
            SELECT split_part(sc.normalized_name, ' // ', 1) AS face,
                   MIN(sc.name) AS nom, MIN(CAST(sc.color_identity AS TEXT)) AS ci
            FROM scryfall_cards sc
            JOIN sorties s ON s.card_id = sc.id
            WHERE sc.type_line NOT LIKE 'Card%' AND sc.type_line NOT LIKE '%Token%'
            GROUP BY 1
            HAVING MIN(s.premiere) >= CURRENT_DATE - make_interval(months => :mois)
        """), {"mois": FENETRE_MOIS}).fetchall()
        return {compacte(r.face): (r.nom, set(re.findall(r"[WUBRGC]", r.ci or "")))
                for r in rows if compacte(r.face)}
    return _du_jour(session, "recentes", calcul)


def _decks_par_identite(session) -> dict[frozenset, int]:
    """Decks publics, regroupés par identité couleur de leur commandant.

    Le nombre de decks de chaque commandant se lit dans
    deck_stat_commander_curve (une ligne par commandant), réécrite avec ses
    taux d'inclusion à chaque scrape. Un nom fait de deux commandants
    (« A & B ») réunit leurs deux identités ; un recto-verso n'est cité que
    par sa face avant. Un nom qu'aucune carte ne résout (saisie parasite d'un
    deck public) est écarté.
    """
    def calcul(session):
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
    return _du_jour(session, "par_identite", calcul)


# ── Lecture ──────────────────────────────────────────────────────────────────

def commandants_connus(session, commandants: Iterable[str]) -> dict[str, str]:
    """{commandant d'un deck: son nom dans les statistiques}, sans ceux qu'elles ignorent.

    Une paire qu'aucun deck public ne réunit se lit sous celle de ses moitiés
    qui en compte le plus.
    """
    noms = {commandant: ecritures(commandant) for commandant in set(commandants) if commandant}
    # La courbe tient en une ligne par commandant : chercher un nom inconnu
    # dans deck_stat_commander en parcourait les six millions.
    lignes = session.execute(text("""
        SELECT commander, decks FROM deck_stat_commander_curve
        WHERE LOWER(commander) = ANY(CAST(:noms AS text[]))
    """), {"noms": sorted({n for entiers, parts in noms.values() for n in entiers + parts})})
    connus = {r.commander.lower(): (r.commander, int(r.decks or 0)) for r in lignes}
    trouves = {}
    for commandant, (entiers, parts) in noms.items():
        entier = next((n for n in entiers if n in connus), None)
        meilleur = entier or max((n for n in parts if n in connus),
                                 key=lambda n: connus[n][1], default=None)
        if meilleur:
            trouves[commandant] = connus[meilleur][0]
    return trouves


def taux_par_commandant(session, commandants: Iterable[str],
                        seuil: float) -> dict[str, list[tuple[str, float]]]:
    """{commandant d'un deck: [(carte, % de ses decks)]}, de la plus jouée à la moins jouée.

    Une seule lecture, quel que soit le nombre de decks du compte. Les taux
    sont arrondis au centième : c'est l'arrondi, et non la valeur brute, que
    l'on compare à un seuil, pour qu'une carte affichée à 7 % ne manque pas
    d'une liste qui commence à 7 %.
    """
    connus = commandants_connus(session, commandants)
    lus: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for r in session.execute(text("""
        SELECT commander, card_name, inclusion_rate
        FROM deck_stat_commander
        WHERE commander = ANY(CAST(:noms AS text[])) AND inclusion_rate >= :mini
        ORDER BY commander, inclusion_rate DESC, card_name
    """), {"noms": sorted(set(connus.values())), "mini": seuil - 0.05}):
        lus[r.commander].append((r.card_name, round(float(r.inclusion_rate), 2)))
    return {commandant: lus[nom] for commandant, nom in connus.items()}


def nouvelles_cartes(session, commander: str) -> list[dict]:
    """Nouvelles cartes jouées par plus de INCLUSION_MIN % des decks de ce
    commandant, de la plus incluse à la moins incluse."""
    recentes = _cartes_recentes(session)
    connu = commandants_connus(session, [commander]).get(commander)
    if not recentes or connu is None:
        return []

    retenues: dict[str, object] = {}
    for r in session.execute(text("""
        SELECT card_name, decks_with_card, inclusion_rate
        FROM deck_stat_commander
        WHERE commander = :cmd AND inclusion_rate > :min
        ORDER BY inclusion_rate DESC, card_name
    """), {"cmd": connu, "min": INCLUSION_MIN}):
        cle = compacte(r.card_name)
        if cle in recentes and not is_commander(commander, r.card_name):
            retenues.setdefault(cle, r)
    if not retenues:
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
    """), {"noms": [r.card_name for r in retenues.values()]}).fetchall())
    par_identite = _decks_par_identite(session)

    out = []
    for cle, r in retenues.items():
        nom, identite = recentes[cle]
        inclusion = float(r.inclusion_rate or 0)
        out.append({
            "card_name": nom,
            "decks": int(r.decks_with_card or 0),
            "inclusion_rate": round(inclusion, 2),
            "lift": lift(inclusion, int(partout.get(r.card_name) or 0),
                         decks_potentiels(par_identite, identite)),
        })
    out.sort(key=lambda e: (-e["inclusion_rate"], e["card_name"]))
    return out
