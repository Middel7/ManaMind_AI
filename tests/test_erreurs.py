"""Réponses d'erreur : en français, au même format, et une vraie page pour les
adresses perdues.

FastAPI, Starlette et slowapi répondent en anglais par défaut ; ces messages
finissaient tels quels dans les notifications de l'application.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from slowapi import Limiter
from slowapi.util import get_remote_address

NAVIGATEUR = {"accept": "text/html,application/xhtml+xml,*/*;q=0.8"}


@pytest.fixture(scope="module")
def essai(tmp_path_factory):
    """Petite application qui échoue de toutes les façons utiles."""
    from manamind.routers.erreurs import installer

    page = tmp_path_factory.mktemp("page") / "introuvable.html"
    page.write_text("<!DOCTYPE html><title>Page introuvable</title>", encoding="utf-8")

    app = FastAPI()
    limiteur = Limiter(key_func=get_remote_address)
    app.state.limiter = limiteur
    installer(app, page)

    @app.get("/api/panne")
    def panne():
        raise RuntimeError("mot de passe de la base : secret")

    @app.get("/api/nombre")
    def nombre(quantite: int, page: int = 1):
        return quantite

    @app.get("/api/refus")
    def refus():
        raise HTTPException(status_code=409, detail="Cette extension est déjà ouverte.")

    @app.get("/api/sans-texte")
    def sans_texte():
        raise HTTPException(status_code=403)

    @app.get("/api/rafale")
    @limiteur.limit("1/minute")
    def rafale(request: Request):
        return {"ok": True}

    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


# ── Adresses perdues ──────────────────────────────────────────────────────────

def test_une_adresse_perdue_ouvre_une_page(client):
    reponse = client.get("/une-adresse-qui-n-existe-pas", headers=NAVIGATEUR)
    assert reponse.status_code == 404
    assert reponse.headers["content-type"].startswith("text/html")
    assert "Page introuvable" in reponse.text
    # Une adresse peut être créée plus tard : l'absence ne se garde pas en mémoire.
    assert reponse.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("adresse", [
    "/api/v2/inconnue", "/static/js/absent.js", "/admin/inconnue", "/auth/inconnue",
])
def test_une_adresse_de_machine_ne_recoit_pas_de_page(client, adresse):
    reponse = client.get(adresse, headers=NAVIGATEUR)
    assert reponse.status_code == 404
    assert reponse.json()["error"] == "Introuvable."


def test_un_appel_sans_navigateur_recoit_du_json(client):
    reponse = client.get("/une-adresse-qui-n-existe-pas")
    assert reponse.status_code == 404
    assert reponse.json()["error"] == "Introuvable."


@pytest.mark.parametrize("fichier", [".env", "alembic.ini", "pyproject.toml", "uv.lock", ".git/config"])
def test_les_fichiers_sensibles_restent_introuvables(client, fichier):
    assert client.get(f"/{fichier}", headers=NAVIGATEUR).status_code == 404


# ── Erreurs d'API ─────────────────────────────────────────────────────────────

def test_une_methode_refusee_parle_francais(client):
    reponse = client.post("/collection")
    assert reponse.status_code == 405
    assert reponse.json()["error"] == "Action non prise en charge : rechargez la page."
    assert "GET" in reponse.headers["allow"]


def test_une_valeur_invalide_nomme_les_champs(essai):
    reponse = essai.get("/api/nombre?quantite=beaucoup&page=deux")
    assert reponse.status_code == 422
    assert reponse.json()["error"] == "Demande refusée, valeur à revoir : quantite, page."


def test_une_adresse_de_page_mal_formee_est_une_page_perdue(client):
    reponse = client.get("/collection/themes/abc", headers={"accept": "text/html"})
    assert reponse.status_code == 404
    assert "text/html" in reponse.headers["content-type"]


def test_le_message_de_l_application_est_conserve(essai):
    assert essai.get("/api/refus").json() == {"error": "Cette extension est déjà ouverte."}


def test_un_code_sans_texte_recoit_un_texte_francais(essai):
    assert essai.get("/api/sans-texte").json()["error"] == "Vous n’avez pas accès à cette page."


def test_une_panne_ne_devoile_rien(essai):
    reponse = essai.get("/api/panne")
    assert reponse.status_code == 500
    assert reponse.json()["error"] == "Une erreur est survenue. Réessayez dans un instant."
    assert "secret" not in reponse.text


def test_une_rafale_dit_quand_reessayer(essai):
    assert essai.get("/api/rafale").status_code == 200
    reponse = essai.get("/api/rafale")
    assert reponse.status_code == 429
    assert reponse.json()["error"] == "Trop de tentatives. Patientez une minute avant de réessayer."
    assert reponse.headers["retry-after"] == "60"
