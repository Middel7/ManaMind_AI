"""Nouveautés de la buylist : la liste exige une session."""
from __future__ import annotations

from fastapi.testclient import TestClient


def test_les_nouveautes_exigent_une_session(client: TestClient):
    assert client.get("/api/v2/buylist/new").status_code == 401
