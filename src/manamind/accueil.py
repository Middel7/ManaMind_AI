"""Les gestes que l'accueil propose, calculés sur les données réelles du compte.

Une lecture des statistiques et une passe en mémoire pour tous les decks :
ouvrir l'accueil ne relance aucune analyse.

Un nombre annoncé est celui que montre la page où mène son lien. Chaque règle
n'est donc écrite qu'une fois : les decks auxquels on en compare un dans
`recommandations`, les nouvelles cartes dans `nouveautes`, les achats dans
`buylist`, la disponibilité dans `disponibilite`. La page des cartes inutilisées
appelle `cartes_utiles`, comme l'accueil.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Container, Iterable, Mapping
from typing import NamedTuple
from urllib.parse import quote

from sqlalchemy import text

from .buylist import SEUIL_NOUVEAUTES, _excluded, compute_buylist
from .db.engine import SessionLocal
from .disponibilite import LIBRE, Inventaire
from .nouveautes import (
    FENETRE_MOIS,
    _cartes_recentes,
    compacte,
    nouveautes_des_decks,
    taux_par_commandant,
)
from .recommandations import Referentiel, choisir_reference, meneurs, parties, referentiel
from .roles_deck import Carte, is_basic_land

# Part minimale des decks d'un commandant, en %, pour annoncer une carte libre
# comme une amélioration. À 10 %, presque tous les decks d'une grosse collection
# en avaient, et le nombre ne disait plus rien.
SEUIL_AMELIORATION = 20.0
# Une carte que rien n'emploie se signale plus tôt : elle n'est prise à personne.
SEUIL_INUTILISEE = 10.0

# Ce que l'accueil montre ; ses liens ouvrent le reste.
CARTES_PAR_DECK = 4
VIGNETTES = 6


# ── Calculs purs ─────────────────────────────────────────────────────────────

class Repere(NamedTuple):
    """Les decks publics auxquels se compare un deck."""

    commandant: str             # tel que les statistiques l'écrivent
    couleurs: frozenset[str]    # celles que le deck admet

    def admet(self, carte: Carte | None) -> bool:
        """La carte est connue, autorisée dans le format et dans les couleurs du deck."""
        return (carte is not None and carte.legale
                and (not self.couleurs or carte.identite <= self.couleurs))


def trouver_reperes(decks: Iterable[dict], dans: Mapping[str, set[str]],
                    base: Referentiel) -> dict[str, Repere]:
    """{deck_id: son repère}, celui de la page « Améliorer », où mènent les liens.

    Une paire rare s'y lit sous l'une de ses moitiés, et un commandant que
    presque personne ne joue ne se compare à rien : son deck est absent. Lire
    les statistiques sous le nom du commandant annonçait vingt cartes d'après
    trois decks, là où cette page n'en montre aucune.
    """
    trouves = {}
    for deck in decks:
        reference = choisir_reference(deck["commander"], dans[deck["deck_id"]], base.commandants)
        if not reference.fiable:
            continue
        nom = reference.commandant.nom
        tetes = meneurs(deck["commander"], base.cartes) | meneurs(nom, base.cartes)
        trouves[deck["deck_id"]] = Repere(nom, frozenset().union(
            *(base.cartes[cle].identite for cle in tetes if cle in base.cartes)))
    return trouves


def rapprocher(decks: Iterable[dict], dans: Mapping[str, set[str]],
               taux: Mapping[str, Iterable[tuple[str, float]]],
               cartes: Container[str], seuil: float) -> list[tuple[dict, str, float]]:
    """(deck, carte, % des decks comparés qui la jouent) des cartes qui lui iraient.

    `taux` se lit par deck, `cartes` et `dans` portent des clés compactes. Une
    carte déjà dans le deck et les terrains de base ne sont jamais proposés.
    """
    couples = []
    for deck in decks:
        vues = set(dans.get(deck["deck_id"], ()))
        for nom, part in taux.get(deck["deck_id"], ()):
            cle, part = compacte(nom), round(part, 1)
            if part < seuil or cle not in cartes or cle in vues or is_basic_land(nom):
                continue
            # Les statistiques citent parfois une carte sous deux écritures.
            vues.add(cle)
            couples.append((deck, cle, part))
    return couples


def ameliorations(couples: Iterable[tuple[dict, str, float]], libres: dict[str, int],
                  noms: dict[str, str]) -> dict:
    """Les decks que des cartes libres amélioreraient, le plus fourni d'abord.

    `count` ne compte que ce qui peut se faire ensemble : un seul exemplaire
    libre que deux decks réclament n'en améliore qu'un. Chaque deck garde en
    revanche toutes ses cartes, celles qu'ouvre son lien.
    """
    demandeurs: Counter[str] = Counter()
    lots: dict[str, tuple[dict, list[dict]]] = {}
    for deck, cle, part in couples:
        demandeurs[cle] += 1
        lots.setdefault(deck["deck_id"], (deck, []))[1].append(
            {"card_name": noms[cle], "inclusion_rate": part, "free": libres[cle]})
    classes = sorted(lots.values(), key=lambda lot: (-len(lot[1]), lot[0]["name"].casefold()))
    return {
        "count": sum(min(libres[cle], n) for cle, n in demandeurs.items()),
        "cards": len(demandeurs),
        "decks": [{
            **deck, "count": len(cartes), "cards": cartes[:CARTES_PAR_DECK],
            "href": f"/analyse?deck={quote(deck['deck_id'], safe='')}"
                    f"&own=free&min={SEUIL_AMELIORATION:g}#ajouter",
        } for deck, cartes in classes],
    }


def meilleurs_decks(couples: Iterable[tuple[dict, str, float]], noms: dict[str, str],
                    reperes: Mapping[str, Repere]) -> list[dict]:
    """Une ligne par carte, avec le deck où elle est la plus jouée.

    Le commandant rendu est celui dont le taux est tiré, parfois une seule
    moitié de la paire : « jouée dans 14 % des decks de… » reste vrai.
    """
    meilleurs: dict[str, tuple[dict, float]] = {}
    for deck, cle, part in couples:
        if cle not in meilleurs or part > meilleurs[cle][1]:
            meilleurs[cle] = (deck, part)
    lignes = [{
        "card_name": noms[cle], "inclusion_rate": part,
        "deck_id": deck["deck_id"], "deck_name": deck["name"],
        "commander": reperes[deck["deck_id"]].commandant,
    } for cle, (deck, part) in meilleurs.items()]
    return sorted(lignes, key=lambda c: (-c["inclusion_rate"], c["card_name"]))


def compare_au_repere(ligne: dict, reperes: Mapping[str, Repere]) -> bool:
    """Le taux de cette nouveauté est celui des decks auxquels son deck se compare.

    La page des achats le lit aussi pour un commandant que presque personne ne
    joue : « jouée dans 50 % des decks » tenait alors à deux decks, et la page du
    deck disait autre chose.
    """
    repere = reperes.get(ligne["deck_id"])
    return repere is not None and parties(repere.commandant) == parties(ligne["commander"])


def sous_sa_paire(deck: dict, repere: Repere | None) -> dict:
    """Le deck, au nom de la paire que sa liste complète, comme pour ses achats."""
    if repere and parties(deck["commander"]) < parties(repere.commandant):
        return {**deck, "commander": repere.commandant}
    return deck


def une_par_carte(lignes: Iterable[dict]) -> list[dict]:
    """La première ligne de chaque carte, dans l'ordre reçu."""
    premieres: dict[str, dict] = {}
    for ligne in lignes:
        premieres.setdefault(ligne["card_name"], ligne)
    return list(premieres.values())


def supposees_par_deck(decks: Iterable[dict], contenu: dict[str, set[str]],
                       supposees: set[str]) -> tuple[int, list[dict]]:
    """Cartes que des decks jouent sur la foi d'une extension ouverte.

    Renvoie leur nombre, et les decks concernés, le plus fourni d'abord.
    """
    par_deck = {deck["deck_id"]: contenu[deck["deck_id"]] & supposees for deck in decks}
    lignes = [{"deck_id": deck["deck_id"], "name": deck["name"], "count": len(cartes),
               "href": f"/decks/{quote(deck['deck_id'], safe='')}"}
              for deck in decks if (cartes := par_deck[deck["deck_id"]])]
    lignes.sort(key=lambda d: (-d["count"], d["name"].casefold()))
    return len(set().union(*par_deck.values())), lignes


# ── Lecture ──────────────────────────────────────────────────────────────────

class _Compte(NamedTuple):
    """Ce que tous les calculs de l'accueil lisent, chargé une seule fois."""

    decks: list[dict]                           # ceux dont le commandant est désigné
    sans_commandant: list[dict]
    inventaire: Inventaire
    contenu: dict[str, set[str]]                # {deck_id: clés de l'inventaire}
    dans: dict[str, set[str]]                   # {deck_id: clés compactes}, commandant compris
    reperes: dict[str, Repere]
    taux: dict[str, list[tuple[str, float]]]    # {commandant: [(carte, %)]}
    catalogue: Mapping[str, Carte]              # par clé compacte


def _charger(session, user_id: int, seuil: float) -> _Compte:
    decks: list[dict] = []
    sans_commandant: list[dict] = []
    for r in session.execute(text("""
        SELECT deck_id, COALESCE(NULLIF(name, ''), commander, 'Deck sans nom') AS name,
               COALESCE(commander, '') AS commander
        FROM user_moxfield_decks
        WHERE user_id = :uid
        ORDER BY 2, 1
    """), {"uid": user_id}):
        deck = {"deck_id": r.deck_id, "name": r.name, "commander": r.commander}
        # Un import qui n'a pas reconnu le commandant l'enregistre « Unknown ».
        inconnu = r.commander.strip().lower() in ("", "unknown")
        (sans_commandant if inconnu else decks).append(deck)
    inventaire = Inventaire.charger(session, user_id)
    contenu = {deck["deck_id"]: inventaire.cartes_du_deck(deck["deck_id"])
               for deck in decks + sans_commandant}
    dans = {deck_id: {compacte(k) for k in cartes} for deck_id, cartes in contenu.items()}
    base = referentiel(session)
    reperes = trouver_reperes(decks, dans, base)
    # Son commandant ne s'ajoute pas à un deck, même quand la liste l'oublie. Les
    # statistiques l'écrivent parfois mal (« Dark Leo &Shredder ») : sa clé vaut pour
    # toutes ces écritures.
    for deck in decks:
        dans[deck["deck_id"]] |= meneurs(deck["commander"], base.cartes)
    # Les nouveautés d'une paire rare se lisent sous son nom, comme sur la page des achats.
    commandants = {deck["commander"] for deck in decks} | {r.commandant for r in reperes.values()}
    return _Compte(decks, sans_commandant, inventaire, contenu, dans, reperes,
                   taux_par_commandant(session, commandants, seuil), base.cartes)


def _couples_admis(compte: _Compte, cartes: Container[str],
                   seuil: float) -> tuple[list[tuple[dict, str, float]], dict[str, str]]:
    """Les couples de `rapprocher` que le format et les couleurs admettent, et leurs noms."""
    taux = {deck_id: compte.taux.get(repere.commandant, ())
            for deck_id, repere in compte.reperes.items()}
    couples = [couple for couple in rapprocher(compte.decks, compte.dans, taux, cartes, seuil)
               if compte.reperes[couple[0]["deck_id"]].admet(compte.catalogue.get(couple[1]))]
    return couples, {cle: compte.catalogue[cle].nom for _, cle, _ in couples}


def _libres(inventaire: Inventaire) -> dict[str, int]:
    """{clé compacte: exemplaires libres} des cartes possédées dont il en reste.

    Une carte supposée n'y est pas : elle reste à vérifier, l'accueil ne
    l'annonce pas comme disponible.
    """
    return {compacte(k): inventaire.faits(k).libres for k in inventaire.cles_de_statut(LIBRE)}


def _inutilisees(inventaire: Inventaire) -> set[str]:
    """Les clés compactes des cartes possédées qu'aucun deck ne cite."""
    return {compacte(k) for k in inventaire.cles_en_deck(False)}


def cartes_utiles(session, user_id: int, seuil: float = SEUIL_INUTILISEE) -> list[dict]:
    """Les cartes inutilisées qu'un commandant de l'utilisateur emploierait.

    Possédées, dans aucun deck, et jouées dans au moins `seuil` % des decks
    d'un de ses commandants ; chacune avec le deck où elle l'est le plus.
    """
    compte = _charger(session, user_id, seuil)
    couples, noms = _couples_admis(compte, _inutilisees(compte.inventaire), seuil)
    return meilleurs_decks(couples, noms, compte.reperes)


def actions(session, user_id: int) -> dict:
    """Ce qu'il y a à faire : améliorations, nouveautés, cartes inutilisées, vérifications."""
    compte = _charger(session, user_id, min(SEUIL_NOUVEAUTES, SEUIL_INUTILISEE, SEUIL_AMELIORATION))
    libres = _libres(compte.inventaire)
    couples, noms = _couples_admis(compte, libres, min(SEUIL_INUTILISEE, SEUIL_AMELIORATION))
    a_ajouter = [couple for couple in couples if couple[2] >= SEUIL_AMELIORATION]
    oisives = _inutilisees(compte.inventaire)
    a_rejouer = [couple for couple in couples
                 if couple[1] in oisives and couple[2] >= SEUIL_INUTILISEE]
    deja_citees = {noms[cle] for _, cle, _ in a_ajouter}
    inutilisees = meilleurs_decks(a_rejouer, noms, compte.reperes)

    ecartes = _excluded(session, user_id)
    nouveautes = nouveautes_des_decks(
        [sous_sa_paire(deck, compte.reperes.get(deck["deck_id"]))
         for deck in compte.decks if deck["deck_id"] not in ecartes],
        compte.dans, compte.taux, _cartes_recentes(session), SEUIL_NOUVEAUTES)

    return {
        "collection_known": compte.inventaire.renseignee,
        "thresholds": {"upgrade": SEUIL_AMELIORATION, "unused": SEUIL_INUTILISEE,
                       "news": SEUIL_NOUVEAUTES, "news_months": FENETRE_MOIS},
        "upgrades": ameliorations(a_ajouter, libres, noms),
        "news": {
            # Une carte jouée par deux commandants compte deux fois, comme sur la
            # page des achats, mais n'occupe ici qu'une vignette, et seulement si
            # le taux qu'elle annonce tient à assez de decks. L'accueil la présente
            # comme un achat : celle dont un exemplaire est libre n'y est pas.
            "count": len(nouveautes),
            "cards": une_par_carte(ligne for ligne in nouveautes
                                   if compacte(ligne["card_name"]) not in libres
                                   and compare_au_repere(ligne, compte.reperes))[:VIGNETTES],
            "href": "/collection/buylist?vue=nouveautes"},
        "unused": {
            "count": len(inutilisees),
            "cards": [c for c in inutilisees if c["card_name"] not in deja_citees][:VIGNETTES],
            "href": "/collection/inutilisees?fit=decks"},
        "checks": _a_verifier(session, user_id, compte),
    }


def _a_verifier(session, user_id: int, compte: _Compte) -> list[dict]:
    """Ce que seul l'utilisateur peut trancher ; rien quand tout est clair.

    Une carte partagée entre plusieurs decks n'y est pas : c'est un usage
    courant, pas une erreur.
    """
    points = []
    editions = session.execute(text("""
        SELECT COUNT(*) AS lignes, COALESCE(SUM(quantity), 0) AS exemplaires
        FROM user_collection WHERE user_id = :uid AND printing_id IS NULL
    """), {"uid": user_id}).one()
    if editions.lignes:
        points.append({"key": "editions", "count": editions.lignes,
                       "copies": int(editions.exemplaires),
                       "href": "/collection?edition=unknown"})

    inventaire = compte.inventaire
    nombre, decks = supposees_par_deck(
        compte.decks + compte.sans_commandant, compte.contenu,
        inventaire.supposees().keys() - inventaire.possedees().keys())
    if nombre:
        points.append({"key": "assumed", "count": nombre, "decks": decks})

    if compte.sans_commandant:
        points.append({
            "key": "no_commander", "count": len(compte.sans_commandant),
            "decks": [{"deck_id": deck["deck_id"], "name": deck["name"],
                       "href": f"/decks/{quote(deck['deck_id'], safe='')}"}
                      for deck in compte.sans_commandant]})
    return points


def achats(user_id: int) -> dict:
    """Le résumé de « Ma liste », telle que sa page l'affiche.

    Les cartes ajoutées à la main ont leur onglet : elles se comptent à part.
    """
    liste = compute_buylist(user_id)
    cartes = [carte for carte in liste["cards"] if not carte["pinned"]]
    ajoutees = len(liste["cards"]) - len(cartes)
    total = liste["total"] - ajoutees
    with SessionLocal() as session:
        prix = _prix(session, [carte["card_name"] for carte in cartes])
    return {
        "cards": len(cartes),
        "copies": sum(carte["to_buy"] for carte in cartes),
        "total_eur": round(sum(prix.get(carte["card_name"], 0) * carte["to_buy"]
                               for carte in cartes), 2),
        "unpriced": sum(carte["card_name"] not in prix for carte in cartes),
        # La page s'arrête aux plus jouées : le dire évite de croire la liste complète.
        "total": total,
        "capped": total > len(cartes),
        "href": "/collection/buylist",
        "added": {"cards": ajoutees, "href": "/collection/buylist?vue=ajoutees"},
    }


def _prix(session, noms: list[str]) -> dict[str, float]:
    """{nom: prix de référence} des cartes cotées, comme /api/v2/cards/resolve.

    Le nom entier d'abord, puis la face avant pour une carte citée sans son verso.
    """
    if not noms:
        return {}
    return {r.nom: float(r.price) for r in session.execute(text("""
        SELECT DISTINCT ON (n.nom) n.nom, p.price
        FROM (SELECT x AS nom, mm_normalize_name(x) AS cle
              FROM unnest(CAST(:noms AS text[])) AS x) n
        JOIN scryfall_cards c
          ON split_part(c.normalized_name, ' // ', 1) = split_part(n.cle, ' // ', 1)
        LEFT JOIN card_min_price p ON p.card_id = c.id
        WHERE c.type_line NOT LIKE 'Card%'
        ORDER BY n.nom, (c.normalized_name = n.cle) DESC,
                 (c.type_line NOT ILIKE '%Token%') DESC, c.id
    """), {"noms": sorted(set(noms))}) if r.price is not None}
