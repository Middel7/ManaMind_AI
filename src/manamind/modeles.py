"""Calculs du réentraînement des modèles, sans base ni fichier.

Le script scripts/retrain_models.py lit les decks, entraîne et écrit ; les
opérations qu'il enchaîne vivent ici, pour être vérifiées par les tests.
"""
from __future__ import annotations

import numpy as np

# Garde-fous de publication. Le moteur en ligne tient ces fichiers en mémoire,
# sur une machine de 3,8 Go : au-delà, on garde le modèle précédent. Les
# valeurs laissent une large marge au modèle actuel (31 730 cartes, 1 727
# commandants, une vingtaine de Mo).
MAX_CARTES = 80_000
MAX_COMMANDANTS = 10_000
MAX_OCTETS = 150 * 1024 * 1024

_BITS = {"W": 1, "U": 2, "B": 4, "R": 8, "G": 16}


def normaliser(matrice: np.ndarray) -> np.ndarray:
    """Lignes ramenées à une norme de 1 : le produit scalaire devient le cosinus."""
    normes = np.linalg.norm(matrice, axis=1, keepdims=True)
    normes[normes == 0] = 1.0
    return (matrice / normes).astype(np.float32)


def voisins(matrice_norm: np.ndarray, top: int = 20, lot: int = 2048):
    """Pour chaque ligne, les `top` lignes les plus proches (hors elle-même).

    Rend (indices, similarites), deux tableaux (n × top), du plus proche au
    moins proche.
    """
    n = matrice_norm.shape[0]
    top = min(top, n - 1)
    idx = np.empty((n, top), dtype=np.int32)
    sim = np.empty((n, top), dtype=np.float32)
    for debut in range(0, n, lot):
        fin = min(debut + lot, n)
        s = matrice_norm[debut:fin] @ matrice_norm.T
        s[np.arange(fin - debut), np.arange(debut, fin)] = -np.inf
        part = np.argpartition(-s, top, axis=1)[:, :top]
        vals = np.take_along_axis(s, part, axis=1)
        ordre = np.argsort(-vals, axis=1)
        idx[debut:fin] = np.take_along_axis(part, ordre, axis=1)
        sim[debut:fin] = np.take_along_axis(vals, ordre, axis=1)
    return idx, sim


def moyennes_ponderees(groupes: np.ndarray, vecteurs: np.ndarray, poids: np.ndarray,
                       n_groupes: int) -> np.ndarray:
    """Moyenne des vecteurs de chaque groupe, pondérée ; zéro pour un groupe vide."""
    somme = np.zeros((n_groupes, vecteurs.shape[1]), dtype=np.float64)
    np.add.at(somme, groupes, vecteurs * poids[:, None])
    total = np.bincount(groupes, weights=poids, minlength=n_groupes)
    total[total == 0] = 1.0
    return (somme / total[:, None]).astype(np.float32)


def ranger_dans_les_familles(cartes: list[str], matrice_norm: np.ndarray,
                             existantes: dict[str, tuple[int, bool]]) -> dict[str, tuple[int, bool]]:
    """Familles de cartes dans le nouvel espace, numéros et noms conservés.

    Une famille garde ses cartes. Son centre se recalcule dans le nouvel espace,
    depuis ses membres d'origine (ceux que le clustering avait placés, pas les
    rattachés par défaut) ; à défaut, depuis tous ses membres. Une carte que
    les familles ne connaissaient pas rejoint le centre le plus proche, et
    porte la marque d'un rattachement (`True`).

    `existantes` : {carte: (famille, rattachée)}. Rend le même format, pour
    toutes les cartes connues ou nouvelles.
    """
    pos = {c: i for i, c in enumerate(cartes)}
    membres: dict[int, list[int]] = {}
    origines: dict[int, list[int]] = {}
    for carte, (famille, rattachee) in existantes.items():
        i = pos.get(carte)
        if i is None or famille < 0:
            continue
        membres.setdefault(famille, []).append(i)
        if not rattachee:
            origines.setdefault(famille, []).append(i)

    familles = sorted(membres)
    if not familles:
        return dict(existantes)
    centres = normaliser(np.stack([
        matrice_norm[origines.get(f) or membres[f]].mean(axis=0) for f in familles]))

    out = dict(existantes)
    nouvelles = [c for c in cartes if c not in existantes]
    for debut in range(0, len(nouvelles), 4096):
        lot = nouvelles[debut:debut + 4096]
        s = matrice_norm[[pos[c] for c in lot]] @ centres.T
        for carte, j in zip(lot, s.argmax(axis=1)):
            out[carte] = (familles[int(j)], True)
    return out


def masque_couleurs(identite) -> int:
    """Identité couleur en entier (un bit par couleur), pour comparer vite."""
    m = 0
    for c in identite or ():
        m |= _BITS.get(c, 0)
    return m


def compatibles(masques_cartes: np.ndarray, masques_commandants: np.ndarray) -> np.ndarray:
    """1 quand l'identité de la carte tient dans celle du commandant."""
    return ((masques_cartes & ~masques_commandants) == 0).astype(np.float32)


def verifier_taille(n_cartes: int, n_commandants: int, octets: int) -> list[str]:
    """Motifs de refus de publication ; vide si le modèle peut partir en ligne."""
    motifs = []
    if n_cartes > MAX_CARTES:
        motifs.append(f"{n_cartes} cartes, plus que les {MAX_CARTES} admises")
    if n_commandants > MAX_COMMANDANTS:
        motifs.append(f"{n_commandants} commandants, plus que les {MAX_COMMANDANTS} admis")
    if octets > MAX_OCTETS:
        motifs.append(f"{octets / 1e6:.0f} Mo de fichiers, plus que les "
                      f"{MAX_OCTETS / 1e6:.0f} Mo admis")
    return motifs
