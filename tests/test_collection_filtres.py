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


@pytest.fixture
def lues(monkeypatch):
    """Ce que la route demande à chaque lecture : la liste, puis ce que l'on n'a pas."""
    recus = {"list_items": [], "missing_game_changers": []}
    monkeypatch.setattr(collection_v2, "_user", lambda _: {"id": MOI})
    monkeypatch.setattr(collection_v2.store, "list_items", lambda _compte, **filtres:
                        recus["list_items"].append(filtres) or {"items": []})
    monkeypatch.setattr(collection_v2.store, "missing_game_changers", lambda _compte, **filtres:
                        recus["missing_game_changers"].append(filtres) or [{"card_name": "Mox"}])
    return recus


# Tout ce que la liste sait lire, relevé avant que `lues` ne la remplace.
LECTURE = set(inspect.signature(collection_store.list_items).parameters) - {"user_id"}
# Le nom sous lequel la page lit les cartes que l'on n'a pas.
ABSENTES = re.search(r"missing = data\.(\w+)", PAGE).group(1)


@pytest.mark.parametrize("valeur, demande", [
    (dict(PASTILLES).get("game_changer"), True), ("", False), ("x", False)])
def test_la_route_comprend_la_pastille(client, lues, valeur, demande):
    reponse = client.get(f"/api/v2/collection?game_changer={valeur}")
    assert reponse.status_code == 200
    assert [filtres["game_changer"] for filtres in lues["list_items"]] == [demande]
    # Sans la pastille, la page reste ce qu'elle était : rien de plus à lire.
    assert reponse.json().get(ABSENTES) == ([{"card_name": "Mox"}] if demande else None)
    assert len(lues["missing_game_changers"]) == demande


def test_ce_que_l_on_n_a_pas_suit_les_filtres_de_la_liste(client, lues):
    client.get("/api/v2/collection?game_changer=yes&search=tutor&colors=U,B&types=Instant"
               "&rarities=rare&sets=DMR&finishes=foil&in_deck=no&edition=unknown&sort=mana")
    liste, absentes = lues["list_items"][0], lues["missing_game_changers"][0]
    assert set(liste) == LECTURE
    assert absentes == {cle: valeur for cle, valeur in liste.items()
                        if cle not in ("game_changer", "limit", "offset")}
    assert all(absentes.values())


def test_seule_la_premiere_page_dit_ce_que_l_on_n_a_pas(client, lues):
    suite = client.get("/api/v2/collection?game_changer=yes&offset=60").json()
    assert ABSENTES not in suite and lues["missing_game_changers"] == []


# ── Les Game Changers que l'on n'a pas ───────────────────────────────────────

@pytest.fixture
def absentes(monkeypatch):
    """Cinq Game Changers au catalogue : deux possédés, dont un enregistré sous sa seule
    face avant, un que l'on suppose avoir, un qu'un deck cite, et un dernier.

    La requête est propre à PostgreSQL : le test la lit, sans la jouer."""
    catalogue = ["Ancient Tomb", "Mana Vault", "Rhystic Study",
                 "Tergrid, God of Fright // Tergrid's Lantern", "The One Ring"]
    inventaire = Inventaire(
        {"rhystic study": 1, "tergrid, god of fright": 1},
        {"rhystic study": {"atraxa": 1}, "ancient tomb": {"atraxa": 1}},
        supposees={"mana vault": "Mana Vault"})
    requetes = []

    def execute(requete, parametres):
        requetes.append((str(requete), parametres))
        noms = catalogue if "FROM scryfall_cards sc" in str(requete) else []
        return SimpleNamespace(fetchall=lambda: [SimpleNamespace(
            card_name=nom, scryfall_id=f"id-{nom}", set_code="C21", image_small=None,
            image_normal=None, unit_price=None) for nom in noms])

    @contextmanager
    def session():
        yield SimpleNamespace(execute=execute)

    monkeypatch.setattr(collection_store, "SessionLocal", session)
    monkeypatch.setattr(Inventaire, "charger", classmethod(lambda *_: inventaire))

    def lire(**filtres):
        requetes.clear()
        return collection_store.missing_game_changers(MOI, **filtres), requetes
    return lire


def test_une_carte_que_l_on_a_n_est_pas_grisee(absentes):
    """Une carte seulement supposée l'est : rien ne dit qu'on l'ait."""
    cartes, _ = absentes()
    assert [carte["card_name"] for carte in cartes] == [
        "Ancient Tomb", "Mana Vault", "The One Ring"]
    assert all(carte["game_changer"] and carte["owned"] == 0 for carte in cartes)
    assert [carte["status"] for carte in cartes] == ["missing", "assumed", "missing"]


@pytest.mark.parametrize("valeur, noms", [
    ("yes", ["Ancient Tomb"]), ("no", ["Mana Vault", "The One Ring"])])
def test_un_deck_peut_citer_une_carte_que_l_on_n_a_pas(absentes, valeur, noms):
    assert [carte["card_name"] for carte in absentes(in_deck=valeur)[0]] == noms


@pytest.mark.parametrize("filtre", [
    {"finishes": ["foil"]}, {"edition": "unknown"}, {"in_deck": "free"}, {"in_deck": "taken"}])
def test_un_filtre_sur_ses_exemplaires_ne_montre_rien_d_autre(absentes, filtre):
    """« Foil » ou « Disponible » décrivent ce que l'on a : une carte absente n'y répond pas."""
    assert absentes(**filtre) == ([], [])


def test_l_edition_montree_repond_aux_filtres(absentes):
    """Sous « Dominaria Remastered », une carte se voit dans cette extension, et une rareté
    est celle de l'édition que l'on regarde."""
    requete, parametres = absentes(sets=["dmr"], rarities=["Mythic"], colors=["u"],
                                   types=["Instant"], nom="tutor", motif="tutor")[1][0]
    edition = re.search(r"JOIN LATERAL \((.*?)LIMIT 1", requete, re.DOTALL).group(1)
    assert "= ANY(:sets)" in edition and "= ANY(:rarities)" in edition
    assert {cle: parametres[cle] for cle in ("sets", "rarities", "colors", "type0", "nom")} == {
        "sets": ["DMR"], "rarities": ["mythic"], "colors": ["U"], "type0": "%Instant%",
        "nom": "tutor"}
    # Tout ce que la requête attend lui est donné, et rien de plus.
    assert set(re.findall(r"(?<!:):([a-z]\w*)", requete)) == set(parametres)


def test_couleurs_et_types_se_lisent_pareil_des_deux_cotes(absentes):
    """Sous « Bleu », une carte bleue ne doit pas manquer d'un côté et paraître de l'autre."""
    filtres = {"colors": ["u", "C"], "types": ["Instant", "Sorcery"]}
    conditions = collection_store._filtres_de_carte(**filtres, params={})
    _, requetes = absentes(**filtres)
    collection_store.list_items(MOI, **filtres)
    assert len(conditions) == 2
    for requete, parametres in requetes[:2]:
        assert all(condition in requete for condition in conditions)
        assert (parametres["colors"], parametres["type1"]) == (["U"], "%Sorcery%")


@pytest.mark.parametrize("tri", [*collection_store.SORTS, "inconnu"])
def test_chaque_tri_de_la_liste_vaut_pour_ce_que_l_on_n_a_pas(absentes, tri):
    """Ni date d'ajout, ni quantité : un tri qui les lirait ferait échouer la page entière."""
    requete = absentes(sort=tri)[1][0][0]
    lues, tri_lu = requete.split("JOIN LATERAL")[0], requete.rsplit("ORDER BY", 1)[1]
    colonnes = set(re.findall(r"\b[a-z_]+\b", tri_lu))
    assert colonnes and all(re.search(rf"\b{colonne}\b", lues) for colonne in colonnes)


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
    envoi = _bloc("const listUrl = (page) => '/api/v2/collection' + MM.api.qs({", "});")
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
