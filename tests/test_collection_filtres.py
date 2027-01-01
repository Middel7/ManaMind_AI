"""Filtrer sa collection : les Game Changers, et ce que la page doit à chacun de ses filtres."""
from __future__ import annotations

import inspect
import re
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from manamind import collection_store
from manamind.disponibilite import Inventaire
from manamind.routers import collection_v2

MOI, VOISIN = 1, 2
PAGE = (Path(__file__).resolve().parents[1] / "collection.html").read_text(encoding="utf-8")
# (filtre, valeur) des pastilles écrites dans la page ; les autres viennent des données.
PASTILLES = re.findall(
    r'<button class="chip" type="button" data-key="(\w+)" data-value="(\w+)"', PAGE)

# La résolution des éditions est propre à PostgreSQL. Seule compte ici la carte de
# chaque ligne : les éditions restent vides.
_JOINTURES = """
    LEFT JOIN scryfall_cards sc ON sc.id = uc.card_id
    LEFT JOIN editions pd ON FALSE
    LEFT JOIN editions pf ON FALSE
    LEFT JOIN editions pp ON FALSE
    LEFT JOIN extensions st ON FALSE
"""


@pytest.fixture
def collection(monkeypatch):
    """Rhystic Study en deux éditions, Sol Ring, et un nom que le catalogue ignore.
    Un voisin possède aussi un Game Changer."""
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    with engine.begin() as conn:
        for requete in (
            "CREATE TABLE scryfall_cards (id INT, type_line TEXT, mana_cost TEXT, mana_value REAL,"
            " colors TEXT, color_identity TEXT, oracle_text TEXT, game_changer BOOLEAN)",
            "CREATE TABLE editions (scryfall_id TEXT, set_code TEXT, collector_number TEXT,"
            " rarity TEXT, image_small TEXT, image_normal TEXT, scryfall_uri TEXT, artist TEXT)",
            "CREATE TABLE extensions (name TEXT, icon_svg_uri TEXT)",
            "CREATE TABLE user_collection (id INTEGER PRIMARY KEY, user_id INT, card_id INT,"
            " card_name TEXT, quantity INT DEFAULT 1, finish TEXT, language TEXT, condition TEXT,"
            " location TEXT, note TEXT, added_at TEXT, updated_at TEXT, printing_id INT,"
            " set_code TEXT, collector_number TEXT)",
            "INSERT INTO scryfall_cards (id, game_changer) VALUES (1, TRUE), (2, FALSE)",
            "INSERT INTO user_collection (user_id, card_id, card_name, set_code, quantity) VALUES"
            " (1, 1, 'Rhystic Study', 'JMP', 3), (1, 1, 'Rhystic Study', 'PCY', 1),"
            " (1, 2, 'Sol Ring', 'C21', 1), (1, NULL, 'Carte inconnue', NULL, 1),"
            " (2, 1, 'Rhystic Study', 'PCY', 1)",
        ):
            conn.execute(text(requete))
    ouvrir = sessionmaker(bind=engine)

    @contextmanager
    def session():
        """Les couleurs, types, raretés et extensions, propres à PostgreSQL, sont vides."""
        with ouvrir() as vraie:
            def execute(requete, parametres=None):
                if "LATERAL" in str(requete):
                    return SimpleNamespace(fetchall=lambda: [])
                return vraie.execute(requete, parametres)
            yield SimpleNamespace(execute=execute)

    monkeypatch.setattr(collection_store, "SessionLocal", session)
    monkeypatch.setattr(collection_store, "_ENRICH_SQL", _JOINTURES)
    monkeypatch.setattr(collection_store, "_UNIT_PRICE_SQL", "NULL")
    monkeypatch.setattr(collection_store, "_deck_usage", lambda *_: {})
    monkeypatch.setattr(Inventaire, "charger", classmethod(lambda *_: Inventaire({}, {})))


def test_le_filtre_garde_chaque_exemplaire_d_un_game_changer(collection):
    page = collection_store.list_items(MOI, game_changer=True)
    assert [(carte["card_name"], carte["set_code"]) for carte in page["items"]] == [
        ("Rhystic Study", "JMP"), ("Rhystic Study", "PCY")]
    # Exactement les vignettes qui portent la pastille « GC ».
    toutes = collection_store.list_items(MOI)
    assert toutes["total"] == 4
    assert [c["id"] for c in toutes["items"] if c["game_changer"]] == [
        c["id"] for c in page["items"]]


@pytest.mark.parametrize("compte, lignes", [(MOI, 2), (VOISIN, 1), (3, 0)])
def test_le_nombre_annonce_est_celui_de_la_liste(collection, compte, lignes):
    """Des lignes, comme les autres filtres : deux éditions d'une carte en font deux, et
    trois exemplaires de la même n'en font qu'une."""
    assert collection_store.facets(compte)["game_changers"] == lignes
    assert collection_store.list_items(compte, game_changer=True)["total"] == lignes


@pytest.mark.parametrize("valeur, demande", [
    (dict(PASTILLES).get("game_changer"), True), ("", False), ("x", False)])
def test_la_route_comprend_la_pastille(client, monkeypatch, valeur, demande):
    recus = []
    monkeypatch.setattr(collection_v2, "_user", lambda _: {"id": MOI})
    monkeypatch.setattr(collection_v2.store, "list_items",
                        lambda _compte, **filtres: recus.append(filtres) or {"items": []})
    assert client.get(f"/api/v2/collection?game_changer={valeur}").status_code == 200
    assert [filtres["game_changer"] for filtres in recus] == [demande]


# ── La page ──────────────────────────────────────────────────────────────────

def _bloc(debut: str, fin: str) -> str:
    return re.search(re.escape(debut) + r"(.*?)" + re.escape(fin), PAGE, re.DOTALL).group(1)


def _filtres() -> set[str]:
    filtres = set(re.findall(r"(\w+):", _bloc("const DEFAULTS = {", "};"))) - {"search", "sort"}
    assert {"colors", "set", "in_deck", "edition", "game_changer"} <= filtres
    return filtres


def test_chaque_filtre_s_envoie_se_rappelle_et_se_leve():
    """Oublié dans l'un des trois, un filtre restait posé sans que rien ne le dise."""
    filtres = _filtres()
    envoi = _bloc("const query = MM.api.qs({", "});")
    assert {cle for cle in filtres if f"state.{cle}" not in envoi} == set()
    # La route ignore sans rien dire un nom qu'elle ne connaît pas.
    connus = set(inspect.signature(collection_v2.api_list).parameters)
    assert set(re.findall(r"(\w+): state\.", envoi)) <= connus
    remise_a_zero = _bloc("    reset() {", "\n    },")
    assert {cle for cle in filtres if f"state.{cle} = " not in remise_a_zero} == set()
    rappel = _bloc("function activeFilters() {", "\n  }")
    en_liste = set(re.findall(r"^    (\w+): ", _bloc("const LABELS = {\n", "\n  };"), re.MULTILINE))
    assert {cle for cle in filtres - en_liste if f"if (state.{cle})" not in rappel} == set()


def test_la_page_montre_chaque_compte_que_le_serveur_lui_donne(collection):
    comptes = collection_store.facets(MOI)
    assert {cle for cle in comptes if f"facets.{cle}" not in PAGE} == set()


def test_chaque_pastille_regle_un_filtre_de_la_page():
    assert {"in_deck", "edition", "game_changer"} == set(dict(PASTILLES)) <= _filtres()
    # Une pastille sans filtre connu ne réglerait rien.
    assert PAGE.count('<button class="chip" type="button"') == len(PASTILLES)
