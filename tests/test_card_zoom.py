"""Zoom des vignettes de cartes : la preference exige une session."""
from __future__ import annotations

from fastapi.testclient import TestClient


def test_lire_le_zoom_exige_une_session(client: TestClient):
    assert client.get("/api/profile/card-zoom").status_code == 401


def test_enregistrer_le_zoom_exige_une_session(client: TestClient):
    assert client.put("/api/profile/card-zoom", json={"zoom": 120}).status_code == 401
