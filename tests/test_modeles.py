"""Réentraînement des modèles : voisins, familles, couleurs, garde-fous."""
from __future__ import annotations

import numpy as np

from manamind import modeles


def _m(*lignes):
    return modeles.normaliser(np.array(lignes, dtype=np.float32))


def test_les_voisins_excluent_la_carte_elle_meme_et_sont_ordonnes():
    m = _m([1, 0], [0.9, 0.1], [0, 1], [0.1, 0.9])
    idx, sim = modeles.voisins(m, top=2, lot=3)
    assert idx[0].tolist() == [1, 3]
    assert idx[2].tolist() == [3, 1]
    assert (sim[:, 0] >= sim[:, 1]).all()
    assert 0 not in idx[0]


def test_moyennes_ponderees_par_groupe():
    vecs = np.array([[1, 0], [0, 1], [2, 2]], dtype=np.float32)
    out = modeles.moyennes_ponderees(np.array([0, 0, 2]), vecs, np.array([3.0, 1.0, 1.0]), 3)
    assert np.allclose(out[0], [0.75, 0.25])
    assert np.allclose(out[1], [0, 0])     # groupe vide
    assert np.allclose(out[2], [2, 2])


def test_les_familles_gardent_leurs_cartes_et_accueillent_les_nouvelles():
    cartes = ["Ange A", "Ange B", "Rampe A", "Rampe B", "Ange neuf", "Rampe neuve"]
    m = _m([1, 0], [0.95, 0.05], [0, 1], [0.05, 0.95], [0.9, 0.2], [0.1, 0.8])
    existantes = {
        "Ange A": (7, False), "Ange B": (7, True),
        "Rampe A": (3, False), "Rampe B": (3, False),
        "Carte disparue": (3, False),    # hors vocabulaire : garde sa famille
    }
    out = modeles.ranger_dans_les_familles(cartes, m, existantes)
    assert out["Ange A"] == (7, False) and out["Ange B"] == (7, True)
    assert out["Carte disparue"] == (3, False)
    assert out["Ange neuf"] == (7, True)
    assert out["Rampe neuve"] == (3, True)


def test_compatibilite_des_couleurs():
    cartes = np.array([modeles.masque_couleurs(c) for c in (["W"], ["W", "U"], [], ["G"])])
    cmd = np.array([modeles.masque_couleurs(["W", "U"])] * 4)
    assert modeles.compatibles(cartes, cmd).tolist() == [1, 1, 1, 0]


def test_le_garde_fou_refuse_un_modele_trop_gros():
    assert modeles.verifier_taille(35_000, 2_700, 30_000_000) == []
    motifs = modeles.verifier_taille(modeles.MAX_CARTES + 1, 2_700, modeles.MAX_OCTETS + 1)
    assert len(motifs) == 2
