"""Contraste des jetons, structure des pages et textes à ne plus voir.

Une couleur éclaircie ou un mot anglais se glissent sans bruit : ces contrôles
relisent les fichiers, sans navigateur.
"""
from __future__ import annotations

import os
import re
from itertools import product
from pathlib import Path

import pytest

ROOT = Path(os.environ.get("RACINE_FRONT") or Path(__file__).resolve().parents[1])
JETONS = dict(re.findall(r"--([\w-]+):\s*([^;]+);",
                         (ROOT / "static" / "css" / "tokens.css").read_text(encoding="utf-8")))
PAGES = sorted(ROOT.glob("*.html"))
SCRIPTS = sorted((ROOT / "static" / "js").glob("*.js"))


def _couleur(nom: str) -> tuple[float, ...]:
    valeur = JETONS[nom].strip()
    if valeur.startswith("#"):
        return (*(int(valeur[i:i + 2], 16) for i in (1, 3, 5)), 1.0)
    nombres = [float(n) for n in re.findall(r"[\d.]+", valeur)]
    return (*nombres[:3], nombres[3] if len(nombres) > 3 else 1.0)


def _poser(fond: tuple[float, ...], dessus: tuple[float, ...]) -> tuple[float, ...]:
    alpha = dessus[3]
    return (*(d * alpha + f * (1 - alpha) for d, f in zip(dessus[:3], fond[:3])), 1.0)


def _ratio(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    def luminance(couleur: tuple[float, ...]) -> float:
        rouge, vert, bleu = (
            c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
            for c in (canal / 255 for canal in couleur[:3]))
        return 0.2126 * rouge + 0.7152 * vert + 0.0722 * bleu
    clair, sombre = sorted((luminance(a), luminance(b)), reverse=True)
    return (clair + 0.05) / (sombre + 0.05)


FONDS = {
    "bg": _couleur("bg"), "bg-raised": _couleur("bg-raised"), "bg-sunken": _couleur("bg-sunken"),
    **{f"{nom} sur bg-raised": _poser(_couleur("bg-raised"), _couleur(nom))
       for nom in ("surface", "surface-2", "surface-3", "accent-wash")},
}
TEXTES = ("text", "text-2", "text-3", "accent", "accent-bright", "ok", "danger", "info")


@pytest.mark.parametrize("texte, fond", product(TEXTES, FONDS))
def test_texte_lisible(texte: str, fond: str):
    assert _ratio(_couleur(texte), FONDS[fond]) >= 4.5, f"--{texte} sur {fond}"


@pytest.mark.parametrize("fond", ["bg", "bg-raised", "surface sur bg-raised"])
def test_contour_des_champs(fond: str):
    """Le fond d'un champ se confond avec la page : seul son contour le montre."""
    assert "line-control" in JETONS, "jeton --line-control absent"
    contour = _poser(_couleur("bg-sunken"), _couleur("line-control"))
    assert _ratio(contour, FONDS[fond]) >= 3


@pytest.mark.parametrize("page", PAGES, ids=lambda page: page.name)
def test_page_publique_structuree(page: Path):
    """MM.boot pose le contenu principal et le titre ; les autres pages le font."""
    texte = page.read_text(encoding="utf-8")
    if "MM.boot(" in texte or page.name == "admin.html":
        return
    assert "<main" in texte, "pas de <main>"
    assert "<h1" in texte, "pas de <h1>"


# Motif → texte à employer.
INTERDITS = {
    r"Help me improve|Support the project|buy me a coffee": "Donner mon avis / Soutenir ManaMind",
    r"\b[Dd]écks\b": "decks, sans accent",
    r"\b(?:[Mm]a|[Vv]otre|[Ll]a|[Ee]n) buylist\b|> *Buylist|^\s*Buylist|'Buylist'|onglet Buylist": "Mes achats / liste d’achats",
    r"vos decklists|\"decklist, ": "liste de deck",
    r"trend Cardmarket": "prix de tendance Cardmarket",
    r"Couleurs max<": "Nombre maximal de couleurs",
    r"à la méta|: la méta": "aux decks habituellement joués",
}


@pytest.mark.parametrize("motif", INTERDITS)
def test_textes_francais(motif: str):
    trouves = [f"{f.name}:{n}" for f in (*PAGES, *SCRIPTS)
               for n, ligne in enumerate(f.read_text(encoding="utf-8").splitlines(), 1)
               if re.search(motif, ligne) and not ligne.lstrip().startswith(("//", "*", "/*", "<!--"))]
    assert not trouves, f"écrire « {INTERDITS[motif]} » : {', '.join(trouves)}"


def test_pas_de_double_echappement():
    """MM.empty et les libellés de vignette échappent eux-mêmes : « &#39; » s'affichait."""
    motif = re.compile(r"\b(?:title|text|label|hint):\s*`[^`]*\$\{(?:MM\.)?esc\(")
    trouves = [f"{f.name}:{f.read_text(encoding='utf-8')[:m.start()].count(chr(10)) + 1}"
               for f in (*PAGES, *SCRIPTS) for m in motif.finditer(f.read_text(encoding="utf-8"))]
    assert not trouves, ", ".join(trouves)


def test_participer_dans_le_profil():
    """Les deux actions vivent dans le profil, et nulle part ailleurs."""
    profil = (ROOT / "profile.html").read_text(encoding="utf-8")
    assert "MM.feedbackForm()" in profil and "ko-fi.com" in profil
    ailleurs = [f.name for f in (*PAGES, *SCRIPTS) if f.name != "profile.html"
                and re.search(r"MM\.feedbackForm\(\)|ko-fi\.com", f.read_text(encoding="utf-8"))]
    assert not ailleurs, ailleurs
