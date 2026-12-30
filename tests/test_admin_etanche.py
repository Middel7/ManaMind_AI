"""Aucune route d'administration n'échappe au contrôle du rôle."""

import re

PREFIXE = "/api/admin"


def _routes_admin():
    """Toutes les opérations d'administration, lues dans le schéma OpenAPI.

    Pas `server.app.routes` : avec FastAPI 0.139, un routeur inclus y reste un
    seul objet, dont les routes n'apparaissent pas. Le test passerait à vide.
    """
    import server
    return sorted((methode.upper(), re.sub(r"\{[^}]+\}", "1", chemin))
                  for chemin, operations in server.app.openapi()["paths"].items()
                  if chemin.startswith(PREFIXE) for methode in operations)


def _reponses_inattendues(client, attendu):
    return [(m, c, code) for m, c in _routes_admin()
            if (code := client.request(m, c, json={}).status_code) != attendu]


def test_le_parcours_ne_tourne_pas_a_vide():
    assert len(_routes_admin()) >= 20


def test_sans_session_401(client):
    client.cookies.clear()
    assert _reponses_inattendues(client, 401) == []


def test_compte_ordinaire_403(client, monkeypatch):
    import manamind.auth as auth
    monkeypatch.setattr(auth, "get_current_user", lambda mm_token=None: {
        "id": 7, "email": "x@example.org", "display_name": "Essai", "role": "user"})
    assert _reponses_inattendues(client, 403) == []
