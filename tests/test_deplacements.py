"""« Optimiser entre mes decks » : quelle carte serait mieux employée ailleurs."""
from types import SimpleNamespace

from manamind import deplacements
from manamind.deplacements import Deck, meilleurs_deplacements


def _taux(**cartes):
    return {cle: {"inclusion_rate": taux, "decks_with_card": 10, "total_decks": 100}
            for cle, taux in cartes.items()}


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


def test_une_carte_citee_sous_deux_ecritures_garde_le_taux_de_la_plus_jouee():
    lignes = [SimpleNamespace(commander="Alpha", card_name=nom, inclusion_rate=taux,
                              decks_with_card=1, total_decks=500)
              for nom, taux in (("Doomsday", 80.0), ("DOOMSDAY", 1.3))]
    for ordre in (lignes, lignes[::-1]):
        session = SimpleNamespace(execute=lambda _sql, _valeurs, ordre=ordre: ordre)
        assert deplacements._taux(session, ["Alpha"])["Alpha"]["doomsday"]["inclusion_rate"] == 80
