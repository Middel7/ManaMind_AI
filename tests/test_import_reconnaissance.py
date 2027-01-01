"""Import : reconnaître les cartes d'une liste, et dire ce qui est sûr.

Une ligne dont le nom et le numéro se contredisaient passait pour « exacte », sous
la carte du numéro. Et « Contemplation », nom français de Ponder, donnait la carte
anglaise du même nom. Le catalogue est ici réduit à quelques cartes en mémoire.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from types import SimpleNamespace

import httpx
import pytest

from manamind.deck_import import resolver
from manamind.deck_import.catalogue import (
    Card, Catalogue, Printing, Reading, fold, merged, name_keys, spellings)
from manamind.deck_import.models import ResolutionStatus, Zone
from manamind.deck_import.parsers.registry import parse

ANNEAU = "00000000-0000-4000-8000-000000000284"
CREATURE = "Legendary Creature — Goblin"


@dataclass
class _Carte:
    nom: str
    francais: str = ""
    rang: int = 100
    type: str = "Artifact"
    texte: str = ""
    # (édition, numéro, identifiant, numérique)
    impressions: list[tuple] = field(default_factory=list)
    game_changer: bool = False


CARTES = [
    _Carte("Sol Ring", "Anneau solaire", 1, impressions=[("ltc", "284", ANNEAU, False),
                                                       ("cmm", "410", "cmm-410", False)]),
    _Carte("Counterspell", "Contresort", 20, impressions=[("tsr", "63", "tsr-63", False)]),
    _Carte("Ponder", "Contemplation", 149, impressions=[("m12", "73", "m12-73", False)]),
    _Carte("Contemplation", "", 9000, impressions=[("sth", "4", "sth-4", False)]),
    _Carte("Forest", "Forêt", 3, "Basic Land — Forest", impressions=[("ltc", "300", "ltc-300", False)]),
    _Carte("Forest Bear", "", 20000, "Creature — Bear", impressions=[("ltc", "12", "ltc-12", False)]),
    _Carte("Fire // Ice", "Feu // Glace", 3000, "Instant // Instant",
           impressions=[("mh2", "290", "mh2-290", False)]),
    _Carte("Sprout", "Bourgeonnement", 9000, impressions=[("inv", "20", "inv-20", False)]),
    _Carte("Burgeoning", "Bourgeonnement", 896, impressions=[("sth", "104", "sth-104", False)],
           game_changer=True),
    _Carte("Forge Neverwinter Charlatan", "", 5000, impressions=[("hbg", "7", "hbg-7", True)]),
    _Carte("Lightning Bolt", "Foudre", 5, impressions=[("akr", "160", "akr-160", True),
                                                      ("2x2", "117", "2x2-117", False)]),
    _Carte("Krenko, Mob Boss", "", 500, CREATURE),
    _Carte("Zada, Hedron Grinder", "", 1500, CREATURE),
    _Carte("Thrasios, Triton Hero", "", 400, "Legendary Creature — Merfolk",
           "Partner (You can have two commanders if both have partner.)"),
    _Carte("Tymna the Weaver", "", 300, "Legendary Creature — Human", "Partner"),
    _Carte("Siege-Gang Commander", "", 1633, "Creature — Goblin"),
]


class FauxCatalogue:
    """Les mêmes lectures que le vrai catalogue, sans base de données."""

    def __init__(self) -> None:
        self.cards = {c.nom: Card(number, f"oracle-{number}", c.nom, c.rang, c.game_changer)
                      for number, c in enumerate(CARTES, 1)}
        self.printings = [
            Printing(number * 10 + rank, identifier, self.cards[c.nom], set_code, collector,
                     digital=digital, cardmarket_id=number * 1000 + rank)
            for number, c in enumerate(CARTES, 1)
            for rank, (set_code, collector, identifier, digital) in enumerate(c.impressions)]

    def _by(self, key, wanted) -> dict:
        wanted, found = set(wanted), defaultdict(list)
        for printing in self.printings:
            if key(printing) in wanted:
                found[key(printing)].append(printing)
        return found

    def set_codes(self):
        codes = {p.set_code: p.set_code for p in self.printings}
        return {**codes, "commander masters": "cmm", "": "xxx"}

    def by_scryfall(self, ids):
        return {key: found[0] for key, found in self._by(lambda p: p.scryfall_id, ids).items()}

    def by_cardmarket(self, ids):
        return self._by(lambda p: p.cardmarket_id, ids)

    def by_number(self, pairs):
        return self._by(lambda p: (p.set_code, p.collector_number), pairs)

    def in_sets(self, pairs):
        return self._by(lambda p: (p.card.id, p.set_code), pairs)

    def on_paper(self, card_ids):
        return {p.card.id for p in self.printings if not p.digital} & set(card_ids)

    def by_oracle(self, oracle_id):
        return next((c for c in self.cards.values() if c.oracle_id == oracle_id), None)

    def named(self, names):
        found = {}
        for name in names:
            english, printed = set(name_keys(name)), spellings(name)
            found[name] = merged([
                Reading(self.cards[c.nom], frozenset({lang}))
                for c in CARTES for lang, known in (
                    ("en", fold(c.nom) in english or fold(c.nom).split(" // ")[0] in english),
                    ("fr", bool(c.francais) and c.francais.lower() in printed)) if known])
        return found

    def loosely_named(self, names):
        return {name: merged([Reading(self.cards[c.nom], frozenset({"fr"}), exact=False)
                              for c in CARTES if c.francais and fold(c.francais) in name_keys(name)])
                for name in names}

    def similar(self, names):
        return {name: [(self.cards["Sol Ring"], "Sol Ring")] for name in names if name.startswith("Sol")}

    def leaders(self, oracle_ids):
        wanted = set(oracle_ids)
        return {self.cards[c.nom].oracle_id: (c.type, c.texte) for c in CARTES
                if self.cards[c.nom].oracle_id in wanted}


@pytest.fixture(autouse=True)
def scryfall(monkeypatch):
    """Coupe le réseau : aucun test n'interroge Scryfall pour de vrai."""
    asked: list[str] = []
    monkeypatch.setattr(resolver, "_fetch_scryfall_named", lambda name: asked.append(name))
    return asked


def _resolue(liste: str):
    return resolver.resolve(parse(liste), FauxCatalogue())


def _seule(liste: str):
    entree, = _resolue(liste).entries
    return entree


def _edition(entree) -> tuple:
    return entree.scryfall_id, entree.set_code, entree.collector_number


# ── Le nom, dans la langue de la liste ────────────────────────────────────────

@pytest.mark.parametrize("ecrit, carte", [
    ("Anneau solaire", "Sol Ring"), ("ANNEAU SOLAIRE", "Sol Ring"), ("Sol Ring", "Sol Ring"),
    ("Forêt", "Forest"), ("Foret", "Forest"), ("Feu / Glace", "Fire // Ice"), ("Fire", "Fire // Ice"),
])
def test_un_nom_se_reconnait_en_francais_comme_en_anglais(ecrit, carte):
    entree = _seule(f"1 {ecrit}")
    assert (entree.canonical_name, entree.review_state) == (carte, "identified")
    # Sans langue écrite dans la liste, l'exemplaire n'est pas déclaré français.
    assert entree.language is None


def test_un_nom_francais_qui_est_aussi_celui_d_une_carte_anglaise_se_confirme():
    francaise = _resolue("1 Anneau solaire\n1 Contresort\n1 Contemplation").entries[2]
    assert (francaise.canonical_name, francaise.review_state) == ("Ponder", "ambiguous")
    assert [a["name"] for a in francaise.alternatives] == ["Ponder", "Contemplation"]
    # Dans une liste anglaise, le même mot désigne d'abord la carte anglaise.
    anglaise = _resolue("1 Sol Ring\n1 Counterspell\n1 Contemplation").entries[2]
    assert (anglaise.canonical_name, anglaise.review_state) == ("Contemplation", "ambiguous")


def test_a_egalite_entre_deux_langues_la_liste_est_lue_en_francais():
    for liste in ("1 Anneau solaire\n1 Counterspell\n1 Contemplation",
                  "1 Counterspell\n1 Anneau solaire\n1 Contemplation"):
        assert _resolue(liste).entries[2].canonical_name == "Ponder"


def test_un_nom_partage_retient_la_carte_la_plus_jouee():
    entree = _seule("1 Bourgeonnement")
    assert entree.resolution_status is ResolutionStatus.PROBABLE_MATCH
    assert [a["name"] for a in entree.alternatives] == ["Burgeoning", "Sprout"]


def test_une_carte_retenue_ou_proposee_dit_si_c_est_un_game_changer():
    """La page dessine ces lignes sans relire le catalogue."""
    ligne = _seule("1 Bourgeonnement").to_dict()
    assert (ligne["canonical_name"], ligne["game_changer"]) == ("Burgeoning", True)
    assert [a["game_changer"] for a in ligne["alternatives"]] == [True, False]
    assert _seule("1 Sol Ring").to_dict()["game_changer"] is False


def test_le_catalogue_lit_quelles_cartes_sont_des_game_changers():
    lues = []

    class Base:
        def execute(self, requete, _):
            lues.append(str(requete))
            return SimpleNamespace(fetchall=lambda: [SimpleNamespace(
                card_id=1, oracle_id="o", name="Rhystic Study", edhrec_rank=1, game_changer=True)])

    assert Catalogue(Base()).by_oracle("o").game_changer is True
    assert "c.game_changer" in lues[0]


def test_l_edition_departage_deux_cartes_du_meme_nom():
    entree = _seule("1 Bourgeonnement (INV)")
    assert (entree.canonical_name, entree.review_state) == ("Sprout", "identified")
    assert _edition(entree) == ("inv-20", "INV", "20")


def test_le_role_ecrit_derriere_le_nom_ne_le_mange_pas():
    liste = _resolue("1 Krenko, Mob Boss Commander\n1 Siege-Gang Commander")
    assert [(e.canonical_name, e.zone) for e in liste.entries] == [
        ("Krenko, Mob Boss", Zone.COMMANDER), ("Siege-Gang Commander", Zone.MAINBOARD)]


def test_un_nom_introuvable_reste_non_reconnu_avec_des_pistes():
    entree = _seule("1 Sol Rign")
    assert (entree.review_state, entree.scryfall_id) == ("unrecognized", None)
    assert [a["name"] for a in entree.alternatives] == ["Sol Ring"]


# ── Le nom et le reste de la ligne ────────────────────────────────────────────

def test_un_identifiant_enregistre_le_nom_du_catalogue():
    entree = _seule(f"Name,Quantity,Scryfall ID\nAnneau solaire,1,{ANNEAU}")
    assert entree.canonical_name == "Sol Ring"
    assert entree.resolution_status is ResolutionStatus.EXACT_IDENTIFIER
    assert _edition(entree) == (ANNEAU, "LTC", "284")


def test_un_nom_francais_ne_contredit_pas_son_numero():
    entree = _seule("1 Anneau solaire (LTC) 284")
    assert entree.resolution_status is ResolutionStatus.EXACT_PRINTING
    assert (entree.canonical_name, entree.warnings) == ("Sol Ring", [])


@pytest.mark.parametrize("ligne, retenue, autre", [
    ("1 Contresort (LTC) 284", "Counterspell", "Sol Ring"),
    ("1 Forest (LTC) 12", "Forest", "Forest Bear"),
])
def test_un_numero_qui_dit_une_autre_carte_se_confirme(ligne, retenue, autre):
    entree = _seule(ligne)
    assert (entree.canonical_name, entree.review_state) == (retenue, "ambiguous")
    assert [a["name"] for a in entree.alternatives] == [retenue, autre]
    assert f"désigne « {autre} »" in entree.warnings[0]


def test_un_identifiant_l_emporte_mais_le_nom_qui_le_contredit_se_montre():
    entree = _seule(f"Name,Quantity,Scryfall ID\nContresort,1,{ANNEAU}")
    assert (entree.canonical_name, entree.review_state) == ("Sol Ring", "ambiguous")
    assert [a["name"] for a in entree.alternatives] == ["Sol Ring", "Counterspell"]


def test_un_nom_tronque_se_complete_par_son_numero():
    entree = _seule("1 Counterspe (TSR) 63")
    assert (entree.canonical_name, entree.review_state) == ("Counterspell", "identified")


def test_un_nom_vide_n_est_le_debut_d_aucun_autre():
    entree = _seule("1 // Ice (LTC) 284")
    assert (entree.canonical_name, entree.review_state) == ("Sol Ring", "ambiguous")


def test_la_carte_choisie_par_le_lecteur_ne_se_discute_plus():
    liste = parse("1 Contresort (LTC) 284")
    liste.entries[0].raw_name = "Counterspell"
    liste.entries[0].tags.append(resolver.CHOSEN_TAG)
    entree, = resolver.resolve(liste, FauxCatalogue()).entries
    assert (entree.canonical_name, entree.review_state) == ("Counterspell", "identified")
    assert entree.edition_state == "unknown_code"


# ── L'édition ─────────────────────────────────────────────────────────────────

def test_une_edition_inconnue_n_est_pas_enregistree():
    entree = _seule("1 Sol Ring (ZZZ) 12")
    assert (entree.review_state, entree.edition_state) == ("identified", "unknown_code")
    assert _edition(entree) == (None, None, None)
    assert "« ZZZ » inconnue" in entree.warnings[0]


def test_une_edition_inconnue_ne_fait_pas_perdre_l_identifiant():
    entree = _seule(f"Name,Quantity,Edition,Number,Scryfall ID\nSol Ring,1,Nom maison,12,{ANNEAU}")
    assert _edition(entree) == (ANNEAU, "LTC", "284")
    assert entree.warnings == []


def test_une_edition_se_lit_par_son_nom():
    assert _edition(_seule("Name,Quantity,Set name\nSol Ring,1,Commander Masters"))[1] == "CMM"


def test_sans_edition_rien_n_est_invente():
    entree = _seule("1 Sol Ring")
    assert (_edition(entree), entree.edition_state) == ((None, None, None), "unspecified")


def test_un_numero_absent_de_l_edition_se_dit():
    entree = _seule("1 Sol Ring (CMM) 999")
    assert _edition(entree) == ("cmm-410", "CMM", "410")
    assert "Numéro 999 absent" in entree.warnings[0]


def test_une_edition_numerique_garde_la_carte_mais_pas_l_edition():
    entree = _seule("1 Foudre (AKR) 160")
    assert (entree.canonical_name, entree.review_state) == ("Lightning Bolt", "identified")
    assert entree.edition_state == "unknown_code"


def test_une_carte_sans_version_papier_est_refusee():
    entree = _seule("1 Forge Neverwinter Charlatan (HBG) 7")
    assert entree.resolution_status is ResolutionStatus.UNSUPPORTED_DIGITAL_CARD
    assert entree.review_state == "unrecognized"


# ── Les commandants ───────────────────────────────────────────────────────────

def _commandants(deck) -> list[str]:
    return [e.canonical_name or e.raw_name for e in deck.entries if e.zone is Zone.COMMANDER]


SUITE = "1 Zada, Hedron Grinder\n1 Sol Ring\n1 Counterspell\n30 Forest"


def test_une_section_jamais_refermee_ne_garde_que_son_commandant():
    deck = _resolue(f"Commandant\n1 Krenko, Mob Boss\n{SUITE}")
    assert _commandants(deck) == ["Krenko, Mob Boss"]
    assert "5 lignes se suivent sous « Commandant »" in deck.warnings[0]
    assert deck.detected_zones == ["commander", "mainboard"]


def test_une_section_jamais_refermee_garde_une_paire():
    deck = _resolue(f"Commandant\n1 Thrasios, Triton Hero\n1 Tymna the Weaver\n{SUITE}")
    assert _commandants(deck) == ["Thrasios, Triton Hero", "Tymna the Weaver"]


def test_deux_commandants_annonces_restent_comme_ecrits():
    deck = _resolue("Commandant\n1 Krenko, Mob Boss\n1 Zada, Hedron Grinder\n\n1 Sol Ring")
    assert _commandants(deck) == ["Krenko, Mob Boss", "Zada, Hedron Grinder"]
    assert not deck.warnings


def test_un_commandant_mis_a_part_est_repere_et_annonce_comme_tel():
    deck = _resolue("1 Sol Ring\n1 Counterspell\n30 Forest\n\n1 Krenko, Mob Boss")
    assert deck.review["commanders"] == [
        {"name": "Krenko, Mob Boss", "scryfall_id": None, "deduced": True}]


def test_un_bloc_final_qui_ne_peut_pas_commander_reste_dans_le_deck():
    assert _commandants(_resolue("1 Counterspell\n30 Forest\n\n1 Sol Ring")) == []


@pytest.mark.parametrize("deck, attendu", [
    ("97 Forest\n1 Sol Ring\n1 Counterspell\nSB: 1 Krenko, Mob Boss", ["Krenko, Mob Boss"]),
    ("98 Forest\nSB: 1 Thrasios, Triton Hero\nSB: 1 Tymna the Weaver",
     ["Thrasios, Triton Hero", "Tymna the Weaver"]),
    ("99 Forest\nSB: 1 Sol Ring", []),              # ne peut pas commander
    ("60 Forest\nSB: 1 Krenko, Mob Boss", []),      # pas un deck de cent cartes
])
def test_un_commandant_range_dans_la_reserve_est_repere(deck, attendu):
    # Magic Online, XMage et Cockatrice n'ont pas de zone de commandement.
    assert _commandants(_resolue(deck)) == attendu


# ── Le bilan ──────────────────────────────────────────────────────────────────

def test_le_total_est_la_somme_des_trois_parts():
    bilan = _resolue("Commandant\n1 Krenko, Mob Boss\n\nDeck\n2 Sol Ring (LTC) 284\n1 Contemplation\n"
                     "3 Inconnue au bataillon\n\nRéserve\n4 Contresort").review
    parts = [bilan, *bilan["zones"].values()]
    for part in parts:
        for mesure in ("lines", "copies"):
            assert part["total"][mesure] == sum(
                part[etat][mesure] for etat in ("identified", "ambiguous", "unrecognized"))
    assert bilan["total"] == {"lines": 5, "copies": 11}
    assert bilan["total"]["copies"] == sum(z["total"]["copies"] for z in bilan["zones"].values())
    assert bilan["to_review"] == 2


def test_une_liste_de_noms_ne_demande_aucune_intervention():
    bilan = _resolue("1 Sol Ring\n1 Counterspell\n30 Forest").review
    assert bilan["to_review"] == 0
    assert bilan["unknown_edition"] == {"lines": 3, "copies": 32}


# ── Scryfall, en dernier recours ──────────────────────────────────────────────

def test_seul_un_nom_absent_du_catalogue_part_vers_scryfall(scryfall):
    _resolue("1 Sol Ring\n1 Dracula, seigneur de la nuit\n1 moi@exemple.invalid\n1 0612345678\n1 ?")
    assert scryfall == ["Dracula, seigneur de la nuit"]


def test_scryfall_n_est_pas_interroge_sans_fin(scryfall):
    _resolue("\n".join(f"1 Carte inventée {'abcdefghij'[n % 10] * (n + 2)}" for n in range(60)))
    assert len(scryfall) == resolver._SCRYFALL_BUDGET


def test_un_nom_d_illustration_donne_sa_carte(monkeypatch):
    oracle = FauxCatalogue().cards["Counterspell"].oracle_id
    monkeypatch.setattr(resolver, "_fetch_scryfall_named", lambda name: {
        "id": "tsr-63", "oracle_id": oracle, "name": "Counterspell", "flavor_name": "Non, merci"})
    entree = _seule("1 Non, merci")
    assert (entree.canonical_name, entree.review_state) == ("Counterspell", "identified")
    assert _edition(entree) == ("tsr-63", "TSR", "63")


def test_scryfall_injoignable_n_empeche_pas_la_verification(monkeypatch):
    calls = []

    def coupe(name):
        calls.append(name)
        raise httpx.ConnectError("réseau coupé")

    monkeypatch.setattr(resolver, "_fetch_scryfall_named", coupe)
    deck = _resolue("1 Sol Ring\n1 Première inconnue\n1 Seconde inconnue")
    assert [e.review_state for e in deck.entries] == ["identified", "unrecognized", "unrecognized"]
    assert len(calls) == 1
