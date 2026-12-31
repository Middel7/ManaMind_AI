"""Tâches de collecte : journal suivi par la page, pannes dites en français."""
from __future__ import annotations

import sys

import pytest
from sqlalchemy import text

import manamind.auth as auth
import manamind.routers.scrape as scrape
from manamind.routers.scrape import _append_log, _new_job


@pytest.fixture
def administrateur(client, monkeypatch):
    monkeypatch.setattr(auth, "get_current_user", lambda mm_token=None: {
        "id": 7, "email": "x@example.org", "display_name": "Essai", "role": "admin"})
    return client


@pytest.fixture
def base_en_panne(monkeypatch):
    def panne():
        raise RuntimeError("connection refused: secret")

    monkeypatch.setattr(scrape, "_make_engine", panne)
    monkeypatch.setattr(scrape, "_STATS_CACHE", {})


def test_l_administration_se_lit_sans_les_outils_de_collecte(monkeypatch):
    """L'image en ligne n'a ni Playwright ni BeautifulSoup : la première lecture échouait."""
    for nom in [nom for nom in sys.modules if nom.startswith("manamind.moxfield_scraper")]:
        monkeypatch.delitem(sys.modules, nom)
    for absent in ("bs4", "playwright"):
        monkeypatch.setitem(sys.modules, absent, None)
    with scrape._make_engine().connect() as conn:
        assert conn.execute(text("SELECT 1")).scalar() == 1


def test_le_compteur_ne_redescend_pas_quand_le_journal_est_coupe():
    job = _new_job()
    for i in range(1001):
        _append_log(job, f"ligne {i}")

    assert len(job["log"]) == 801
    assert job["log_total"] == 1001


def test_la_page_retrouve_toutes_les_lignes_malgre_les_coupes():
    """Rejoue le calcul de `follow` (admin.html) : 5 000 lignes, lues par paquets."""
    job = _new_job()
    seen = 0
    shown = []
    for i in range(5000):
        _append_log(job, str(i))
        if i % 5 == 4:
            logs, total = job["log"], job["log_total"]
            shown += [e["msg"] for e in logs[max(0, len(logs) - (total - seen)):]]
            seen = total

    assert shown == [str(i) for i in range(5000)]


def test_une_panne_se_dit_en_francais_et_sa_cause_va_au_journal(monkeypatch):
    monkeypatch.setitem(scrape._JOBS, "essai", _new_job())
    scrape._fail("essai", scrape._SCRAPE_FAILED, RuntimeError("browser has been closed"))

    job = scrape._JOBS["essai"]
    assert job["status"] == "error"
    assert job["error"] == scrape._SCRAPE_FAILED
    assert job["log"][-1]["msg"] == "RuntimeError : browser has been closed"


@pytest.mark.parametrize("methode, route", [
    ("GET", "/api/admin/stats"),
    ("POST", "/api/admin/stats/refresh"),
    ("GET", "/api/admin/commanders"),
    ("POST", "/api/admin/commanders/sync"),
])
def test_une_base_muette_ne_passe_pas_pour_vide(administrateur, base_en_panne, methode, route):
    """Des compteurs à zéro et une liste vide faisaient croire les tables effacées."""
    reponse = administrateur.request(methode, route)
    assert reponse.status_code == 500
    assert "Réessayez" in reponse.json()["error"]
    assert "secret" not in reponse.text


@pytest.mark.parametrize("methode, route", [("GET", "status"), ("POST", "stop")])
def test_une_tache_perdue_le_dit(administrateur, methode, route):
    reponse = administrateur.request(methode, f"/api/admin/scrape/{route}/inconnue")
    assert reponse.status_code == 404
    assert "redémarré" in reponse.json()["error"]


def test_une_tache_terminee_ne_s_arrete_plus(administrateur, monkeypatch):
    monkeypatch.setitem(scrape._JOBS, "essai", {**_new_job(), "status": "done"})
    reponse = administrateur.post("/api/admin/scrape/stop/essai")
    assert reponse.status_code == 400
    assert reponse.json()["error"] == "Cette tâche est déjà terminée."
