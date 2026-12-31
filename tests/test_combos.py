"""Combos à deux cartes : ce qui compte pour le bracket, et ce qui n'en est pas un.

Les variantes ci-dessous reprennent les textes de Commander Spellbook, réduits
aux champs que le module lit. La recherche dans un deck passe par des requêtes
propres à PostgreSQL : elle se vérifie contre la base locale. Restent ici le
classement, la lecture de l'export, les refus de la synchronisation et les
traductions.
"""
from __future__ import annotations

import gzip
import io
import json
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from manamind import combos
from manamind.combos import (
    SyncError, check_size, combo_row, condition_fr, deck_combos, is_detected, mana_fr,
    read_export, refresh, result_fr,
)


def _carte(nom: str, type_line: str = "Creature", *, commandant: bool = False, **etats) -> dict:
    """Une carte d'une variante. Son nom tient lieu d'identifiant oracle."""
    return {"card": {"name": nom, "oracleId": nom, "typeLine": type_line}, "quantity": 1,
            "mustBeCommander": commandant, "zoneLocations": ["B"], "battlefieldCardState": "",
            "exileCardState": "", "graveyardCardState": "", "libraryCardState": "", **etats}


def _variante(*cartes: str | dict, produit: list[str], notables: str = "", faciles: str = "",
              mana: str = "", **champs) -> dict:
    """Une variante. `produit` : ses résultats, « S: » devant ceux qui suffisent seuls."""
    return {
        "id": "1-2", "status": "OK", "spoiler": False, "legalities": {"commander": True},
        "requires": [],
        "uses": [_carte(carte) if isinstance(carte, str) else carte for carte in cartes],
        "produces": [{"feature": {"status": ligne[0], "name": ligne[2:]}} for ligne in produit],
        "notablePrerequisites": notables, "easyPrerequisites": faciles, "manaNeeded": mana,
        **champs,
    }


# ── Ce que valent les combos connus ──────────────────────────────────────────

ORACLE = _variante("Demonic Consultation", "Thassa's Oracle", mana="{U}{U}{B}",
                   produit=["H:Exile your library", "S:Win the game"])
GODO = _variante("Godo, Bandit Warlord", _carte("Helm of the Host", "Artifact — Equipment"),
                 notables="Helm of the Host attached to Godo.",
                 produit=["S:Infinite combat phases", "H:Infinite death triggers"])


@pytest.mark.parametrize("variante, effet, demande", [
    pytest.param(ORACLE, "win", "none", id="victoire immédiate"),
    pytest.param(_variante("Kiki-Jiki, Mirror Breaker", "Zealous Conscripts",
                           produit=["S:Infinite creature tokens with haste"]),
                 "loop", "none", id="boucle"),
    pytest.param(_variante("Drannith Magistrate", "Knowledge Pool",
                           produit=["H:Opponents can't cast spells", "H:Lock"]),
                 "lock", "none", id="verrou"),
    pytest.param(_variante("Karn, the Great Creator", "Mycosynth Lattice",
                           produit=["H:Activated abilities can't be activated", "H:Lock",
                                    "H:Mass Land Denial"]),
                 "land_denial", "none", id="terrains"),
    pytest.param(GODO, "loop", "self", id="une carte s'attache à l'autre"),
    pytest.param(_variante(_carte("Saheeli Rai", "Legendary Planeswalker — Saheeli"),
                           "Felidar Guardian",
                           notables="Saheeli Rai has at least three loyalty counters on it.",
                           produit=["S:Infinite creature tokens with haste"]),
                 "loop", "self", id="loyauté de départ"),
    pytest.param(_variante("Exquisite Blood", "Sanguine Bond",
                           notables="You have a way to gain life.",
                           produit=["S:Infinite lifeloss", "S:Infinite lifegain"]),
                 "loop", "common", id="gagner un point de vie"),
    pytest.param(_variante("Curiosity", "Niv-Mizzet, Parun",
                           notables="Curiosity attached to Niv-Mizzet.\nYou have a way to draw a "
                                    "card.\nYour library is greater than opponent life total.",
                           produit=["S:Infinite card draw", "S:Near-infinite damage"]),
                 "loop", "common", id="conditions de toute partie"),
    pytest.param(_variante("Earthcraft", _carte("Squirrel Nest", "Enchantment — Aura"),
                           notables="Squirrel Nest is attached to a basic land you control.",
                           produit=["S:Infinite creature tokens"]),
                 "loop", "common", id="un terrain de base"),
    pytest.param(_variante("Mirari's Wake", "Palinchron",
                           notables="You control at least six mana-producing lands, two of which "
                                    "can produce at least {U}.",
                           produit=["S:Infinite colored mana"]),
                 "loop", "common", id="six terrains en jeu"),
    pytest.param(_variante(_carte("Freed from the Real", "Enchantment — Aura"),
                           "Weaver of Blossoms",
                           notables="Freed from the Real attached to Weaver of Blossoms.Weaver of "
                                    "Blossoms does not have summoning sickness.",
                           produit=["S:Infinite colored mana"]),
                 "loop", "self", id="deux phrases sans espace entre elles"),
])
def test_un_combo_qui_se_suffit_compte(variante, effet, demande):
    ligne = combo_row(variante)
    assert (ligne["nature"], ligne["conditions"]) == (effet, demande)
    assert is_detected(ligne["nature"], ligne["conditions"])


@pytest.mark.parametrize("notables, faciles", [
    pytest.param("Nonland permanents you control can tap to produce at least {3}.", "",
                 id="d'autres sources de mana"),
    pytest.param("Selvala does not have summoning sickness. You control a creature with power 6 "
                 "or greater.", "", id="une troisième carte"),
    pytest.param("", "You control four or more creatures.", id="une foule de créatures"),
    pytest.param("You control a Vampire.", "", id="condition que le classement ne connaît pas"),
])
def test_un_combo_sous_conditions_reste_une_possibilite(notables, faciles):
    ligne = combo_row(_variante("Selvala, Heart of the Wilds", "Staff of Domination",
                                notables=notables, faciles=faciles,
                                produit=["S:Infinite card draw"]))
    assert ligne["conditions"] == "external"
    assert not is_detected(ligne["nature"], ligne["conditions"])


def test_les_marqueurs_que_la_carte_apporte_ne_sont_pas_une_condition():
    heliod = _variante("Heliod, Sun-Crowned", "Walking Ballista",
                       notables="Walking Ballista has at least two +1/+1 counters on it.",
                       produit=["S:Infinite damage"])
    assert combo_row(heliod, {"Walking Ballista"})["conditions"] == "self"
    assert combo_row(heliod)["conditions"] == "external"

    mikaeus = _variante("Mikaeus, the Unhallowed", "Walking Ballista",
                        notables="Walking Ballista on the battlefield with a +1/+1 counter on it.",
                        produit=["S:Infinite death triggers"])
    assert combo_row(mikaeus, {"Walking Ballista"})["conditions"] == "self"


def _demandes(variante: dict) -> list[str]:
    return [condition["text"] for condition in combo_row(variante)["prerequisites"]]


@pytest.mark.parametrize("zones, attendu", [
    (["G"], ["Worldgorger Dragon in your graveyard"]), (["E"], ["Worldgorger Dragon in exile"]),
    (["L"], ["Worldgorger Dragon in your library"]),
    (["B"], []), (["H"], []), (["C", "H"], []), (["G", "H"], []),
])
def test_une_carte_qui_doit_deja_etre_ailleurs_le_dit(zones, attendu):
    # La source le note hors de ses conditions : le combo paraissait n'en avoir aucune.
    variante = _variante("Animate Dead", _carte("Worldgorger Dragon", zoneLocations=zones),
                         produit=["S:Infinite colored mana"])
    assert _demandes(variante) == attendu
    # Ce que la carte demande n'y change rien : ces deux-là suffisent.
    assert combo_row(variante)["conditions"] == "none"


def test_un_exil_deja_raconte_ne_se_repete_pas():
    mindslaver = _carte("Mindslaver", "Legendary Artifact", zoneLocations=["E"],
                        exileCardState="exiled by Prototype Portal")
    assert _demandes(_variante(mindslaver, "Prototype Portal", produit=["S:Lock"])) == [
        "Mindslaver exiled by Prototype Portal"]


def test_un_avantage_qui_ne_conclut_pas_ne_releve_pas_le_bracket():
    ligne = combo_row(_variante("Une carte", "Une autre", produit=["S:Draw your library"]))
    assert ligne["nature"] == "other"
    assert not is_detected(ligne["nature"], ligne["conditions"])


def test_ne_plus_pouvoir_perdre_n_est_pas_gagner():
    ligne = combo_row(_variante("Une carte", "Une autre", produit=[
        "S:You can't lose the game due to having 0 or less life", "H:Lock"]))
    assert ligne["nature"] == "lock"


def test_un_combo_qui_attend_son_commandant_ne_compte_qu_avec_lui():
    ligne = combo_row(_variante(_carte("Zirda, the Dawnwaker", commandant=True), "Basalt Monolith",
                                produit=["S:Infinite colorless mana"]))
    assert ligne["commander_oracle"] == "Zirda, the Dawnwaker"
    assert is_detected("loop", "none", commander_ready=True)
    assert not is_detected("loop", "none", commander_ready=False)


# ── Ce qui n'est pas un combo à deux cartes ──────────────────────────────────

@pytest.mark.parametrize("champs", [
    pytest.param({"requires": [{"template": {"name": "A sacrifice outlet"}}]},
                 id="il manque une carte, que rien ne nomme"),
    pytest.param({"legalities": {"commander": False}}, id="une carte bannie"),
    pytest.param({"spoiler": True}, id="une carte à paraître"),
    pytest.param({"status": "NR"}, id="une variante que la source n'a pas relue"),
    pytest.param({"uses": [_carte("A"), _carte("B"), _carte("C")]}, id="trois cartes"),
    pytest.param({"uses": [_carte("A"), {**_carte("B"), "quantity": 2}]}, id="deux exemplaires"),
])
def test_une_variante_hors_champ_n_est_pas_gardee(champs):
    assert combo_row({**ORACLE, **champs}) is None


def test_une_carte_qui_gagne_seule_n_en_fait_pas_un_combo():
    assert combo_row(_variante("Approach of the Second Sun", "Mystical Tutor",
                               produit=["S:Win the game"])) is None


def test_un_effet_sans_portee_n_est_pas_garde():
    assert combo_row(_variante("Emeria Shepherd", "Sakura-Tribe Elder", produit=[
        "H:Put all basic Plains from your library onto the battlefield"])) is None


# ── Lecture de l'export ──────────────────────────────────────────────────────

class _Goutte(io.StringIO):
    """Un flux qui rend son texte par petits bouts, quoi qu'on lui demande."""

    def read(self, size=-1):
        return super().read(7)


def _export(*variantes: dict) -> str:
    return json.dumps({"timestamp": "2026-12-30T19:09:00+00:00", "version": "8.0.1",
                       "variants": list(variantes)})


def test_l_export_se_lit_par_morceaux():
    # Des crochets et des accolades dans un texte ne terminent pas la variante.
    ecrites = [{"id": "1-2", "description": "Repeat [steps 1] to {3}."}, {"id": "3-4"}]
    entete, variantes = read_export(_Goutte(_export(*ecrites)))
    assert entete == {"timestamp": "2026-12-30T19:09:00+00:00", "version": "8.0.1"}
    assert list(variantes) == ecrites


def test_un_export_tronque_est_refuse():
    _, variantes = read_export(_Goutte(_export({"id": "1-2"}, {"id": "3-4"})[:-6]))
    with pytest.raises(ValueError):
        list(variantes)


def test_un_fichier_sans_liste_de_variantes_est_refuse():
    with pytest.raises(ValueError):
        read_export(io.StringIO('{"detail": "maintenance"}'))


@pytest.mark.parametrize("contenu", [
    pytest.param(b"<html>maintenance</html>", id="pas une archive"),
    pytest.param(gzip.compress(_export(ORACLE).encode())[:-20], id="archive coupée"),
    pytest.param(gzip.compress(_export({"id": "1-2"}).encode()), id="forme inattendue"),
    pytest.param(gzip.compress(_export(_variante(
        "Demonic Consultation", {**_carte("A"), "card": {"name": None, "oracleId": "a",
                                                         "typeLine": ""}},
        produit=["S:Win the game"])).encode()), id="carte sans nom"),
    pytest.param(gzip.compress(_export({**ORACLE, "manaNeeded": 3}).encode()),
                 id="un nombre à la place d'un texte"),
    pytest.param(gzip.compress(_export({**ORACLE, "id": None}).encode()),
                 id="combo sans identifiant"),
])
def test_un_export_abime_se_dit_en_clair(tmp_path, contenu):
    fichier = tmp_path / "variants.json.gz"
    fichier.write_bytes(contenu)
    with pytest.raises(SyncError, match="incomplet, ou sa forme a changé"):
        combos._read_combos(fichier, set())


# ── Synchronisation ──────────────────────────────────────────────────────────

class _Base:
    """Une base factice, qui retient les requêtes reçues."""

    def __init__(self, combo_count: int):
        self.requetes: list[str] = []
        self._etat = SimpleNamespace(etag='"abc"', combo_count=combo_count)

    def execute(self, requete, _params=None):
        self.requetes.append(str(requete))
        return SimpleNamespace(one_or_none=lambda: self._etat)

    def scalars(self, _requete, _params=None):
        return ["une carte du catalogue"]

    def commit(self):
        pass


@pytest.fixture
def base(monkeypatch):
    factice = _Base(combo_count=3950)
    monkeypatch.setattr(combos, "SessionLocal", lambda: nullcontext(factice))
    return factice


def test_une_source_injoignable_laisse_la_base_en_place(base, monkeypatch):
    def injoignable(*_):
        raise SyncError("Commander Spellbook est injoignable.")
    monkeypatch.setattr(combos, "_download", injoignable)
    with pytest.raises(SyncError):
        refresh(log=lambda _: None)
    assert not any("DELETE" in requete or "UPDATE" in requete for requete in base.requetes)


def test_un_export_trop_court_laisse_la_base_en_place(base, monkeypatch):
    def telecharge(chemin, _etag):
        chemin.write_bytes(gzip.compress(_export(ORACLE).encode()))
        return '"def"'
    monkeypatch.setattr(combos, "_download", telecharge)
    with pytest.raises(SyncError, match="que 1 combos, contre 3950"):
        refresh(log=lambda _: None)
    assert not any("DELETE" in requete for requete in base.requetes)


def test_une_source_inchangee_ne_met_a_jour_que_la_date(base, monkeypatch):
    recu = []
    monkeypatch.setattr(combos, "_download", lambda _chemin, etag: recu.append(etag))
    assert refresh(log=lambda _: None) == {"updated": False, "combos": 3950, "previous": 3950}
    assert recu == ['"abc"']
    assert [r for r in base.requetes if not r.startswith("SELECT")] == [
        "UPDATE combo_sync SET synced_at = NOW()"]


def test_un_export_bien_plus_court_que_la_base_est_refuse():
    check_size(3950, 0)
    check_size(3900, 3950)
    with pytest.raises(SyncError):
        check_size(1999, 0)
    with pytest.raises(SyncError):
        check_size(3950, 8000)


# ── Les combos d'un deck ─────────────────────────────────────────────────────

class _Reponses:
    """Une session qui rend, dans l'ordre, les réponses préparées."""

    def __init__(self, *reponses):
        self._reponses = list(reponses)

    def execute(self, *_):
        return self._reponses.pop(0)

    scalars = execute


PRETE = SimpleNamespace(one_or_none=lambda: SimpleNamespace(
    synced_at=datetime(2026, 12, 30, 20, 2, tzinfo=timezone.utc), catalogue=True))


def _trouve(carte_a: str, carte_b: str, variante: dict, commandant: str = "Un commandant"):
    ligne = combo_row(variante)
    return SimpleNamespace(**ligne, deck_id="d1", card_a=carte_a, card_b=carte_b,
                           name_a=ligne["oracle_a"], name_b=ligne["oracle_b"],
                           deck_commander=commandant)


def test_sans_base_des_combos_l_analyse_se_dit_indisponible():
    """« Aucun combo » serait faux : on n'en sait rien."""
    jamais = SimpleNamespace(one_or_none=lambda: None)
    assert deck_combos(_Reponses(jamais), 1, "d1") == {"d1": {
        "state": "unavailable", "synced_at": None, "unknown_cards": [],
        "detected": [], "potential": []}}
    assert deck_combos(_Reponses(jamais), 1) == {}


def test_un_deck_sans_combo_donne_la_date_de_la_base():
    trouves = deck_combos(_Reponses(PRETE, [], []), 1, "d1")["d1"]
    assert (trouves["state"], trouves["synced_at"]) == ("ok", "2026-12-30T20:02:00+00:00")
    assert trouves["detected"] == trouves["potential"] == []


def test_une_carte_inconnue_rend_l_analyse_partielle():
    trouves = deck_combos(_Reponses(PRETE, [], ["Une carte jamais imprimée"]), 1, "d1")["d1"]
    assert (trouves["state"], trouves["unknown_cards"]) == (
        "partial", ["Une carte jamais imprimée"])


def test_un_combo_trouve_porte_les_noms_du_deck_et_ses_textes_en_francais():
    # Le plus lourd d'abord : une victoire passe avant une boucle.
    lignes = [_trouve("Godo, Bandit Warlord", "Helm of the Host", GODO),
              _trouve("Demonic Consultation", "Thassa's Oracle", ORACLE)]
    trouves = deck_combos(_Reponses(PRETE, lignes, []), 1, "d1")["d1"]
    assert [combo["nature"] for combo in trouves["detected"]] == ["win", "loop"]
    assert trouves["detected"][1] == {
        "id": "1-2", "cards": ["Godo, Bandit Warlord", "Helm of the Host"],
        "nature": "loop", "conditions": "self", "commander_needed": None,
        "prerequisites": [{"text": "Helm of the Host s’attache à Godo, Bandit Warlord",
                           "lang": "fr", "easy": False}],
        "results": [{"text": "Phases de combat à l’infini", "lang": "fr"}],
        "mana_needed": None, "url": "https://commanderspellbook.com/combo/1-2/"}


def test_un_combo_dont_la_carte_n_est_pas_le_commandant_reste_possible():
    zirda = _variante(_carte("Zirda, the Dawnwaker", commandant=True), "Basalt Monolith",
                      produit=["S:Infinite colorless mana"])
    ailleurs = _trouve("Zirda, the Dawnwaker", "Basalt Monolith", zirda, "Un autre commandant")
    en_tete = _trouve("Zirda, the Dawnwaker", "Basalt Monolith", zirda, "Zirda, the Dawnwaker")

    possible = deck_combos(_Reponses(PRETE, [ailleurs], []), 1, "d1")["d1"]
    assert possible["detected"] == []
    assert possible["potential"][0]["commander_needed"] == "Zirda, the Dawnwaker"

    present = deck_combos(_Reponses(PRETE, [en_tete], []), 1, "d1")["d1"]
    assert present["potential"] == []
    assert present["detected"][0]["commander_needed"] is None


# ── En français ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("anglais, francais", [
    ("Win the game", "vous gagnez la partie"),
    ("Infinite combat phases", "phases de combat à l’infini"),
    ("Near-infinite damage", "blessures presque à l’infini"),
    ("Infinite creature tokens with haste", "jetons de créature à l’infini, avec la célérité"),
    ("Infinite mana lands you control can produce",
     "mana à l’infini, parmi celui que vos terrains produisent"),
    ("Infinite something nobody has named", None),
])
def test_un_resultat_se_traduit_ou_reste_en_anglais(anglais, francais):
    assert result_fr(anglais) == francais


@pytest.mark.parametrize("anglais, cartes, francais", [
    ("Curiosity attached to Niv-Mizzet", ("Curiosity", "Niv-Mizzet, Parun"),
     "Curiosity s’attache à Niv-Mizzet, Parun"),
    ("Refuse in your graveyard", ("Rootha, Mercurial Artist", "Refuse // Cooperate"),
     "Refuse est dans votre cimetière"),
    # Un nom qui porte un point ne coupe pas la phrase.
    ("Mr. Orfeo does not have summoning sickness", ("Mr. Orfeo, the Boulder", "Une autre"),
     "Mr. Orfeo, the Boulder n’a pas le mal d’invocation"),
    ("Walking Ballista has at least two +1/+1 counters on it",
     ("Heliod, Sun-Crowned", "Walking Ballista"),
     "Walking Ballista porte des marqueurs +1/+1 (2 au moins)"),
    ("You control at least six mana-producing lands, two of which can produce at least {U}",
     ("Mirari's Wake", "Palinchron"),
     "au moins 6 terrains sous votre contrôle, dont 2 produisent {U}"),
    # « Urza » désigne aussi bien l'une que l'autre : mieux vaut ne pas choisir.
    ("Urza does not have summoning sickness", ("Urza, Chief Artificer", "Urza, Lord Protector"),
     None),
    ("You control a Vampire", ("Une carte", "Une autre"), None),
])
def test_une_condition_se_traduit_ou_reste_en_anglais(anglais, cartes, francais):
    assert condition_fr(anglais, cartes) == francais


def test_le_mana_demande_garde_ses_symboles():
    assert mana_fr("{U}{U}{B}") == "{U}{U}{B}"
    assert mana_fr("{G} at most") == "{G} au plus"
    assert mana_fr("enough to cast everything") is None


@pytest.mark.parametrize("page", ["deck_detail.html", "improve.html", "legal.html"])
def test_une_page_qui_nomme_des_combos_renvoie_a_leur_source(page):
    """Commander Spellbook laisse reprendre ses données à cette condition."""
    texte = (Path(__file__).parents[1] / page).read_text(encoding="utf-8")
    assert 'href="https://commanderspellbook.com' in texte


def test_aucune_traduction_ne_laisse_de_trou():
    for pattern, francais in combos._CONDITIONS_FR:
        remplis = francais.format(*["x"] * pattern.groups, a="x", b="x")
        assert "{" not in remplis and "'" not in francais, francais
    for francais in combos._ENDLESS_FR.values():
        assert francais.count("{0}") == 1 and "'" not in francais, francais
    for francais in combos._RESULTS_FR.values():
        assert "{" not in francais and "'" not in francais, francais
