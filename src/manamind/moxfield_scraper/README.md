# moxfield_scraper

Collecte les decks Commander publics de moxfield.com et les écrit en base. Le HTML
transite en mémoire, sans fichier intermédiaire. Il tourne sur le poste de travail :
Playwright n'est pas dans l'image du site en ligne.

## Ce qu'il écrit

Deux tables de ManaMind, gérées par Alembic :

| Table | Contenu |
|---|---|
| `deck_cards` | une ligne par carte et par deck : `deck_id`, `commander`, `card_name`, `is_commander`, `quantity`, plus les données du deck répétées sur chaque ligne (`bracket`, `price`, `currency`, `deck_type`, dates) |
| `commanders` | commandants suivis + état de reprise (`rank`, `color_identity`, `decks_extracted`, `first_extracted_at`, `last_scraped_at`) |

Les anciennes tables `mox_*` n'existent plus (migration `20260713_refactor_deck_cards_drop_mox`).

Le `bracket` enregistré est celui que calcule l'application (`manamind.deck_bracket`), pas
celui qu'affiche Moxfield. Après un changement de règles, `scripts/recalc_brackets.py`
recalcule ceux déjà en base.

## Utilisation

Le plus simple est l'onglet « Collecte » de la page Administration, serveur lancé sur le
poste : decks récents, commandants les moins récemment collectés ou les moins fournis, ou un
commandant nommé. Une collecte par commandant recalcule ses taux d'inclusion ; chaque
collecte ramène ensuite les commandants à 1 000 decks au plus.

En ligne de commande, avec le venv activé (`.venv/Scripts/activate`) et le schéma créé
(`alembic upgrade head`).

Note : `uv run` échoue sur ce projet, indépendamment du scraper — `umap-learn`
tire `numba` 0.53.1, qui ne compile pas sur Python 3.12. Utiliser le python du
venv directement (`.venv\Scripts\python.exe`).

```bash
playwright install chromium        # une fois par machine — le navigateur

python scripts/scrape_moxfield.py import-commanders data/TOPCOMMANDER.csv
python scripts/scrape_moxfield.py top --limit 200          # N decks par commandant, par rang
python scripts/scrape_moxfield.py commander "The Ur-Dragon" --limit 500
python scripts/scrape_moxfield.py recent --limit 1000      # tous commandants
```

`DATABASE_URL` est lue dans le `.env` du projet ; `--db` la remplace. Il faut une base
PostgreSQL : les requêtes en emploient la syntaxe.

`top` ne parcourt que les commandants qui ont un rang : lancer `import-commanders` avant.
Le CSV (colonnes `Rank`, `Name`, `Colors`) est dans `data/`, ignoré par git.

`commander` et `top` recalculent les statistiques d'inclusion des commandants collectés,
`recent` et `reparse` non : lancer ensuite `scripts/mox_to_stats.py`. Dans tous les cas, finir
par `scripts/compute_commander_tfidf.py`, ou par le réentraînement de la page Administration.

Depuis du code :

```python
import os

from manamind.moxfield_scraper import make_engine, scrape

engine = make_engine(os.environ["DATABASE_URL"])
stats = scrape(engine, commander="The Ur-Dragon", limit=500)
```

## La base porte l'état

Il n'y a pas de fichier de reprise. Un `Ctrl-C` pendant `top` puis un relancement reprend
au commandant interrompu : `pending_commanders()` ne rend que ceux dont `last_scraped_at` est
vide, et `known_deck_ids()` filtre les decks déjà présents. Rien à nettoyer entre deux runs.
L'administration, elle, retélécharge les decks déjà connus.

`upsert_decks()` **remplace** la decklist d'un deck (delete + insert) au lieu de
la fusionner : un deck modifié sur Moxfield reflète sa nouvelle liste, pas l'union
des deux versions. `first_scraped_at` est conservé.

## Alembic

`deck_cards` et `commanders` n'ont pas de modèle SQLAlchemy : leurs migrations s'écrivent à la
main. L'autogenerate les ignore (`include_object`, dans `alembic/env.py`).

## Architecture

```
links.py    collect_deck_ids()   -> [deck_id]        Playwright sync, pilote la liste publique
fetch.py    stream_deck_html()   -> (deck_id, html)  Playwright async, N pages en parallèle
parser.py   parse_deck_html()    -> Deck | None      fonction PURE : ni réseau, ni disque
db.py       upsert_decks()                           SQL PostgreSQL, remplace le deck entier
pipeline.py scrape()                                 le seul module qui fait le lien
cli.py                                               argparse ; appelé par scripts/scrape_moxfield.py
```

`parser.py` ne connaît pas la base, `db.py` ne connaît pas Moxfield. C'est ce qui
permet de tester le parser sur du HTML d'exemple sans rien lancer :

```bash
python -m pytest tests/moxfield_scraper -q
```

`test_db.py` demande PostgreSQL : il travaille dans un schéma jetable, créé puis supprimé.

## Quand Moxfield change son HTML

C'est le point de rupture le plus probable. `parser.py` dépend du markup de la page d'un deck
(classes `decklist-card`, `table-deck-row-link`…), `links.py` et `fetch.py` de la liste
publique, de ses filtres et de la bannière de consentement. Les tests rejouent du HTML
d'exemple : ils ne voient pas un changement du site. Le signe, c'est une collecte où presque
tous les decks sont « incomplets » (moins de 70 cartes différentes lues).

Filet de sécurité : lancer les gros runs avec `--html-cache data/moxfield_html`, placé
avant la sous-commande. Les pages brutes sont conservées, et après correction du parser :

```bash
python scripts/scrape_moxfield.py reparse data/moxfield_html
```

reconstruit la base **sans re-scraper**.

## Réglages

Les trois premières options se placent avant la sous-commande, `--refresh` et `--start` après.

| Option | Défaut | Effet |
|---|---|---|
| `--concurrency` | 7 | pages Chromium en parallèle — baisser si le navigateur devient instable |
| `--page-wait-ms` | 8000 | attente max du rendu de la decklist — monter si beaucoup de decks « incomplets » |
| `--no-headless` | — | affiche le navigateur, indispensable au premier run pour vérifier les sélecteurs |
| `--refresh` | — | re-télécharge même ce qui est déjà en base (rafraîchit prix, bracket, decklist) |
