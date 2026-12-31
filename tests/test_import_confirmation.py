"""Import : une liste confirmée deux fois n'est écrite qu'une fois.

Une coupure pendant l'envoi laissait croire à un échec : la liste repartait, et la
collection doublait. La base est ici en mémoire ; l'écriture dans la collection,
propre à PostgreSQL, est remplacée par une insertion toute simple.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from manamind import collection_store, import_store
from manamind.commanders import split_commanders
from manamind.routers import import_deck

MOI, VOISIN = 1, 2
CLE, AUTRE_CLE = "cle-de-la-liste-0001", "cle-de-la-liste-0002"
TABLES = ("user_collection", "user_moxfield_decks", "user_deck_cards", "user_import_receipts")


class Compte:
    """Le compte connecté, sa base, et ce qui doit rater."""

    def __init__(self, client, engine) -> None:
        self.client, self.engine = client, engine
        self.id = MOI
        self.panne = False

    def confirmer(self, *lignes, **corps):
        corps = {"import_key": CLE, "destinations": ["deck"], **corps,
                 "deck": {"entries": list(lignes)}}
        return self.client.post("/api/import/confirm", json=corps)

    def compte(self) -> dict[str, int]:
        with self.engine.connect() as conn:
            return {table: conn.execute(text(f"SELECT count(*) FROM {table}")).scalar()
                    for table in TABLES}

    def lire(self, sql: str) -> list[tuple]:
        with self.engine.connect() as conn:
            return [tuple(row) for row in conn.execute(text(sql))]


@pytest.fixture
def compte(client, monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    with engine.begin() as conn:
        for table in (
            "user_import_receipts (user_id INT, import_key TEXT, fingerprint TEXT, result TEXT,"
            " created_at TEXT, PRIMARY KEY (user_id, import_key))",
            "user_moxfield_decks (user_id INT, deck_id TEXT, moxfield_url TEXT, commander TEXT,"
            " name TEXT, UNIQUE (user_id, deck_id))",
            "user_deck_cards (user_id INT, deck_id TEXT, commander TEXT, card_name TEXT,"
            " quantity INT, UNIQUE (user_id, deck_id, card_name))",
            "user_collection (user_id INT, card_name TEXT, quantity INT, scryfall_id TEXT)",
        ):
            conn.execute(text(f"CREATE TABLE {table}"))
    essai = Compte(client, engine)

    def bulk_add(user_id, entries, *, session):
        if essai.panne:
            raise RuntimeError("coupure au milieu de l'écriture")
        session.execute(text("INSERT INTO user_collection VALUES (:uid, :name, :quantity, :sid)"), [
            {"uid": user_id, "name": e["name"], "quantity": e["quantity"], "sid": e["scryfall_id"]}
            for e in entries])
        return {"added": len(entries), "copies": sum(e["quantity"] for e in entries), "errors": [],
                "unknown": sorted({e["name"] for e in entries if not e["scryfall_id"]})}

    monkeypatch.setattr(import_store, "SessionLocal", sessionmaker(bind=engine))
    monkeypatch.setattr(collection_store, "bulk_add", bulk_add)
    monkeypatch.setattr(import_deck, "get_current_user", lambda mm_token: {"id": essai.id})
    return essai


def _ligne(nom: str, quantite: int = 1, zone: str = "mainboard", etat: str = "exact_printing",
           **plus) -> dict:
    return {"raw_name": nom, "canonical_name": nom, "quantity": quantite, "zone": zone,
            "resolution_status": etat, "scryfall_id": f"id-{nom}"[:36], **plus}


KRENKO = _ligne("Krenko, Mob Boss", zone="commander")
LISTE = [KRENKO, _ligne("Sol Ring"), _ligne("Mountain", 30, scryfall_id=None)]


# ── Une seule écriture ────────────────────────────────────────────────────────

def test_le_meme_envoi_deux_fois_n_ecrit_qu_une_fois(compte):
    premier = compte.confirmer(*LISTE, destinations=["deck", "collection"]).json()
    ecrit = compte.compte()
    second = compte.confirmer(*LISTE, destinations=["deck", "collection"]).json()
    assert (premier["already_imported"], second["already_imported"]) == (False, True)
    assert {**second, "already_imported": False} == premier
    assert compte.compte() == ecrit == {
        "user_collection": 3, "user_moxfield_decks": 1, "user_deck_cards": 3, "user_import_receipts": 1}


def test_la_reponse_dit_ce_qui_a_ete_ecrit(compte):
    reponse = compte.confirmer(*LISTE, destinations=["deck", "collection"]).json()
    deck_id, = compte.lire("SELECT deck_id FROM user_moxfield_decks")[0]
    assert reponse["deck"] == {"deck_id": deck_id, "name": "Krenko, Mob Boss",
                               "commander": "Krenko, Mob Boss", "cards": 3, "copies": 32}
    assert reponse["collection"] == {"lines": 3, "copies": 32, "unknown_edition": 1}
    assert reponse["destinations"] == ["deck", "collection"]


def test_un_import_fait_recompter_les_lignes_du_compte(compte, monkeypatch):
    """Sans quoi « Mes decks » mettait 25 s à s'ouvrir après un premier import."""
    recomptes = []
    monkeypatch.setattr(import_store, "refresh_statistics", recomptes.append)
    compte.confirmer(*LISTE)
    compte.confirmer(*LISTE)   # le même envoi, deux fois : rien de neuf à compter
    assert len(recomptes) == 1


def test_deux_listes_differentes_font_deux_imports(compte):
    compte.confirmer(*LISTE)
    assert compte.confirmer(*LISTE[:2], import_key=AUTRE_CLE).json()["ok"] is True
    assert compte.compte()["user_moxfield_decks"] == 2


def test_la_meme_liste_sous_une_autre_cle_demande_confirmation(compte):
    compte.confirmer(*LISTE, destinations=["deck", "collection"])
    ecrit = compte.compte()
    # Le fichier redéposé n'a pas gardé l'ordre des lignes : c'est la même liste.
    doublon = compte.confirmer(*reversed(LISTE), destinations=["collection"], import_key=AUTRE_CLE)
    assert doublon.status_code == 200
    assert doublon.json() == {"ok": False, "duplicate": {
        "minutes": 0, "deck": None, "collection": {"copies": 32}}}
    assert compte.compte() == ecrit

    assume = compte.confirmer(*LISTE, destinations=["collection"], import_key=AUTRE_CLE,
                              allow_duplicate=True).json()
    assert (assume["ok"], assume["already_imported"]) == (True, False)
    assert compte.compte()["user_collection"] == 6


def test_une_liste_corrigee_puis_redeposee_se_reconnait(compte):
    """La correction changeait l'empreinte : la même liste entrait une seconde fois."""
    deposee, corps = "0123456789abcdef" * 4, {"destinations": ["collection"]}
    compte.confirmer(*LISTE, _ligne("Counterspell"), fingerprint=deposee, **corps)
    seconde = [*LISTE, _ligne("Contresort mal écrit", etat="unresolved"),
               _ligne("Duress", zone="sideboard")]
    corps |= {"import_key": AUTRE_CLE, "fingerprint": deposee}
    assert compte.confirmer(*seconde, **corps).json()["duplicate"]["collection"]["copies"] == 33
    # Sa réserve, laissée de côté la première fois, n'est pas un doublon.
    assert compte.confirmer(*seconde, zones=["sideboard"], **corps).json()["ok"] is True


DECK, RESERVE = "mainboard", "sideboard"


@pytest.mark.parametrize("imports, demande, en_double", [
    ([[DECK]], [DECK, RESERVE], 31),
    ([[DECK, RESERVE]], [DECK], 31),
    ([[DECK], [RESERVE]], [DECK, RESERVE], 33),
])
def test_une_partie_deja_importee_se_signale(compte, imports, demande, en_double):
    """Le deck seul, puis le deck et sa réserve : le deck entrait deux fois sans question."""
    liste = [*LISTE, _ligne("Duress", 2, zone=RESERVE)]
    corps = {"destinations": ["collection"], "fingerprint": "0123456789abcdef" * 4}
    for numero, zones in enumerate(imports):
        assert compte.confirmer(*liste, zones=zones, import_key=f"{CLE}-{numero}", **corps).json()["ok"]
    reponse = compte.confirmer(*liste, zones=demande, import_key=AUTRE_CLE, **corps).json()
    assert reponse["duplicate"] == {"minutes": 0, "deck": None, "collection": {"copies": en_double}}


def test_un_deck_puis_une_collection_se_signalent_ensemble(compte):
    deck = compte.confirmer(*LISTE, destinations=["deck"]).json()["deck"]
    compte.confirmer(*LISTE, destinations=["collection"], import_key=AUTRE_CLE)
    doublon = compte.confirmer(*LISTE, destinations=["deck", "collection"],
                               import_key="cle-de-la-liste-0003").json()["duplicate"]
    assert (doublon["deck"], doublon["collection"]) == (deck, {"copies": 32})


def test_une_liste_lue_porte_son_empreinte_quel_que_soit_l_ordre(compte):
    def lue(texte):
        return compte.client.post("/api/import/parse", json={"text": texte}).json()["fingerprint"]
    assert lue("1 Sol Ring\n2 Duress") == lue("2 Duress\n1 Sol Ring") != lue("1 Sol Ring")


@pytest.mark.parametrize("abimee", ["", "trop court", 12, ["a"], "g" * 64])
def test_une_empreinte_abimee_se_recalcule(compte, abimee):
    compte.confirmer(*LISTE)
    reponse = compte.confirmer(*LISTE, import_key=AUTRE_CLE, fingerprint=abimee).json()
    assert reponse["ok"] is False and reponse["duplicate"]["deck"]


def test_la_meme_liste_en_deck_puis_en_collection_n_est_pas_un_doublon(compte):
    compte.confirmer(*LISTE, destinations=["deck"])
    assert compte.confirmer(*LISTE, destinations=["collection"], import_key=AUTRE_CLE).json()["ok"]


def test_un_deck_supprime_entre_temps_se_reimporte_sans_question(compte):
    compte.confirmer(*LISTE)
    with compte.engine.begin() as conn:
        conn.execute(text("DELETE FROM user_moxfield_decks"))
    assert compte.confirmer(*LISTE, import_key=AUTRE_CLE).json()["ok"] is True


def test_le_lendemain_la_meme_liste_ne_surprend_plus(compte):
    compte.confirmer(*LISTE)
    hier = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat(" ")
    with compte.engine.begin() as conn:
        conn.execute(text("UPDATE user_import_receipts SET created_at = :hier"), {"hier": hier})
    assert compte.confirmer(*LISTE, import_key=AUTRE_CLE).json()["ok"] is True


def test_un_echec_au_milieu_ne_laisse_rien(compte):
    compte.panne = True
    echec = compte.confirmer(*LISTE, destinations=["deck", "collection"])
    assert echec.status_code == 500
    assert set(compte.compte().values()) == {0}

    compte.panne = False
    reprise = compte.confirmer(*LISTE, destinations=["deck", "collection"]).json()
    assert (reprise["ok"], reprise["already_imported"]) == (True, False)
    assert compte.compte()["user_deck_cards"] == 3


def test_la_cle_d_un_compte_ne_sert_pas_a_un_autre(compte):
    a_moi = compte.confirmer(*LISTE).json()
    compte.id = VOISIN
    a_lui = compte.confirmer(*LISTE).json()
    assert a_lui["already_imported"] is False
    assert a_lui["deck"]["deck_id"] != a_moi["deck"]["deck_id"]
    assert compte.lire("SELECT user_id FROM user_moxfield_decks ORDER BY 1") == [(MOI,), (VOISIN,)]


def test_sans_cle_chaque_envoi_s_ecrit(compte):
    for _ in range(2):
        assert compte.confirmer(*LISTE, import_key=None).json()["ok"] is True
    assert compte.compte()["user_moxfield_decks"] == 2
    assert compte.compte()["user_import_receipts"] == 0


def test_un_recu_ancien_est_purge_a_l_ecriture_suivante(compte):
    vieux = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat(" ")
    with compte.engine.begin() as conn:
        conn.execute(text("INSERT INTO user_import_receipts VALUES (1, 'vieux', 'x', :r, :d)"),
                     {"r": json.dumps({}), "d": vieux})
    compte.confirmer(*LISTE)
    assert compte.lire("SELECT import_key FROM user_import_receipts") == [(CLE,)]


def test_un_import_deja_en_cours_se_dit_sans_rien_ecrire(compte, monkeypatch):
    def occupe(*args, **kwargs):
        raise import_store.ImportBusy

    monkeypatch.setattr(import_store, "import_once", occupe)
    refus = compte.confirmer(*LISTE)
    assert refus.status_code == 409
    assert "déjà en cours" in refus.json()["error"]


# ── Où vont les cartes ────────────────────────────────────────────────────────

def test_un_deck_n_ajoute_rien_a_la_collection(compte):
    reponse = compte.confirmer(*LISTE).json()
    assert reponse["collection"] is None
    assert compte.compte()["user_collection"] == 0


def test_la_collection_seule_ne_cree_pas_de_deck(compte):
    reponse = compte.confirmer(*LISTE, destinations=["collection"]).json()
    assert reponse["deck"] is None
    assert compte.compte()["user_moxfield_decks"] == 0


def test_la_destination_au_singulier_reste_comprise(compte):
    reponse = compte.confirmer(*LISTE, destinations=None, destination="collection").json()
    assert reponse["destinations"] == ["collection"]


def test_sans_commandant_le_deck_se_cree_et_la_reponse_le_dit(compte):
    reponse = compte.confirmer(*LISTE[1:]).json()
    assert (reponse["deck"]["name"], reponse["deck"]["commander"]) == ("Deck importé", None)
    assert compte.lire("SELECT commander FROM user_moxfield_decks") == [("Unknown",)]


def test_une_paire_de_commandants_est_enregistree_ensemble(compte):
    paire = [_ligne("Tymna the Weaver", zone="commander"),
             _ligne("Thrasios, Triton Hero", zone="commander")]
    deck = compte.confirmer(*paire, _ligne("Sol Ring")).json()["deck"]
    assert deck["name"] == "Thrasios, Triton Hero / Tymna the Weaver"
    assert split_commanders(deck["commander"]) == ["Thrasios, Triton Hero", "Tymna the Weaver"]
    assert deck["cards"] == 3


def test_le_nom_saisi_passe_avant_celui_du_commandant(compte):
    assert compte.confirmer(*LISTE, deck_name="  Mes gobelins ").json()["deck"]["name"] == "Mes gobelins"


def test_seules_les_parties_choisies_sont_ecrites(compte):
    compte.confirmer(*LISTE, _ligne("Negate", zone="sideboard"))
    assert ("Negate",) not in compte.lire("SELECT card_name FROM user_deck_cards")
    compte.confirmer(*LISTE, _ligne("Negate", zone="sideboard"), import_key=AUTRE_CLE,
                     zones=["sideboard"])
    assert ("Negate",) in compte.lire("SELECT card_name FROM user_deck_cards")


def test_une_ligne_non_reconnue_reste_dehors_et_se_dit(compte):
    reponse = compte.confirmer(*LISTE, _ligne("Zzz", etat="unresolved")).json()
    assert reponse["skipped"] == 1
    assert "Zzz" in reponse["errors"][0]
    assert ("Zzz",) not in compte.lire("SELECT card_name FROM user_deck_cards")


# ── Refus ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("corps, attendu", [
    ({"zones": []}, "Choisissez au moins une partie"),
    ({"zones": ["sideboard"]}, "Aucune carte reconnue"),
    ({"destinations": ["poubelle"]}, "Choisissez où vont ces cartes"),
    ({"destinations": None}, "Choisissez où vont ces cartes"),
    ({"import_key": "court"}, "illisible"),
])
def test_une_demande_incomplete_est_refusee_en_francais(compte, corps, attendu):
    refus = compte.confirmer(*LISTE, **corps)
    assert refus.status_code == 400
    assert attendu in refus.json()["error"]
    assert set(compte.compte().values()) == {0}


@pytest.mark.parametrize("etape", ["parse", "resolve", "confirm"])
def test_un_corps_abime_est_refuse_en_francais(compte, etape):
    refus = compte.client.post(f"/api/import/{etape}", content=b"{pas du json",
                               headers={"Content-Type": "application/json"})
    assert refus.status_code == 400
    assert "liste" in refus.json()["error"]


@pytest.mark.parametrize("entrees", [
    "texte", [1, 2], [{"quantity": "beaucoup"}], [{"zone": "nulle-part"}], [{}] * 2001,
])
def test_une_liste_trafiquee_ne_passe_pas(compte, entrees):
    refus = compte.client.post("/api/import/confirm", json={
        "deck": {"entries": entrees}, "destinations": ["deck"]})
    assert refus.status_code == 400
    assert set(compte.compte().values()) == {0}


def test_les_quantites_renvoyees_par_la_page_restent_bornees(compte):
    compte.confirmer(_ligne("Mountain", 999999), _ligne("Sol Ring", -4))
    assert compte.lire("SELECT card_name, quantity FROM user_deck_cards ORDER BY 1") == [
        ("Mountain", 1000), ("Sol Ring", 1)]


# ── Ce qu'une ligne devient dans la collection ────────────────────────────────

class _Impression:
    def __init__(self, lang: str) -> None:
        self.id = 7
        self._mapping = {"id": 7, "card_id": 70, "scryfall_id": "promo", "set_code": "PMEI",
                         "collector_number": "12", "lang": lang}


def _rangee(ligne: dict, impressions=None, cartes=None) -> dict:
    return collection_store._bulk_row(None, MOI, {"quantity": 1, **ligne}, impressions or {}, cartes or {})


def test_sans_langue_ecrite_l_exemplaire_prend_celle_de_son_impression():
    rangee = _rangee({"name": "Sol Ring", "scryfall_id": "promo"}, {"promo": _Impression("ja")})
    assert (rangee["lang"], rangee["set"], rangee["num"], rangee["printing_id"]) == ("ja", "PMEI", "12", 7)


def test_la_langue_ecrite_designe_l_impression_de_cette_langue(monkeypatch):
    class Francaise:
        id, scryfall_id = 8, "promo-fr"

    monkeypatch.setattr(collection_store, "_localized_printing", lambda session, printing, lang: Francaise)
    rangee = _rangee({"name": "Sol Ring", "scryfall_id": "promo", "language": "fr"},
                     {"promo": _Impression("en")})
    assert (rangee["lang"], rangee["printing_id"], rangee["sid"]) == ("fr", 8, "promo-fr")


def test_un_nom_seul_entre_sans_edition_et_en_anglais():
    rangee = _rangee({"name": "Forest", "quantity": 10}, cartes={"Forest": 5})
    assert (rangee["card_id"], rangee["printing_id"], rangee["set"], rangee["lang"]) == (5, None, None, "en")
    assert rangee["raw"] == "10 Forest"
