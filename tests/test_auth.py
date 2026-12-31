"""Tests critiques : authentification et autorisation."""
from __future__ import annotations

import asyncio
import smtplib

import pytest
from fastapi import BackgroundTasks, HTTPException, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from manamind.routers._shared import limiter


@pytest.fixture
def sans_plafond(monkeypatch):
    """Les plafonds par minute compteraient aussi les essais des autres tests."""
    monkeypatch.setattr(limiter, "enabled", False)


def test_login_requires_credentials(client: TestClient):
    """Le login sans body (champs vides) retourne 400."""
    r = client.post("/auth/login", json={})
    assert r.status_code in (400, 422), (
        f"Attendu 400 ou 422, obtenu {r.status_code}: {r.text}"
    )


def test_login_wrong_password(client: TestClient):
    """Mauvais mot de passe → 401 (ou 5xx si DB indisponible en test)."""
    r = client.post("/auth/login", json={"email": "nobody@test.com", "password": "wrong"})
    # 5xx acceptable si la DB n'est pas initialisée (SQLite sans schema en CI)
    assert r.status_code in (401, 500, 503), (
        f"Attendu 401, obtenu {r.status_code}: {r.text}"
    )


def test_auth_me_unauthenticated(client: TestClient):
    """Sans cookie → authenticated: False (jamais 500)."""
    r = client.get("/auth/me")
    assert r.status_code == 200, f"Attendu 200, obtenu {r.status_code}: {r.text}"
    data = r.json()
    assert data.get("authenticated") is False, f"Attendu authenticated=False, obtenu {data}"


def test_logout_clears_cookie(client: TestClient):
    """Le logout retourne un Set-Cookie qui efface le token mm_token."""
    r = client.post("/auth/logout")
    assert r.status_code == 200, f"Attendu 200, obtenu {r.status_code}: {r.text}"
    # Starlette delete_cookie() pose max-age=0
    cookie_header = r.headers.get("set-cookie", "")
    assert "mm_token" in cookie_header, (
        f"mm_token absent du header Set-Cookie: {cookie_header!r}"
    )
    assert "max-age=0" in cookie_header.lower() or "expires" in cookie_header.lower(), (
        f"Cookie non effacé (max-age=0 ou expires attendu): {cookie_header!r}"
    )


def test_protected_route_without_auth(client: TestClient):
    """GET /api/collection sans cookie → 401 ou 403."""
    r = client.get("/api/collection")
    assert r.status_code in (401, 403), (
        f"Attendu 401/403, obtenu {r.status_code}: {r.text}"
    )


def test_deck_analyze_requires_auth(client: TestClient):
    """POST /api/deck/analyze sans auth → 401."""
    r = client.post("/api/deck/analyze", json={
        "commander": "Teysa Karlov",
        "decklist": ["Sol Ring", "Command Tower"],
    })
    assert r.status_code == 401, (
        f"Attendu 401, obtenu {r.status_code}: {r.text}"
    )


def test_deck_explanation_requires_auth(client: TestClient):
    """GET /api/deck/explanation sans auth → 401."""
    r = client.get("/api/deck/explanation?commander=Teysa+Karlov&card=Sol+Ring")
    assert r.status_code == 401, (
        f"Attendu 401, obtenu {r.status_code}: {r.text}"
    )


def test_register_without_invitation(client: TestClient):
    """Inscription sans token d'invitation → 400."""
    r = client.post("/auth/register", json={
        "email": "test@test.com",
        "password": "password123",
        "token": "",
    })
    assert r.status_code == 400, (
        f"Attendu 400, obtenu {r.status_code}: {r.text}"
    )


def test_register_invalid_invitation(client: TestClient):
    """Inscription avec token invalide → 400 (ou 5xx si DB indisponible)."""
    r = client.post("/auth/register", json={
        "email": "test@test.com",
        "password": "password123",
        "token": "invalid-token-xyz-000",
    })
    # 5xx acceptable si la DB n'est pas initialisée (SQLite sans schema en CI)
    assert r.status_code in (400, 500, 503), (
        f"Attendu 400, obtenu {r.status_code}: {r.text}"
    )


def test_auth_options_closed_by_default(client: TestClient, monkeypatch):
    """Sans réglage, l'inscription reste sur invitation et l'e-mail inactif."""
    monkeypatch.delenv("INSCRIPTIONS_OUVERTES", raising=False)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    r = client.get("/auth/options")
    assert r.status_code == 200
    data = r.json()
    assert data["registrations_open"] is False
    assert data["mail_enabled"] is False


def test_register_honeypot_creates_nothing(client: TestClient, monkeypatch):
    """Le champ piège rempli : réponse polie, aucun compte, aucun cookie."""
    import manamind.auth as auth

    def _boom(*_args, **_kwargs):
        raise AssertionError("aucun compte ne doit être créé")

    monkeypatch.setattr(auth, "register_open", _boom)
    monkeypatch.setattr(auth, "register_with_invitation", _boom)
    r = client.post("/auth/register", json={
        "email": "robot@test.com", "password": "password123", "website": "http://spam",
    })
    assert r.status_code == 200
    assert "mm_token" not in r.headers.get("set-cookie", "")


def test_register_open_without_invitation(client: TestClient, monkeypatch):
    """Inscriptions ouvertes : un compte se crée sans jeton et la session s'ouvre."""
    import manamind.auth as auth

    monkeypatch.setenv("INSCRIPTIONS_OUVERTES", "true")
    monkeypatch.setattr(auth, "register_open", lambda email, pw, dn: (4242, dn or "nouveau"))
    try:
        r = client.post("/auth/register", json={
            "email": "nouveau@test.com", "password": "password123",
        })
        assert r.status_code == 200, r.text
        assert "mm_token" in r.headers.get("set-cookie", "")
    finally:
        # Le client est partagé par toute la session de tests : le cookie d'un
        # compte fictif ferait échouer les tests « sans session » qui suivent.
        client.cookies.clear()


def test_forgot_password_without_mail(client: TestClient, monkeypatch):
    """Sans SMTP, la demande est refusée clairement plutôt que promise."""
    monkeypatch.delenv("SMTP_HOST", raising=False)
    r = client.post("/auth/password/forgot", json={"email": "someone@test.com"})
    assert r.status_code == 503


def test_forgot_password_does_not_reveal_accounts(client: TestClient, monkeypatch):
    """Adresse inconnue : même réponse qu'une adresse inscrite, aucun envoi."""
    import manamind.auth as auth
    import manamind.mail as mail

    monkeypatch.setenv("SMTP_HOST", "smtp.test")
    monkeypatch.setenv("MAIL_FROM", "test@test.com")
    monkeypatch.setattr(auth, "create_password_reset", lambda email: None)
    sent = []
    monkeypatch.setattr(mail, "send_mail", lambda *a: sent.append(a) or True)
    r = client.post("/auth/password/forgot", json={"email": "inconnu@test.com"})
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert sent == []


def test_reset_password_requires_token_and_length(client: TestClient):
    r = client.post("/auth/password/reset", json={"password": "password123"})
    assert r.status_code == 400
    r = client.post("/auth/password/reset", json={"token": "abc", "password": "court"})
    assert r.status_code == 400


def test_delete_account_requires_auth(client: TestClient):
    r = client.request("DELETE", "/api/profile", json={"confirm_email": "a@b.c"})
    assert r.status_code == 401


def test_public_pages_are_served(client: TestClient):
    for path in ("/mentions-legales", "/mot-de-passe", "/register", "/login"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert "EDHREC" not in r.text


def test_admin_endpoint_requires_auth(client: TestClient):
    """POST /api/engine/start sans auth → 401."""
    r = client.post("/api/engine/start")
    assert r.status_code in (401, 403), (
        f"Attendu 401 ou 403, obtenu {r.status_code}: {r.text}"
    )


def test_admin_users_requires_admin(client: TestClient):
    """GET /api/admin/users sans auth → 401 ou 403."""
    r = client.get("/api/admin/users")
    assert r.status_code in (401, 403), (
        f"Attendu 401 ou 403, obtenu {r.status_code}: {r.text}"
    )


# ── Refus ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("compte", [None, {"id": 1, "password_hash": "x", "is_active": True}])
def test_connexion_refusee_sans_dire_pourquoi(client, monkeypatch, sans_plafond, compte):
    """Adresse inconnue ou mot de passe faux : rien ne doit les distinguer."""
    import manamind.auth as auth

    monkeypatch.setattr(auth, "get_user_by_email", lambda email: compte)
    r = client.post("/auth/login", json={"email": "a@example.org", "password": "faux"})
    assert r.status_code == 401
    assert r.json()["error"] == "Adresse e-mail ou mot de passe incorrect."


@pytest.mark.parametrize("route, corps", [
    ("/auth/register", {"email": "a@example.org"}),
    ("/auth/password/reset", {"token": "jeton"}),
])
@pytest.mark.parametrize("mot_de_passe, attendu", [("é" * 7, "trop court"), ("é" * 37, "trop long")])
def test_longueur_du_mot_de_passe(client, monkeypatch, sans_plafond, route, corps,
                                  mot_de_passe, attendu):
    """Au-delà de 72 octets, bcrypt lève une erreur : l'écran annonçait une panne."""
    monkeypatch.setenv("INSCRIPTIONS_OUVERTES", "true")
    r = client.post(route, json={**corps, "password": mot_de_passe})
    assert r.status_code == 400
    assert attendu in r.json()["error"]


def test_adresse_deja_prise(client, monkeypatch, sans_plafond):
    """La page relie ce refus au champ de l'adresse : elle le reconnaît à son code."""
    import manamind.auth as auth

    def prise(*_args):
        raise HTTPException(status_code=409, detail=auth._ADRESSE_PRISE)

    monkeypatch.setenv("INSCRIPTIONS_OUVERTES", "true")
    monkeypatch.setattr(auth, "register_open", prise)
    r = client.post("/auth/register", json={"email": "a@example.org", "password": "motdepasse"})
    assert r.status_code == 409
    assert "existe déjà" in r.json()["error"]
    assert "mm_token" not in r.headers.get("set-cookie", "")


# ── E-mail de réinitialisation ────────────────────────────────────────────────

@pytest.mark.parametrize("en_ligne, site", [(True, "https://example.org"), (False, "http://example.org")])
def test_l_e_mail_part_apres_la_reponse(monkeypatch, sans_plafond, en_ligne, site):
    """Un serveur d'envoi lent retenait la réponse, et trahissait ainsi l'adresse.

    En ligne, l'application est appelée en http par le serveur frontal ; le lien,
    lui, porte un jeton et reste en https.
    """
    import manamind.auth as auth
    import manamind.mail as mail
    from manamind.routers import auth as routes

    envois = []
    monkeypatch.setattr(routes, "_SECURE_COOKIE", en_ligne)
    monkeypatch.setenv("SMTP_HOST", "smtp.example.org")
    monkeypatch.setenv("MAIL_FROM", "site@example.org")
    monkeypatch.setattr(auth, "create_password_reset", lambda email: ("jeton", email))
    monkeypatch.setattr(mail, "send_mail", lambda *a: envois.append(a) or True)

    suite = BackgroundTasks()
    requete = Request({"type": "http", "method": "POST", "path": "/", "headers": [],
                       "scheme": "http", "server": ("example.org", 80), "query_string": b""})
    reponse = routes.auth_password_forgot(requete, suite, email=" A@Example.org ")
    assert reponse.status_code == 200
    assert envois == []

    asyncio.run(suite())
    [(adresse, _sujet, texte)] = envois
    assert adresse == "a@example.org"
    assert f"{site}/mot-de-passe?token=jeton\n" in texte


class _ServeurSmtp:
    """Double de smtplib : retient ce qu'on lui demande, n'ouvre aucune connexion."""

    def __init__(self, hote, port, **_options):
        self.appels = [(type(self).__name__, hote, port)]
        _ServeurSmtp.dernier = self

    def __enter__(self):
        return self

    def __exit__(self, *_erreur):
        return False

    def starttls(self, **_options):
        self.appels.append("starttls")

    def login(self, utilisateur, _mot_de_passe):
        self.appels.append(("login", utilisateur))

    def send_message(self, message):
        self.appels.append(("envoi", message["To"], message.get_content().strip()))


class _ServeurSmtpChiffre(_ServeurSmtp):
    pass


@pytest.fixture
def smtp(monkeypatch):
    monkeypatch.setattr(smtplib, "SMTP", _ServeurSmtp)
    monkeypatch.setattr(smtplib, "SMTP_SSL", _ServeurSmtpChiffre)
    monkeypatch.setenv("SMTP_HOST", "smtp.example.org")
    monkeypatch.setenv("MAIL_FROM", "site@example.org")
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    for nom in ("SMTP_PORT", "SMTP_USER"):
        monkeypatch.delenv(nom, raising=False)
    _ServeurSmtp.dernier = None
    return monkeypatch


@pytest.mark.parametrize("port, utilisateur, attendu", [
    ("", "", [("_ServeurSmtp", "smtp.example.org", 587), "starttls"]),
    ("587", "ici", [("_ServeurSmtp", "smtp.example.org", 587), "starttls", ("login", "ici")]),
    ("465", "ici", [("_ServeurSmtpChiffre", "smtp.example.org", 465), ("login", "ici")]),
])
def test_envoi_selon_le_port(smtp, port, utilisateur, attendu):
    from manamind.mail import send_mail

    smtp.setenv("SMTP_PORT", port)
    smtp.setenv("SMTP_USER", utilisateur)
    assert send_mail("a@example.org", "Objet", "Déjà là") is True
    assert _ServeurSmtp.dernier.appels == [*attendu, ("envoi", "a@example.org", "Déjà là")]


def test_un_envoi_en_echec_se_dit_sans_lever(smtp):
    from manamind.mail import send_mail

    def refus(*_args):
        raise smtplib.SMTPRecipientsRefused({})

    smtp.setattr(_ServeurSmtp, "send_message", refus)
    assert send_mail("a@example.org", "Objet", "Texte") is False


def test_sans_serveur_d_envoi_rien_ne_s_ouvre(smtp):
    from manamind.mail import send_mail

    smtp.delenv("SMTP_HOST")
    assert send_mail("a@example.org", "Objet", "Texte") is False
    assert _ServeurSmtp.dernier is None


# ── Garde-fous de l'administration ────────────────────────────────────────────

@pytest.fixture
def comptes(monkeypatch):
    """Une administratrice (1), celle qui agit, et un membre (2)."""
    import manamind.auth as auth
    from manamind.routers import admin_users

    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT, role TEXT,"
                          " is_active BOOLEAN)"))
        conn.execute(text("INSERT INTO users VALUES (1, 'une@example.org', 'admin', 1),"
                          " (2, 'Deux@example.org', 'user', 1)"))
    monkeypatch.setattr(admin_users, "SessionLocal", sessionmaker(bind=engine))
    monkeypatch.setattr(auth, "get_current_user", lambda mm_token=None: {
        "id": 1, "email": "une@example.org", "display_name": "Une", "role": "admin"})

    def etat():
        with engine.connect() as conn:
            return {r.id: (r.role, bool(r.is_active))
                    for r in conn.execute(text("SELECT id, role, is_active FROM users"))}
    etat.engine = engine
    return etat


@pytest.mark.parametrize("methode, corps, motif", [
    ("PATCH", {"role": "user"}, "votre propre rôle"),
    ("PATCH", {"is_active": False}, "votre propre compte"),
    ("DELETE", {"confirm_email": "une@example.org"}, "votre propre compte"),
])
def test_nul_ne_se_retire_ses_droits(client, comptes, methode, corps, motif):
    r = client.request(methode, "/api/admin/users/1", json=corps)
    assert r.status_code == 400
    assert motif in r.json()["error"]
    assert comptes()[1] == ("admin", True)


@pytest.mark.parametrize("methode, corps", [
    ("PATCH", {"role": "user"}),
    ("PATCH", {"is_active": False}),
    ("DELETE", {"confirm_email": "deux@example.org"}),
])
def test_le_dernier_administrateur_actif_reste(client, comptes, methode, corps):
    """Le compte qui agit a pu être désactivé entre-temps, depuis un autre poste."""
    with comptes.engine.begin() as conn:
        conn.execute(text("UPDATE users SET role = 'admin', is_active = (id = 2)"))
    r = client.request(methode, "/api/admin/users/2", json=corps)
    assert r.status_code == 400
    assert "dernier administrateur actif" in r.json()["error"]
    assert comptes()[2] == ("admin", True)


def test_role_et_activation(client, comptes):
    r = client.patch("/api/admin/users/2", json={"role": "admin"})
    assert r.json()["user"] == {"id": 2, "email": "Deux@example.org",
                                "role": "admin", "is_active": True}
    # L'un sans l'autre : ce qui n'est pas envoyé ne change pas.
    client.patch("/api/admin/users/2", json={"is_active": False})
    assert comptes()[2] == ("admin", False)


@pytest.mark.parametrize("corps, statut", [({}, 400), ({"role": "chef"}, 400), ({"is_active": "?"}, 422)])
def test_demande_illisible(client, comptes, corps, statut):
    assert client.patch("/api/admin/users/2", json=corps).status_code == statut
    assert comptes()[2] == ("user", True)


def test_supprimer_demande_l_adresse_du_compte(client, comptes):
    def supprimer(**corps):
        return client.request("DELETE", "/api/admin/users/2", json=corps)

    for refus in (supprimer(), supprimer(confirm_email="autre@example.org")):
        assert refus.status_code == 400
        assert "ne correspond pas" in refus.json()["error"]
    assert 2 in comptes()

    assert supprimer(confirm_email=" deux@EXAMPLE.org ").json() == {
        "ok": True, "email": "Deux@example.org"}
    assert 2 not in comptes()
    assert supprimer(confirm_email="deux@example.org").status_code == 404


@pytest.mark.parametrize("message, statut", [
    ("  \n ", 400), (None, 400), ("a" * 4001, 400), (["a"], 422)])
def test_un_avis_vide_ou_demesure_est_refuse(client, monkeypatch, message, statut):
    from manamind.routers import feedback

    monkeypatch.setattr(feedback, "get_current_user", lambda mm_token=None: {"id": 2})
    r = client.post("/api/feedback", json={"message": message})
    assert r.status_code == statut
    assert r.json()["error"]


def test_login_empty_email(client: TestClient):
    """Email vide → 400."""
    r = client.post("/auth/login", json={"email": "", "password": "somepassword"})
    assert r.status_code == 400, (
        f"Attendu 400, obtenu {r.status_code}: {r.text}"
    )


def test_login_empty_password(client: TestClient):
    """Mot de passe vide → 400."""
    r = client.post("/auth/login", json={"email": "someone@test.com", "password": ""})
    assert r.status_code == 400, (
        f"Attendu 400, obtenu {r.status_code}: {r.text}"
    )
