"""Import : lire une liste telle qu'on l'écrit, en français comme en anglais.

Les titres de section d'une liste française n'étaient pas compris : tout ce qui
suivait « Commandant » restait commandant. Et une ligne perdue ne se comptait
nulle part.
"""
from __future__ import annotations

import json
import time
import unicodedata
from pathlib import Path

import pytest

from manamind.deck_import.catalogue import fold, name_keys, spellings
from manamind.deck_import.detector import detect
from manamind.deck_import.models import ImportSource, Zone
from manamind.deck_import.parsers.base import MAX_ENTRIES, MAX_QUANTITY
from manamind.deck_import.parsers.registry import parse

INSECABLE = "\u00a0"


def _lignes(liste: str) -> list[tuple]:
    return [(e.quantity, e.raw_name, e.zone) for e in parse(liste).entries]


def _seule(ligne: str):
    entree, = parse(ligne).entries
    return entree


# ── Titres de section ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("titre", [
    "Commandant", "Commandant (1)", "Commandant :", "Commandants", "// Commandant", "# Commander",
    "Commander (1)", "[Commandant]", "COMMANDANT", "=== Commandant ===", "Zone de commandement",
])
def test_un_titre_de_commandant_ouvre_sa_section(titre):
    assert _lignes(f"{titre}\n1 Krenko, Mob Boss\nDeck\n1 Sol Ring") == [
        (1, "Krenko, Mob Boss", Zone.COMMANDER), (1, "Sol Ring", Zone.MAINBOARD)]


@pytest.mark.parametrize("titre", [
    "Créatures (28)", "Créatures", "Terrains", "Terrains (36)", "Terrains de base", "Éphémères",
    "Rituels", "Artefacts", "Enchantements", "// Sorts", "28 Creatures", "Lands (36 cards)", "[PIOCHE]",
])
def test_un_rangement_par_type_ouvre_le_deck_principal(titre):
    assert _lignes(f"Commandant\n1 Krenko, Mob Boss\n{titre}\n1 Sol Ring") == [
        (1, "Krenko, Mob Boss", Zone.COMMANDER), (1, "Sol Ring", Zone.MAINBOARD)]


@pytest.mark.parametrize("titre, zone", [
    ("Réserve", Zone.SIDEBOARD), ("Sideboard (15)", Zone.SIDEBOARD), ("Peut-être", Zone.MAYBEBOARD),
    ("À envisager", Zone.MAYBEBOARD), ("Compagnon", Zone.COMPANION), ("Jetons", Zone.TOKEN),
])
def test_les_autres_parties_de_la_liste_se_reconnaissent(titre, zone):
    assert _lignes(f"1 Sol Ring\n{titre}\n1 Negate")[1] == (1, "Negate", zone)


def test_une_ligne_vide_clot_la_section_du_commandant():
    assert _lignes("Commandant\n1 Krenko, Mob Boss\n\n1 Sol Ring")[1][2] is Zone.MAINBOARD


def test_le_commandant_peut_s_ecrire_a_la_suite_de_son_titre():
    assert _lignes("Commandant : Krenko, Mob Boss\n1 Sol Ring") == [
        (1, "Krenko, Mob Boss", Zone.COMMANDER), (1, "Sol Ring", Zone.MAINBOARD)]


def test_un_titre_de_colonne_n_est_pas_une_carte():
    assert _lignes("Nom\nSol Ring") == [(1, "Sol Ring", Zone.MAINBOARD)]


def test_la_liste_donne_le_nom_du_deck():
    assert parse("Name Mes gobelins\n1 Sol Ring").deck_name == "Mes gobelins"
    assert parse("Nom : Mes gobelins\n1 Sol Ring").deck_name == "Mes gobelins"


# ── Lignes de carte ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("nom", [
    "Sphère du commandant", "Plaque de commandant", "Siege-Gang Commander", "Spirited Companion",
    "Pip-Boy 3000", "Spider-Man 2099",
])
def test_un_nom_qui_finit_comme_un_marqueur_reste_entier(nom):
    entree = _seule(f"1 {nom}")
    assert (entree.raw_name, entree.zone, entree.collector_number) == (nom, Zone.MAINBOARD, None)


@pytest.mark.parametrize("ligne, quantite", [
    ("1 x Forêt", 1), ("x2 Forêt", 2), ("2× Forêt", 2), ("• 1 Forêt", 1), ("- 1 Forêt", 1),
    ("4* Forêt", 4), ("Forêt (10)", 10), ("Forêt x10", 10), ("2X Forêt", 2), ("3 Forêt", 3),
    ("Forêt", 1), ("Forêt\t7", 7),
])
def test_chaque_facon_d_ecrire_une_quantite(ligne, quantite):
    entree = _seule(ligne)
    assert (entree.quantity, entree.raw_name, entree.set_code) == (quantite, "Forêt", None)


@pytest.mark.parametrize("ligne", [
    "1 Sol Ring (LTC) 284 *F*", "1 Sol Ring [LTC:284] *F*", "1x Sol Ring (ltc) 284 [Ramp] *F*",
])
def test_l_edition_le_numero_et_la_finition_sont_gardes(ligne):
    entree = _seule(ligne)
    assert (entree.raw_name, entree.set_code, entree.collector_number, entree.finish) == (
        "Sol Ring", "LTC", "284", "foil")


@pytest.mark.parametrize("ecrit", [
    unicodedata.normalize("NFD", "Cachet d’ésotérisme"), f"Cachet{INSECABLE}d’ésotérisme",
    "Cachet d'ésotérisme", "CACHET D’ÉSOTÉRISME", "Cachet d\u2019\u200bésotérisme",
])
def test_un_nom_francais_se_retrouve_quel_que_soit_son_encodage(ecrit):
    # macOS décompose les accents, une page web glisse des espaces insécables :
    # rien de visible, et pourtant le nom ne se retrouvait plus.
    assert spellings(_seule(f"1 {ecrit}").raw_name) & spellings("Cachet d’ésotérisme")
    assert fold(ecrit) == "cachet d'esoterisme"


def test_une_suite_de_blancs_n_en_vaut_qu_un():
    # Vingt mille espaces arrêtaient l'analyse près d'une demi-minute, et le site avec elle.
    debut = time.perf_counter()
    assert _lignes(f"1 Sol{' ' * 20_000}Ring") == [(1, "Sol Ring", Zone.MAINBOARD)]
    assert time.perf_counter() - debut < 2


@pytest.mark.parametrize("chaine", [
    pytest.param("|a" * 10_000 + "\nX", id="barres"),
    pytest.param("a" + "\u2003" * 8_000 + "b", id="cadratins"),
    pytest.param("1 Sol " + "[Legendary a" * 3_000, id="crochets"),
])
def test_une_ligne_sans_fin_n_arrete_pas_le_site(chaine):
    debut = time.perf_counter()
    for liste in (chaine, json.dumps([chaine]), json.dumps({"commander": chaine, "cards": ["Sol Ring"]})):
        parse(liste)
    assert time.perf_counter() - debut < 1


def test_les_deux_faces_se_separent_comme_on_veut():
    faces = "fire // ice"
    assert {name_keys(nom)[1] for nom in ("Fire // Ice", "Fire / Ice", "Fire//Ice")} == {faces}
    assert all(faces in spellings(nom) for nom in ("Fire // Ice", "Fire / Ice", "Fire//Ice"))
    assert name_keys("Œil du cœur")[0] == "oeil du coeur"


@pytest.mark.parametrize("separateur", ["\r\n", "\r", "\u2028", "\u0085", "\x0b", "\x0c"])
def test_chaque_facon_de_passer_a_la_ligne(separateur):
    # Un traitement de texte sépare les siennes par U+2028 : la liste collée ne
    # formait plus qu'une ligne, que personne ne reconnaissait.
    assert _lignes(f"1 Sol Ring{separateur}30 Mountain") == [
        (1, "Sol Ring", Zone.MAINBOARD), (30, "Mountain", Zone.MAINBOARD)]


# ── Rien ne se perd en silence ────────────────────────────────────────────────

def test_une_ligne_illisible_est_comptee_et_citee():
    deck = parse("1 Sol Ring\n1 Forest (la plus belle)\nhttps://exemple.invalid/mon-deck\n--------")
    assert [e.raw_name for e in deck.entries] == ["Sol Ring"]
    assert deck.statistics.ignored_entries == len(deck.unread) == 2
    assert deck.unread[0].startswith("Ligne 2 non lue")
    assert "adresse web" in deck.unread[1]


def test_la_liste_trop_longue_dit_ce_qu_elle_laisse_dehors():
    deck = parse("\n".join(["1 Forest"] * (MAX_ENTRIES + 1)))
    assert (len(deck.entries), deck.statistics.lines_truncated) == (MAX_ENTRIES, 1)
    assert "2\u202f000 premières lignes" in deck.errors[0]


def test_au_dela_de_cinq_mille_lignes_tout_est_encore_compte():
    deck = parse("\n".join(["1 Forest"] * 7000))
    assert deck.statistics.lines_received == 7000
    assert deck.statistics.lines_truncated == 7000 - MAX_ENTRIES


@pytest.mark.parametrize("liste, attendu", [
    ("https://exemple.invalid/mon-deck", "Aucune carte dans cette liste"),
    ("Quantité;Édition\n1;CMM", "Aucune colonne de nom"),
    ('{"cards": [{"name": "Sol Ring"', "JSON est abîmé"),
    ('{"titre": "Mes gobelins"}', "Aucune liste de cartes"),
    ('<?xml version="1.0"?>\n<liste>\n<carte>Sol Ring</carte>\n</liste>', "Aucune carte dans cette liste"),
])
def test_une_liste_refusee_dit_quoi_faire(liste, attendu):
    deck = parse(liste)
    assert not deck.entries
    assert attendu in deck.errors[0]


# ── Tableurs et exports ───────────────────────────────────────────────────────

def test_csv_aux_titres_entre_guillemets():
    liste = ('"Count","Tradelist Count","Name","Edition","Condition","Language","Foil",'
             '"Collector Number"\r\n'
             '"2","2","Krenko, Mob Boss","ltc","Near Mint","French","foil","284"\r\n')
    entree, = parse(liste).entries
    assert detect(liste).source is ImportSource.CSV
    assert (entree.quantity, entree.raw_name, entree.set_code, entree.collector_number) == (
        2, "Krenko, Mob Boss", "LTC", "284")
    assert (entree.language, entree.condition, entree.finish) == ("fr", "NM", "foil")


def test_csv_aux_titres_francais():
    liste = "Nom;Quantité;Édition;Numéro;Langue;État\nAnneau solaire;3;LTC;284;Français;Bon"
    entree, = parse(liste.encode("cp1252")).entries
    assert (entree.quantity, entree.raw_name, entree.set_code, entree.collector_number,
            entree.language, entree.condition) == (3, "Anneau solaire", "LTC", "284", "fr", "Bon")


def test_csv_le_code_de_l_edition_passe_avant_son_nom():
    # Deckbox écrit « Edition » pour le nom, et le code dans une colonne à part.
    entree, = parse("Count,Name,Edition,Edition Code,Card Number\n"
                    "1,Sol Ring,Un nom propre au site,LTC,284").entries
    assert (entree.set_code, entree.collector_number) == ("LTC", "284")


def test_csv_les_quantites_sont_bornees():
    deck = parse("Name,Quantity\nSol Ring,0\nForest,-3\nIsland,99999\nPlains,")
    assert [(e.raw_name, e.quantity) for e in deck.entries] == [("Island", MAX_QUANTITY), ("Plains", 1)]
    assert "1\u202f000" in deck.entries[0].warnings[0]
    assert len(deck.unread) == 2


def test_csv_sans_quantite_le_dit():
    deck = parse("Nom;Exemplaires possédés\nSol Ring;3")
    assert [(e.raw_name, e.quantity) for e in deck.entries] == [("Sol Ring", 1)]
    assert "Exemplaires possédés" in deck.warnings[0]
    assert not deck.unread


@pytest.mark.parametrize("ecrit, code", [
    ("French", "fr"), ("Français", "fr"), ("fr_FR", "fr"), ("Chinese (S)", "zhs"), ("zh_TW", "zht"),
    ("Portuguese (Brazil)", "pt"), ("", None),
])
def test_la_langue_prend_le_code_du_catalogue(ecrit, code):
    entree, = parse(f"Name;Quantity;Language\nSol Ring;1;{ecrit}").entries
    assert entree.language == code


@pytest.mark.parametrize("ecrit, etat", [
    ("near_mint", "NM"), ("Mint", "NM"), ("NM", "NM"), ("Lightly Played", "Lightly Played"), ("", None),
])
def test_l_etat_n_est_traduit_que_s_il_ne_prete_pas_a_discussion(ecrit, etat):
    entree, = parse(f"Name;Quantity;Condition\nSol Ring;1;{ecrit}").entries
    assert entree.condition == etat


_KRENKO, _ANNEAU, _NEGATE = ({"name": nom} for nom in ("Krenko, Mob Boss", "Sol Ring", "Negate"))


@pytest.mark.parametrize("fichier", [
    pytest.param({"commander": [_KRENKO], "mainboard": [_ANNEAU], "sideboard": [_NEGATE]},
                 id="une propriété par zone"),
    pytest.param({"Commanders": [_KRENKO], "mainBoard": [_ANNEAU], "Sideboard": [_NEGATE]},
                 id="au pluriel, avec des capitales"),
    pytest.param({"commander": [_KRENKO], "cards": [_ANNEAU], "sideboard": [_NEGATE]},
                 id="le deck principal sous un nom général"),
    pytest.param({"commander": [_KRENKO], "cards": [_KRENKO, _ANNEAU], "sideboard": [_NEGATE]},
                 id="le commandant écrit deux fois"),
    pytest.param({"commander": "Krenko, Mob Boss", "cards": [_KRENKO, _ANNEAU],
                  "sideboard": [_NEGATE]}, id="le commandant donné par son nom"),
    pytest.param({"commander": _KRENKO, "mainboard": [_ANNEAU], "cards": [_KRENKO, _ANNEAU],
                  "sideboard": ["Negate"]}, id="deux fois la même liste"),
])
def test_un_fichier_json_garde_toutes_ses_listes(fichier):
    # Une seule de ces listes suffisait à faire oublier les autres, sans un mot.
    deck = parse(json.dumps(fichier))
    assert [(e.raw_name, e.zone) for e in deck.entries] == [
        ("Krenko, Mob Boss", Zone.COMMANDER), ("Sol Ring", Zone.MAINBOARD),
        ("Negate", Zone.SIDEBOARD)]
    assert not deck.unread and not deck.errors


@pytest.mark.parametrize("propriete", ["cards", "mainboard", "main", "deck"])
@pytest.mark.parametrize("a_part, dans_la_liste", [
    ("Tergrid, God of Fright", "Tergrid, God of Fright // Tergrid's Lantern"),
    ("K’rrik, Son of Yawgmoth", "K'rrik, Son of Yawgmoth"),
    ("Lim-Dul the Necromancer", "Lim-Dûl the Necromancer"),
])
def test_json_le_commandant_ne_compte_qu_une_fois(propriete, a_part, dans_la_liste):
    """Écrit autrement dans la liste, ou rangé sous « mainboard », il comptait double."""
    deck = parse(json.dumps({"commander": a_part, propriete: [{"name": dans_la_liste}, _ANNEAU]}))
    assert [(e.raw_name, e.zone) for e in deck.entries] == [
        (dans_la_liste, Zone.COMMANDER), ("Sol Ring", Zone.MAINBOARD)]


@pytest.mark.parametrize("a_part, dans_la_liste", [
    ("Krenko, Mob Boss", {"set": "ddt", "collector_number": "52", "foil": True}),
    ({"set": "ddt", "collector_number": "52", "foil": True}, {"quantity": 1}),
])
def test_json_la_ligne_la_plus_detaillee_du_commandant_reste(a_part, dans_la_liste):
    if isinstance(a_part, dict):
        a_part = {**_KRENKO, **a_part}
    entree, = parse(json.dumps({"commander": a_part,
                                "cards": [{**_KRENKO, **dans_la_liste}]})).entries
    assert (entree.zone, entree.set_code, entree.collector_number, entree.finish) == (
        Zone.COMMANDER, "DDT", "52", "foil")


def test_json_deux_commandants_ecrits_ensemble():
    """« A & B » se coupe si la liste porte les deux : un seul nom peut avoir un « & »."""
    paire = "Thrasios, Triton Hero & Tymna the Weaver"
    deux = [{"name": nom} for nom in paire.split(" & ")]
    deck = parse(json.dumps({"commander": paire, "cards": [*deux, _ANNEAU]}))
    assert [(e.raw_name, e.zone) for e in deck.entries] == [
        ("Thrasios, Triton Hero", Zone.COMMANDER), ("Tymna the Weaver", Zone.COMMANDER),
        ("Sol Ring", Zone.MAINBOARD)]
    entree, _ = parse(json.dumps({"commander": "Minsc & Boo, Timeless Heroes",
                                  "cards": [_ANNEAU]})).entries
    assert (entree.raw_name, entree.zone) == ("Minsc & Boo, Timeless Heroes", Zone.COMMANDER)


def test_json_une_carte_ecrite_en_toutes_lettres_garde_sa_quantite():
    deck = parse('{"commander": "1 Krenko, Mob Boss (DDT) 52 *F*",'
                 ' "mainboard": ["30 Mountain", "Sol Ring"]}')
    assert [(e.quantity, e.raw_name, e.set_code, e.finish) for e in deck.entries] == [
        (1, "Krenko, Mob Boss", "DDT", "foil"), (30, "Mountain", None, None),
        (1, "Sol Ring", None, None)]


@pytest.mark.parametrize("cles", [
    ("name", "count", "setCode", "number", "isFoil"),
    ("Name", "Quantity", "Set", "Collector Number", "Foil"),
    ("card_name", "qty", "set_code", "collectorNumber", "is_foil"),
])
def test_json_les_cles_d_une_carte_se_lisent_quelle_que_soit_leur_ecriture(cles):
    carte = dict(zip(cles, ("Sol Ring", 2, "ltc", "284", True), strict=True))
    entree = _seule(json.dumps({"Cards": [carte]}))
    assert (entree.quantity, entree.raw_name, entree.set_code, entree.collector_number,
            entree.finish) == (2, "Sol Ring", "LTC", "284", "foil")


def test_json_une_ligne_sans_nom_est_signalee():
    deck = parse(json.dumps({"commanders": [{}, "Krenko, Mob Boss"], "cards": [{}, _ANNEAU]}))
    assert [e.raw_name for e in deck.entries] == ["Krenko, Mob Boss", "Sol Ring"]
    assert len(deck.unread) == 2


def test_json_les_cartes_de_trop_se_comptent():
    deck = parse(json.dumps(["Sol Ring"] * 20_000))
    assert (len(deck.entries), deck.statistics.lines_received) == (2_000, 20_000)
    assert "18\u202f000 de trop" in deck.errors[0]


def test_le_nom_du_deck_n_est_pas_une_carte():
    deck = parse('{"deck": "Mes gobelins", "cards": [{"name": "Sol Ring"}]}')
    assert [e.raw_name for e in deck.entries] == ["Sol Ring"]
    assert not parse('{"deck": "Mes gobelins"}').entries


def test_un_fichier_de_magic_online_se_lit_avec_ses_attributs():
    # Seule la balise nue était reconnue : ses lignes passaient sinon pour des noms.
    liste = ('<?xml version="1.0" encoding="utf-8"?>\n'
             '<Deck xmlns:xsd="http://www.w3.org/2001/XMLSchema">\n'
             '  <NetDeckID>0</NetDeckID>\n'
             '  <Cards CatID="1" Quantity="2" Sideboard="false" Name="Sol Ring" />\n'
             '  <Cards CatID="2" Quantity="1" Sideboard="true" Name="Negate" />\n'
             '</Deck>')
    assert detect(liste).source is ImportSource.MTGO
    assert _lignes(liste) == [(2, "Sol Ring", Zone.MAINBOARD), (1, "Negate", Zone.SIDEBOARD)]


@pytest.mark.parametrize("ligne, edition, numero, finition", [
    ("1 Sol Ring|CMM|1", "CMM", None, None), ("1 Sol Ring+|CMM|2", "CMM", None, "foil"),
    ("1 Sol Ring|CMM|1|[410]", "CMM", "410", None), ("1 Sol Ring|CMM|410", "CMM", "410", None),
    ("1 Sol Ring|CMM|1|#option", "CMM", None, None),
    ("1 Sol Ring", None, None, None),
])
def test_forge_ecrit_un_rang_d_illustration_derriere_l_edition(ligne, edition, numero, finition):
    # Pris pour un numéro de collection, il désignait une autre carte à chaque ligne.
    entree = _seule(f"[metadata]\nName=Mes gobelins\n[Main]\n{ligne}")
    assert (entree.raw_name, entree.set_code, entree.collector_number, entree.finish) == (
        "Sol Ring", edition, numero, finition)


def test_l_en_tete_et_la_disposition_d_un_fichier_xmage_ne_sont_pas_des_lignes_perdues():
    deck = parse("NAME:Mes gobelins\nAUTHOR:Moi\n1 [LTC:284] Sol Ring\nSB: 1 [DDT:52] Krenko, Mob Boss\n"
                 "LAYOUT MAIN:(1,1)(CMC,false,50)|([LTC:284])")
    assert (deck.deck_name, deck.unread) == ("Mes gobelins", [])
    assert [(e.raw_name, e.collector_number, e.zone) for e in deck.entries] == [
        ("Sol Ring", "284", Zone.MAINBOARD), ("Krenko, Mob Boss", "52", Zone.SIDEBOARD)]


def test_cockatrice_garde_l_impression_choisie():
    entree = _seule('<cockatrice_deck version="1"><zone name="main"><card number="1" name="Sol Ring" '
                    'setShortName="LTC" collectorNumber="284" uuid="abc"/></zone></cockatrice_deck>')
    assert (entree.set_code, entree.collector_number, entree.scryfall_id) == ("LTC", "284", "abc")


@pytest.mark.parametrize("annonce", ['"sep=,"', "sep=,", "sep=,,"])
def test_la_ligne_qui_annonce_le_separateur_n_est_pas_celle_des_titres(annonce):
    liste = f"{annonce}\nCard Name,Quantity\nSol Ring,2"
    entree, = parse(liste).entries
    assert detect(liste).source is ImportSource.CSV
    assert (entree.raw_name, entree.quantity, entree.line_number) == ("Sol Ring", 2, 3)


def test_l_identifiant_d_un_autre_site_n_est_pas_celui_de_cardmarket():
    csv = _seule("Quantity,Name,Product ID,Cardmarket ID\n1,Sol Ring,123456,789")
    objet = _seule('[{"name": "Sol Ring", "product_id": 123456}]')
    assert (csv.cardmarket_product_id, objet.cardmarket_product_id) == (789, None)


def test_un_fichier_unicode_d_excel_se_lit():
    deck = parse("Nom\tQuantité\nCachet d’ésotérisme\t2".encode("utf-16"))
    assert [(e.raw_name, e.quantity) for e in deck.entries] == [("Cachet d’ésotérisme", 2)]


# ── La page ───────────────────────────────────────────────────────────────────

def test_la_page_n_annonce_plus_que_les_noms_sont_en_anglais():
    page = (Path(__file__).resolve().parents[1] / "collection_import.html").read_text(encoding="utf-8")
    assert "noms sont en anglais" not in page
    assert "EDHREC" not in page
