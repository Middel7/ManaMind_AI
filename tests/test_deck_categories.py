"""Tests des catégories d'un deck : rangement des tags et comparaison aux decks similaires."""

from manamind import deck_categories
from manamind.deck_categories import (
    CATEGORIES,
    card_categories,
    categorize,
    curve_rows,
    summarize,
)
from manamind.nouveautes import compacte
from manamind.recommandations import Commandant, Deck, Reference, Referentiel, Stat
from manamind.roles_deck import decrire


def test_cinquante_categories_distinctes():
    assert len(CATEGORIES) == 50
    assert len(set(CATEGORIES)) == 50


def test_tags_sans_role_hors_categorie():
    # Cycles, curiosités de nom, règles, capacités trop générales, impressions,
    # ancien type de carte (Dark Ritual était un « interrupt », pas un contresort).
    for tag in ("cycle-rav-shockland", "alliteration", "namesake spell",
                "errata", "activated ability", "oversized", "unique token",
                "artwork series land", "interrupt"):
        assert categorize(tag) is None, tag


def test_tags_ranges_par_role():
    attendu = {
        "draw engine": "Pioche de cartes",
        "mana rock": "Production de mana",
        "land ramp": "Recherche de terrains",
        "tutor-land-basic": "Recherche de terrains",
        "tutor-to-hand": "Tuteurs",
        "spot removal": "Destruction ciblée",
        "multi removal": "Destruction ciblée",
        "sweeper": "Destruction de masse",
        "mana leak series": "Contresorts",
        "flicker-creature": "Scintillement et arrivées",
        "extra turn": "Tours et phases supplémentaires",
        "alternate win condition": "Conditions de victoire",
        "synergy-vehicle": "Véhicules",
        "synergy-equipment": "Équipements",
        "synergy-artifact": "Artefacts",
        "synergy-saga": "Sagas",
        "synergy-aura": "Auras",
        "synergy-enchantment": "Enchantements",
    }
    for tag, categorie in attendu.items():
        assert categorize(tag) == categorie, tag


def test_faux_amis_ecartes():
    # Sous-chaînes trompeuses : « draw » dans drawback, « ramp » dans trample,
    # « extra » dans extract, « flip » dans coin flip, « hate- » qui combat x.
    assert categorize("drawback") != "Pioche de cartes"
    assert categorize("gives trample") != "Production de mana"
    assert categorize("extract") is None
    assert categorize("coin flip") == "Hasard, dés et pièces"
    assert categorize("hate-graveyard") == "Anti-stratégies"
    assert categorize("fetchable") == "Terrains et synergies de terrain"


def test_destruction_ciblee_sans_faux_positifs():
    # Koma : « saboteur » est un déclencheur de combat, pas une destruction.
    koma = ["saboteur", "repeatable creature tokens", "rhystic"]
    assert "Destruction ciblée" not in card_categories(koma)
    assert "Évasion et combat" in card_categories(koma)
    # Extinction Event : un balai, compté en masse et pas en ciblée.
    extinction = ["removal-creature", "removal-exile", "sweeper-one-sided"]
    assert card_categories(extinction) >= {"Destruction de masse"}
    assert "Destruction ciblée" not in card_categories(extinction)
    # Swords to Plowshares reste une destruction ciblée.
    assert "Destruction ciblée" in card_categories(["spot removal", "removal-exile"])


def test_resume_classe_selon_les_decks_similaires():
    tags = {
        "Sol Ring": ["mana rock", "fast mana"],
        "Rhystic Study": ["draw engine"],
        "Swords to Plowshares": ["spot removal"],
        "Forest": ["fetchable", "cycle-lea-basic-land"],
    }
    deck = {"Sol Ring": 1, "Forest": 30}
    # Sur 10 decks : 10 Sol Ring, 8 Rhystic Study, 5 Swords, 250 Forêts.
    population = {"Sol Ring": 10, "Rhystic Study": 8,
                  "Swords to Plowshares": 5, "Forest": 250}

    rows = summarize(deck, population, 10, tags)

    # L'interaction ne se classe pas : la page la compte sur les rôles, à part.
    assert [row["category"] for row in rows] == [
        "Terrains et synergies de terrain", "Production de mana", "Pioche de cartes"]
    terrains, mana, pioche = rows
    assert (terrains["deck"], terrains["similar"]) == (30, 25.0)
    # Deux tags de la même catégorie ne comptent la carte qu'une fois.
    assert mana["deck"] == 1 and mana["similar"] == 1.0
    assert pioche["deck"] == 0 and pioche["similar"] == 0.8

    # À l'échelle d'un deck deux fois plus petit, dans le même ordre.
    moitie = summarize(deck, population, 10, tags, scale=0.5)
    assert [(row["category"], row["similar"]) for row in moitie] == [
        ("Terrains et synergies de terrain", 12.5), ("Production de mana", 0.5),
        ("Pioche de cartes", 0.4)]
    assert [row["deck"] for row in moitie] == [row["deck"] for row in rows]


def test_cartes_du_deck_et_cartes_manquantes():
    tags = {
        "Sol Ring": ["mana rock"],
        "Arcane Signet": ["mana rock"],
        "Mind Stone": ["mana rock"],
        "Fellwar Stone": ["mana rock"],
        "Bloodline Keeper // Lord of Lineage": ["repeatable creature tokens"],
    }
    # Le deck écrit la carte recto-verso par sa face avant, en minuscules.
    deck = {"Sol Ring": 1, "Fellwar Stone": 1, "bloodline keeper": 1}
    population = {"Sol Ring": 10, "Arcane Signet": 9, "Mind Stone": 4,
                  "Bloodline Keeper // Lord of Lineage": 2}

    rows = {row["category"]: row for row in summarize(deck, population, 10, tags)}

    mana = rows["Production de mana"]
    # Du moins joué ailleurs au plus joué ; Fellwar Stone n'est joué nulle part.
    assert mana["cards"] == [{"card_name": "Fellwar Stone", "rate": 0.0},
                             {"card_name": "Sol Ring", "rate": 100.0}]
    # Les absentes, de la plus jouée à la moins jouée.
    assert mana["missing"] == [{"card_name": "Arcane Signet", "rate": 90.0},
                               {"card_name": "Mind Stone", "rate": 40.0}]
    # La face avant suffit à reconnaître la carte du deck.
    assert rows["Jetons"]["missing"] == []


def test_resume_limite_et_sans_decks_similaires():
    tags = {f"Carte {i}": [tag] for i, tag in enumerate(
        ["mana rock", "draw engine", "spot removal", "sweeper"])}
    population = {name: 1 for name in tags}
    # Les catégories d'interaction ne prennent pas de place dans le classement.
    rows = summarize({}, population, 1, tags, top=2)
    assert [row["category"] for row in rows] == ["Pioche de cartes", "Production de mana"]
    assert summarize({"Carte 0": 1}, {}, 0, tags) == []


def test_courbe_par_cout_et_cartes_manquantes():
    profiles = {
        "Sol Ring": (1.0, "Artifact"),
        "Arcane Signet": (2.0, "Artifact"),
        "Mind Stone": (2.0, "Artifact"),
        "Craterhoof Behemoth": (8.0, "Creature — Beast"),
        "Command Tower": (0.0, "Land"),
        "Jwari Disruption // Jwari Ruins": (2.0, "Instant // Land"),
    }
    deck = {"Sol Ring": 1, "Mind Stone": 1, "Command Tower": 1,
            "Craterhoof Behemoth": 1, "Jwari Disruption // Jwari Ruins": 1}
    population = {"Sol Ring": 10, "Arcane Signet": 9, "Mind Stone": 2,
                  "Command Tower": 10}

    rows = curve_rows(deck, population, 10, profiles)

    assert [row["bucket"] for row in rows] == list(range(8))
    # Les terrains sont hors de la courbe, un sort au verso terrain aussi : la barre
    # que dessine la page ne le compte pas, et ouvrirait une carte de plus.
    assert rows[0]["cards"] == [] and rows[0]["missing"] == []
    deux = rows[2]
    assert [c["card_name"] for c in deux["cards"]] == ["Mind Stone"]
    assert deux["missing"] == [{"card_name": "Arcane Signet", "rate": 90.0}]
    # 7 et plus partagent la dernière barre.
    assert rows[7]["cards"] == [{"card_name": "Craterhoof Behemoth", "rate": 0.0}]


def test_courbe_sans_deck_similaire():
    profiles = {"Sol Ring": (1.0, "Artifact"), "Counterspell": (2.0, "Instant")}

    rows = curve_rows({"Sol Ring": 1, "Counterspell": 1}, {}, 0, profiles)

    # Les cartes du deck restent ; rien ne permet de dire qui d'autre les joue,
    # ni ce qui manquerait.
    assert rows[1] == {"bucket": 1, "cards": [{"card_name": "Sol Ring", "rate": None}],
                       "missing": None}
    assert all(row["missing"] is None for row in rows)


def _place(cartes, taux, *, commandant="Alesha", decks=1000):
    """Un deck situé parmi `decks` autres ; `cartes` décrit le catalogue."""
    base = Referentiel(cartes={
        compacte(nom): decrire(nom=nom, type_line=type_line, cout=cout, mana="", texte="",
                               identite=identite, tags=(), legale=legale)
        for nom, type_line, cout, identite, legale in cartes})
    stats = {compacte(nom): Stat(decks=round(part * decks / 100), taux=part, partout=0, noms=(nom,))
             for nom, part in taux.items()}
    reference = Reference(Commandant(commandant, decks)) if decks else Reference()
    return lambda session, commander, liste: Deck(liste, commander, reference, base, stats)


CATALOGUE = [
    ("Alesha", "Legendary Creature", 3.0, "WR", True),
    ("Arcane Signet", "Artifact", 2.0, "", True),
    ("Fire // Ice", "Instant // Instant", 2.0, "UR", True),
    ("Counterspell", "Instant", 2.0, "U", True),
    ("Dockside Extortionist", "Creature", 2.0, "R", False),
    ("Primeval Titan", "Creature", 6.0, "G", False),
    ("Mountain", "Basic Land — Mountain", 0.0, "R", True),
]


def test_analyse_lit_les_decks_et_les_taux_des_recommandations(monkeypatch):
    monkeypatch.setattr(deck_categories, "situer", _place(CATALOGUE, {
        "Arcane Signet": 83.46, "Fire": 0.04, "Counterspell": 40.0,
        "Dockside Extortionist": 12.0, "Primeval Titan": 9.0}))
    monkeypatch.setattr(deck_categories, "card_tags", lambda session, names: {
        name: ["mana rock"] for name in names})

    resultat = deck_categories.analyze(None, "Alesha", [
        ("Alesha", 1), ("fire / ice", 1), ("Dockside Extortionist", 1), ("Mountain", 20)])

    mana = next(row for row in resultat["categories"] if row["category"] == "Production de mana")
    # Une carte infiniment rare n'est pas « dans aucun deck », et une carte
    # interdite que le deck joue garde sa place chez les autres.
    assert mana["cards"] == [{"card_name": "fire / ice", "rate": 0.1},
                             {"card_name": "Dockside Extortionist", "rate": 12.0}]
    # Ni carte d'une autre couleur, ni carte interdite, ni carte déjà là.
    assert mana["missing"] == [{"card_name": "Arcane Signet", "rate": 83.5}]
    # Ni le commandant ni les terrains de base ne comptent. Ailleurs, moins d'une carte
    # par deck ; ramené aux deux sorts de celui-ci, deux.
    assert (mana["deck"], mana["similar"]) == (2, 2.0)
    assert resultat["curve"][2] == {"bucket": 2, "cards": mana["cards"], "missing": mana["missing"]}


def test_analyse_d_un_commandant_inconnu(monkeypatch):
    monkeypatch.setattr(deck_categories, "situer", _place(CATALOGUE, {}, decks=0))
    monkeypatch.setattr(deck_categories, "card_tags", lambda session, names: {})

    resultat = deck_categories.analyze(None, "Alesha", [("Arcane Signet", 1)])

    assert resultat["categories"] == []
    assert resultat["curve"][2] == {
        "bucket": 2, "cards": [{"card_name": "Arcane Signet", "rate": None}], "missing": None}
