"""Recherches récentes : la liste exige une session."""
from __future__ import annotations

from fastapi.testclient import TestClient


def test_lire_les_recherches_exige_une_session(client: TestClient):
    assert client.get("/api/profile/recent-searches").status_code == 401


def test_enregistrer_une_recherche_exige_une_session(client: TestClient):
    assert client.post("/api/profile/recent-searches",
                       json={"term": "Sol Ring"}).status_code == 401
