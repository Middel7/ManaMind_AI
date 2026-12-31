"""« Optimiser entre mes decks » : quelle carte serait mieux employée ailleurs."""
from types import SimpleNamespace

import pytest

from manamind import deplacements
from manamind.deplacements import Deck, meilleurs_deplacements
from manamind.disponibilite import cle


def _taux(**cartes):
    return {carte: {"inclusion_rate": taux, "decks_with_card": 10, "total_decks": 100}
            for carte, taux in cartes.items()}


def _deck(identifiant, commandant, *cartes):
    return Deck(identifiant, f"Deck {identifiant}", commandant, {c: c.title() for c in cartes})


def test_la_carte_va_au_deck_qui_la_joue_le_plus():
    decks = [_deck("a", "Alpha", "epee"), _deck("b", "Beta", "autre"), _deck("c", "Gamma", "autre")]
    taux = {"Alpha": _taux(epee=5), "Beta": _taux(epee=30), "Gamma": _taux(epee=60)}
    trouves, comparees, refuses = meilleurs_deplacements(decks, taux, {"epee"})
    assert (comparees, refuses) == (1, 0)
    assert [(m["from_deck_id"], m["to_deck_id"], m["gain"]) for m in trouves] == [("a", "c", 55)]


def test_un_deck_qui_a_deja_la_carte_n_est_pas_une_destination():
    decks = [_deck("a", "Alpha", "epee"), _deck("b", "Beta", "epee")]
    taux = {"Alpha": _taux(epee=5), "Beta": _taux(epee=60)}
    assert meilleurs_deplacements(decks, taux, {"epee"})[0] == []


def test_une_carte_sans_statistique_dans_son_deck_reste_a_sa_place():
    decks = [_deck("a", "Alpha", "epee"), _deck("b", "Beta", "autre")]
    # Rien ne la situe : elle ne compte pas parmi les cartes comparées.
    assert meilleurs_deplacements(decks, {"Alpha": {}, "Beta": _taux(epee=60)}, {"epee"}) == (
        [], 0, 0)


def test_les_commandants_ne_se_deplacent_pas():
    decks = [_deck("a", "Alpha & Omega", "omega"), _deck("b", "Beta", "autre")]
    taux = {"Alpha & Omega": _taux(omega=5), "Beta": _taux(omega=60)}
    assert meilleurs_deplacements(decks, taux, {"omega"}) == ([], 0, 0)


def test_une_carte_ne_rejoint_pas_le_deck_qu_elle_commande():
    """La liste de ce deck a oublié son propre commandant."""
    decks = [_deck("a", "Alpha", "omega"), _deck("b", "Omega", "autre")]
    taux = {"Alpha": _taux(omega=40), "Omega": _taux(omega=100)}
    assert meilleurs_deplacements(decks, taux, {"omega"})[0] == []


def test_un_deplacement_ecarte_ne_revient_pas_sous_une_autre_destination():
    decks = [_deck("a", "Alpha", "epee"), _deck("b", "Beta", "autre"), _deck("c", "Gamma", "autre")]
    taux = {"Alpha": _taux(epee=5), "Beta": _taux(epee=30), "Gamma": _taux(epee=60)}
    refus = {("epee", "alpha", "gamma")}
    # Le refus se compte : la page ne dit pas que rien n'est mieux employé ailleurs.
    assert meilleurs_deplacements(decks, taux, {"epee"}, refus) == ([], 1, 1)
    # Refusé vers un deck qui n'est plus le meilleur, il laisse la carte proposée.
    refus = {("epee", "alpha", "beta")}
    trouves, *_ = meilleurs_deplacements(decks, taux, {"epee"}, refus)
    assert [m["to_deck_id"] for m in trouves] == ["c"]


def test_deux_decks_du_meme_commandant_ne_s_echangent_rien():
    decks = [_deck("a", "Alpha", "epee"), _deck("b", "Alpha", "autre")]
    assert meilleurs_deplacements(decks, {"Alpha": _taux(epee=40, autre=40)}, {"epee", "autre"})[0] == []


def test_un_deck_sans_commandant_ne_se_compare_pas():
    assert not _deck("a", "Unknown", "epee").comparable
    assert not _deck("a", "", "epee").comparable
    assert not _deck("a", "Alpha").comparable


@pytest.fixture
def statistiques(monkeypatch):
    """Les taux que `_taux` rend d'un commandant, d'après des lignes (commandant, carte, taux)."""
    monkeypatch.setattr(deplacements, "referentiel", lambda: SimpleNamespace(
        corrections={"Knights'Charge": "Knights' Charge"}))

    def lire(commandant, *lignes, publics=500):
        rendues = [SimpleNamespace(commander=nom, card_name=carte, inclusion_rate=taux,
                                   decks_with_card=1, total_decks=publics)
                   for nom, carte, taux in lignes]
        session = SimpleNamespace(execute=lambda _sql, valeurs: [
            ligne for ligne in rendues if ligne.commander in valeurs["noms"]])
        lus = deplacements._taux(session, [commandant])[commandant]
        return {carte: ligne["inclusion_rate"] for carte, ligne in lus.items()}
    return lire


@pytest.mark.parametrize("ordre", [1, -1])
def test_une_carte_citee_sous_deux_ecritures_garde_le_taux_de_la_plus_jouee(statistiques, ordre):
    lignes = [("Alpha", "Doomsday", 80.0), ("Alpha", "DOOMSDAY", 1.3)][::ordre]
    assert statistiques("Alpha", *lignes) == {"doomsday": 80.0}


def test_une_carte_que_les_statistiques_ecrivent_mal_se_compare_quand_meme(statistiques):
    assert statistiques("Alpha", ("Alpha", "Knights'Charge", 77.0)) == {"knights' charge": 77.0}


def test_sous_cinq_decks_publics_un_commandant_ne_se_compare_pas(statistiques):
    """« +99 points » tenait à un seul deck, là où « Améliorer » refuse de comparer."""
    assert statistiques("Alpha", ("Alpha", "Fell the Mighty", 100.0), publics=4) == {}
    assert statistiques("Alpha", ("Alpha", "Fell the Mighty", 100.0), publics=5) == {
        "fell the mighty": 100.0}


def test_un_nom_mal_ecrit_dans_un_deck_y_designe_la_meme_carte(monkeypatch):
    """Elle se proposait à un deck qui l'avait déjà ; celui de départ garde son écriture."""
    monkeypatch.setattr(deplacements, "referentiel", lambda: SimpleNamespace(
        corrections={"Knights'Charge": "Knights' Charge"}))
    listes = [SimpleNamespace(deck_id="a", card_name="Knights' Charge"),
              SimpleNamespace(deck_id="b", card_name="Knights'Charge")]
    lignes = [SimpleNamespace(deck_id="a", name="a", commander="Alpha"),
              SimpleNamespace(deck_id="b", name="b", commander="Beta")]
    session = SimpleNamespace(execute=lambda sql, _valeurs:
                              lignes if "user_moxfield_decks" in str(sql) else listes)
    decks, carte = deplacements._decks(session, 1), cle("Knights' Charge")
    assert [deck.cartes for deck in decks] == [
        {carte: "Knights' Charge"}, {carte: "Knights'Charge"}]
    taux = {"Alpha": {carte: {"inclusion_rate": 5.0}}, "Beta": {carte: {"inclusion_rate": 60.0}}}
    assert meilleurs_deplacements(decks, taux, {carte})[0] == []


def test_une_seule_carte_prise_pour_une_paire_a_ses_statistiques(statistiques):
    lignes = [("Boo, Timeless Heroes & Minsc", "Sol Ring", 93.0)]
    assert statistiques("Minsc & Boo, Timeless Heroes", *lignes) == {"sol ring": 93.0}


def test_un_commandant_dont_le_nom_porte_une_esperluette_reste_a_sa_place():
    duo = "Minsc & Boo, Timeless Heroes"
    decks = [Deck("a", "a", duo, {cle(duo): duo}), _deck("b", "Beta", "autre")]
    taux = {duo: {cle(duo): {"inclusion_rate": 5.0}},
            "Beta": {cle(duo): {"inclusion_rate": 60.0}}}
    assert meilleurs_deplacements(decks, taux, {cle(duo)}) == ([], 0, 0)
