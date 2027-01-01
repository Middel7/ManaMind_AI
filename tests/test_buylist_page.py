"""La page « Buylist » : son intitulé, et l'adresse de ses vues."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "collection_buylist.html").read_text(encoding="utf-8")


def test_la_page_porte_le_nom_de_son_entree_de_menu():
    socle = (ROOT / "static" / "js" / "mm.js").read_text(encoding="utf-8")
    # Le menu, puis la barre du bas sur téléphone.
    libelles = re.findall(r"key: 'buy', label: '([^']+)'", socle)
    assert libelles == ["Buylist", "Buylist"]
    assert re.search(r"<h1[^>]*>Buylist</h1>", PAGE)
    assert "<title>ManaMind — Buylist</title>" in PAGE


def test_les_trois_onglets_de_la_page():
    assert re.findall(r'data-tab="(\w+)"', PAGE) == ["liste", "nouveautes", "ajoutees"]


def test_les_liens_des_autres_ecrans_ouvrent_une_vue_qui_existe():
    """L'accueil mène aux nouveautés et aux cartes ajoutées : un onglet renommé ouvrirait
    la liste à leur place, sans rien signaler."""
    vues = {vue for source in (*ROOT.glob("*.html"), *(ROOT / "src" / "manamind").rglob("*.py"))
            for vue in re.findall(r"/collection/buylist\?vue=(\w+)",
                                  source.read_text(encoding="utf-8"))}
    assert vues
    assert vues <= set(re.findall(r'data-tab="(\w+)"', PAGE))
