"""L'arborescence tient debout : aucun lien mort, aucune ancienne adresse perdue.

Les pages sont des fichiers statiques : rien ne signale un lien vers une adresse
renommée, ni un appel vers une route qui n'existe plus, avant que quelqu'un ne
clique. Ces contrôles relisent les fichiers et interrogent l'application.
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[1]
PAGES = sorted(ROOT.glob("*.html"))
SCRIPTS = sorted((ROOT / "static" / "js").glob("*.js"))
MACHINE = ("/api/", "/auth/", "/admin/")

# Ce qu'un `${…}` devient dans une adresse relevée.
VARIABLE = "\x00"


# ── Relevé des adresses écrites dans le front ─────────────────────────────────

def _litteral(texte: str, debut: int) -> str:
    """Chaîne ouverte à `debut`, chaque `${…}` remplacé par VARIABLE.

    Une expression peut contenir des guillemets et des accolades : elle se saute
    en les comptant, sinon « href="/decks/${esc(a["id"])}" » s'arrêterait trop tôt.
    """
    fin, i, morceaux = texte[debut], debut + 1, []
    while i < len(texte) and texte[i] not in (fin, "\n"):
        if texte.startswith("${", i):
            profondeur, i = 1, i + 2
            while profondeur and i < len(texte):
                profondeur += {"{": 1, "}": -1}.get(texte[i], 0)
                i += 1
            morceaux.append(VARIABLE)
        else:
            morceaux.append(texte[i])
            i += 1
    return "".join(morceaux)


def _adresses():
    """(fichier, ligne, verbe ou None, adresse) pour chaque adresse interne écrite."""
    for fichier in (*PAGES, *SCRIPTS):
        texte = fichier.read_text(encoding="utf-8")
        for trouve in re.finditer(r"[\"'`](?=/[a-z])", texte):
            avant = texte[max(0, trouve.start() - 40):trouve.start()]
            adresse = _litteral(texte, trouve.start())
            # Un morceau d'adresse comparé ou remplacé n'est pas un lien.
            if re.search(r"(?:startsWith|endsWith|includes|test|replace)\([^)]*$", avant) \
                    or not re.fullmatch(rf"[\w/.?&=#%:+,{VARIABLE}-]+", adresse):
                continue
            verbe = re.search(r"api\.(get|post|patch|put|del)\(\s*$", avant)
            yield (fichier.name, texte[:trouve.start()].count("\n") + 1,
                   verbe.group(1) if verbe else None, adresse)


def _chemin(adresse: str) -> str:
    """Le chemin seul. Une variable collée à la fin d'un mot est une requête ajoutée."""
    chemin = re.split(r"[?#]", adresse)[0]
    return re.sub(rf"(?<=[\w-]){VARIABLE}$", "", chemin).replace(VARIABLE, "1").rstrip("/") or "/"


# ── Liens ─────────────────────────────────────────────────────────────────────

def test_aucun_lien_interne_mort(client):
    morts = {}
    for fichier, ligne, _, adresse in _adresses():
        chemin = _chemin(adresse)
        if adresse.startswith((*MACHINE, "/static/")):
            continue
        if client.get(chemin, headers={"accept": "text/html"}).status_code != 200:
            morts.setdefault(chemin, f"{fichier}:{ligne}")
    assert morts == {}


def test_aucun_lien_n_ouvre_une_reponse_de_l_api():
    """Le numéro de version menait à une page de données brutes, hors du site."""
    bruts = [f"{fichier.name} {adresse}" for fichier in (*PAGES, *SCRIPTS)
             for adresse in re.findall(r"href\s*=\s*[\"'`](/api/[^\"'`]*)",
                                       fichier.read_text(encoding="utf-8"))]
    assert bruts == []


def test_aucun_fichier_statique_manquant():
    absents = {adresse: f"{fichier}:{ligne}" for fichier, ligne, _, adresse in _adresses()
               if adresse.startswith("/static/") and VARIABLE not in adresse
               and not (ROOT / urlsplit(adresse).path.lstrip("/")).is_file()}
    assert absents == {}


def test_les_editions_a_preciser_se_signalent_dans_la_collection():
    """L'accueil ne les compte plus : sans ce lien, seul un filtre replié y menait."""
    lien = "/collection?edition=unknown"
    assert lien in (ROOT / "collection.html").read_text(encoding="utf-8")
    assert lien not in (ROOT / "dashboard.html").read_text(encoding="utf-8")


def test_cartes_a_ajouter_s_ouvre_sur_toutes_les_cartes():
    """Un lien y posait « Disponibles » sans qu'on l'ait demandé. Seul celui qui
    l'annonce, « Améliorer avec ma collection », limite encore la liste."""
    sources = [*PAGES, *SCRIPTS, *(ROOT / "src" / "manamind").glob("*.py")]
    filtres = {(fichier.name, filtre) for fichier in sources
               for filtre in re.findall(r"[?&]own=(\w+)", fichier.read_text(encoding="utf-8"))}
    assert filtres == {("decks.html", "mine"), ("deck_detail.html", "mine")}


def test_chaque_zone_de_la_vignette_a_son_style():
    """Leur classe est composée (`mtg-card__${zone}`) : une recherche du nom ne la
    trouve pas, et leur style, pris pour un reste, a déjà été retiré une fois."""
    socle = (ROOT / "static/js/mm.js").read_text(encoding="utf-8")
    styles = (ROOT / "static/css/app.css").read_text(encoding="utf-8")
    zones = set(re.findall(r"\$\{part\('(\w+)'", socle))
    assert "badges" in zones
    assert [zone for zone in sorted(zones) if f".mtg-card__{zone} " not in styles] == []


def test_un_ecran_qui_dessine_une_carte_dit_si_c_est_un_game_changer():
    """`MM.img.frame` pose la pastille d'après ce champ : un écran qui énumère les
    autres sans lui la perdrait. Seules les éditions d'une même carte, dans sa
    fiche, s'en passent : la pastille est déjà au-dessus."""
    appels = [(fichier.name, champs) for fichier in (*PAGES, *SCRIPTS) for champs in re.findall(
        r"MM\.img\.frame\(\{(.*?)\}", fichier.read_text(encoding="utf-8"), re.DOTALL)]
    assert {"commandants.js", "themes.js", "collection_theme.html"} <= {nom for nom, _ in appels}
    assert [nom for nom, champs in appels
            if "..." not in champs and "game_changer" not in champs] == ["mm.js"]


def test_une_miniature_de_carte_a_sa_pastille_a_cote_du_nom():
    """Écrite à la main, elle ne passe pas par `MM.img.frame` : l'import et les
    remplacements du moteur avaient été oubliés."""
    miniatures = {fichier.name: source for fichier in (*PAGES, *SCRIPTS)
                  for source in [fichier.read_text(encoding="utf-8")]
                  if re.search(r'<img class="[\w-]+__thumb"', source)}
    assert {"collection_import.html", "moteur-ia.js"} <= set(miniatures)
    assert [nom for nom, source in miniatures.items() if "MM.gameChanger(" not in source] == []


def test_un_ecran_qui_montre_la_buylist_suit_la_fiche_d_une_carte():
    """La fiche s'ouvre par-dessus lui et y ajoute la carte : sans l'écouter, il proposait
    encore d'ajouter celle qui venait de l'être."""
    socle = (ROOT / "static/js/mm.js").read_text(encoding="utf-8")
    assert re.search(r"<button[^>]* data-buylist", socle)
    assert "new CustomEvent('mm:buylist-change'" in socle
    lecture = re.compile(r"/api/v2/buylist(?:/pinned)?'|/api/dashboard/shopping'")
    ecrans = {page.name: source for page in PAGES
              for source in [page.read_text(encoding="utf-8")] if lecture.search(source)}
    assert {"improve.html", "deck_detail.html", "collection_theme.html",
            "collection_buylist.html", "dashboard.html"} <= set(ecrans)
    assert [nom for nom, source in ecrans.items() if "'mm:buylist-change'" not in source] == []


def test_une_carte_montree_pour_un_deck_ouvre_sa_fiche_pour_lui():
    """Sans lui, la carte s'ajoutait à la Buylist pour tous les decks. Une page qui n'en
    regarde qu'un le dit au socle ; les autres, à chaque vignette."""
    socle = (ROOT / "static/js/mm.js").read_text(encoding="utf-8")
    assert "MM.cardDetail(name, { itemId, deck })" in socle
    assert "options.deck || MM.deckContext" in socle
    assert [page for page in ("dashboard.html", "collection_buylist.html", "collection_unused.html")
            if not re.search(r"deck: \{ deck_id: card\.(best\.)?deck_id, name: card",
                             (ROOT / page).read_text(encoding="utf-8"))] == []
    assert [page for page in ("deck_detail.html", "improve.html", "deck_swap.html",
                              "deck_swap_detail.html", "deck_new.html")
            if "MM.deckContext = " not in (ROOT / page).read_text(encoding="utf-8")] == []


def test_chaque_appel_a_une_route(client):
    """Verbe compris : une route qui change de méthode casse la page sans bruit."""
    import server

    routes = [(re.compile("^" + re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(chemin)) + "$"),
               {verbe.replace("delete", "del") for verbe in operations})
              for chemin, operations in server.app.openapi()["paths"].items()]
    inconnus = []
    for fichier, ligne, verbe, adresse in _adresses():
        if not adresse.startswith(MACHINE):
            continue
        chemin = _chemin(adresse)
        verbes = set().union(*(v for motif, v in routes if motif.match(chemin)), set())
        if not verbes or (verbe and verbe not in verbes):
            inconnus.append(f"{fichier}:{ligne} {verbe or '?'} {chemin}")
    assert inconnus == []


def test_chaque_page_designe_une_entree_du_menu():
    """Une clé inconnue de MM.boot, ou absente, laisserait le menu sans rubrique active."""
    socle = (ROOT / "static" / "js" / "mm.js").read_text(encoding="utf-8")
    menu = socle[socle.index("const NAV_GROUPS"):socle.index("const groups = NAV_GROUPS")]
    cles = set(re.findall(r"key: '([\w-]+)'", menu)) | {"profile", "admin"}
    perdues = []
    for page in PAGES:
        texte = page.read_text(encoding="utf-8")
        if "MM.boot(" in texte:
            nommees = re.findall(r"\bnav: '([\w-]+)'", texte)
            perdues += [f"{page.name} : {cle}" for cle in nommees or ["aucune"] if cle not in cles]
    assert perdues == []


def test_chaque_page_est_servie():
    """Une page que plus aucune route ne sert reste accessible par son nom de
    fichier, et vieillit sans que personne la relise."""
    servies = set(re.findall(r'"(\w+\.html)"', "".join(
        f.read_text(encoding="utf-8")
        for f in (ROOT / "server.py", *(ROOT / "src" / "manamind" / "routers").glob("*.py")))))
    assert {page.name for page in PAGES} - servies == set()


# ── Anciennes adresses ────────────────────────────────────────────────────────

ANCIENNES = {
    "/results": "/analyse",
    "/collection-manage": "/collection",
    "/collection-commanders": "/collection/commandants",
    "/deck-config": "/collection/import",
    "/deck-edit": "/decks",
    "/deck-edit/abc": "/decks/abc",
    "/deck-build": "/analyse#ajouter",
    "/deck-trim": "/analyse#retirer",
    "/deck-moves": "/decks/deplacements",
    "/deck-select": "/analyse#analyse",
    "/commander-suggest": "/cartes/commandant",
    "/commander-swap": "/decks/commandant",
    # Écrans réunis dans « Améliorer un deck ».
    "/decks/ameliorer": "/analyse#ajouter",
    "/decks/alleger": "/analyse#retirer",
    "/decks/analyse": "/analyse#analyse",
    "/analyse/poussee": "/analyse#analyse",
}


@pytest.mark.parametrize("ancienne, attendue", ANCIENNES.items())
def test_une_ancienne_adresse_mene_a_la_bonne_page(client, ancienne, attendue):
    reponse = client.get(ancienne)
    assert reponse.status_code == 200
    # L'ancre n'est jamais envoyée au serveur : elle se lit sur la redirection.
    arrivee = urlsplit(reponse.history[-1].headers["location"])
    cible = urlsplit(attendue)
    assert (arrivee.path, arrivee.fragment) == (cible.path, cible.fragment)


@pytest.mark.parametrize("ancienne", [
    "/decks/ameliorer", "/decks/alleger", "/decks/analyse", "/analyse/poussee",
    "/deck-build", "/deck-trim", "/deck-select", "/results",
])
def test_le_deck_designe_survit_a_la_redirection(client, ancienne):
    reponse = client.get(ancienne, params={"deck": "a b/é"})
    arrivee = urlsplit(reponse.history[-1].headers["location"])
    assert parse_qs(arrivee.query)["deck"] == ["a b/é"]


def test_ameliorer_avec_ma_collection_garde_son_filtre(client):
    reponse = client.get("/decks/ameliorer", params={"deck": "7"})
    arrivee = urlsplit(reponse.history[-1].headers["location"])
    assert parse_qs(arrivee.query) == {"deck": ["7"], "own": ["mine"]}


def test_une_redirection_recente_ne_se_garde_pas_en_memoire(client):
    """Un 301 sans en-tête se conserve indéfiniment dans le navigateur."""
    reponse = client.get("/decks/alleger", follow_redirects=False)
    assert "no-store" in reponse.headers["cache-control"]
