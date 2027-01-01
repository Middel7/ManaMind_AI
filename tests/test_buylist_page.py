"""La page « Mes achats » : son intitulé, et l'adresse de ses vues."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "collection_buylist.html").read_text(encoding="utf-8")


def test_buylist_ne_vit_plus_que_dans_les_adresses_et_les_reglages():
    # L'adresse de la page, son API et ses réglages enregistrés gardent leur nom : des
    # favoris et des navigateurs s'en servent déjà.
    reste = re.sub(r"/api/v2/buylist|mm_buylist_\w+", "", PAGE)
    assert "buylist" not in reste.lower()
    assert re.search(r"<h1[^>]*>Mes achats</h1>", PAGE)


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
