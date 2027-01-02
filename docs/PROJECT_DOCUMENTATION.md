# ManaMind AI — Documentation

> Source unique de vérité pour le projet. Mise à jour obligatoire à chaque changement d'architecture.  
> Utilisable directement comme contexte pour tout assistant externe (ChatGPT, Claude, etc.).  
> Dernière mise à jour : 2027-01-02

```powershell
# Lancer le serveur, depuis la racine du dépôt
.venv\Scripts\python.exe start.py
# → http://127.0.0.1:8080

# Créer un compte administrateur, ou changer son mot de passe :
#   .venv\Scripts\python.exe scripts\migrate_to_admin.py --email <adresse>
# Le script demande le mot de passe sans l'afficher ni le laisser dans
# l'historique du terminal.

# ⚠ Ne PAS utiliser `uv run` : il resynchronise tout l'environnement et bute sur
# numba 0.53.1 (dépendance de umap-learn), incompatible avec Python 3.12.
```

---

## 1. Objectif du projet

Application web privée pour gérer une collection de cartes Magic: The Gathering et
des decks Commander, et tirer parti de ce que l'on possède déjà.

- **Ma collection** : enregistrer ses exemplaires (édition, finition, langue, état),
  les importer d'un fichier ou d'une liste, retrouver ceux qu'aucun deck n'emploie.
- **Mes decks** : créer, importer ou choisir un préconstruit ; suivre la courbe de
  mana, les jetons, les cartes manquantes, le bracket et les combos connus.
- **Améliorer** : analyse d'un deck, cartes à ajouter, cartes à retirer,
  déplacements entre decks.
- **Buylist** : ce qui manque à ses decks, les nouveautés, et les cartes choisies
  à la main.
- **Découvrir** : trouver un commandant depuis sa collection, depuis une carte ou
  depuis un deck existant.

Repo : https://github.com/Middel7/ManaMind_AI — branche active : `main`

---

## 2. Stack technique

| Composant | Technologie |
|---|---|
| Langage | Python 3.12 (`>=3.12,<3.13`) |
| API Web | FastAPI + Uvicorn (`server.py`) |
| Gestion dépendances | `uv` (jamais `pip` directement) |
| Base de données | PostgreSQL 18, désignée par `DATABASE_URL` (`.env`) |
| Front | HTML, CSS et JavaScript sans framework ni bundler ; PWA |
| ORM | SQLAlchemy 2.0 (`Mapped`/`mapped_column`) |
| Migrations | Alembic, appliquées au démarrage du serveur : tables de ManaMind ici, catalogue dans MTG-DB |
| Package partagé | `mtgdb` — `git+https://github.com/Middel7/MTG-DB.git` |
| Calcul en ligne | numpy, pandas, scikit-learn, XGBoost (groupe `analyze`) |
| Calcul et collecte sur le poste | torch, gensim, umap-learn… (groupe `ml`) ; Playwright (groupe `scrape`) |
| Tests | pytest |
| Linting/Format | `ruff` (line-length=100) |
| Production | Docker Compose et Caddy ; GitHub Actions met en ligne chaque fusion dans `main` |

---

## 3. Structure du dépôt

```
ManaMind_AI/
├── server.py                        ← Point d'entrée FastAPI
├── start.py                         ← Lanceur du poste : rechargement automatique, navigateur
├── pyproject.toml / uv.lock         ← Dépendances (toujours committés ensemble)
├── alembic.ini / alembic/           ← Migrations des tables de ManaMind
├── Dockerfile, .dockerignore        ← Image de production : le serveur, sans l'atelier
├── docker-compose.yml               ← Développement seulement ; la production a le sien dans deploy/
├── .github/workflows/               ← mise-en-ligne.yml : tests, puis mise en ligne
├── CLAUDE.md, AGENTS.md             ← Règles d'écriture du code (même contenu)
├── .env                             ← DATABASE_URL (ignoré par git) ; modèle : .env.example
│
├── dashboard.html                   ← Une page = un fichier HTML à la racine
├── collection*.html                 ← Collection, ajout, import, extensions, inutilisées,
│                                      thèmes, commandants, Buylist (collection_buylist.html)
├── deck*.html                       ← Decks : liste, création, fiche, préconstruits,
│                                      déplacements, changement de commandant
├── improve.html                     ← Améliorer : analyse, ajouts, retraits
├── card_commander.html              ← Trouver un commandant pour une carte
├── profile.html, admin.html         ← Profil, administration
├── login.html, register.html, password.html, legal.html
├── introuvable.html                 ← Page 404
│
├── static/css/                      ← tokens.css, app.css (le socle), compte.css
├── static/js/                       ← mm.js (le socle), analyse.js, moteur-ia.js,
│                                      commandants.js, themes.js, compte.js, sw.js
├── static/img/, assets/             ← Logo et icônes servis ; originaux et fonds
│
├── src/manamind/
│   ├── routers/                     ← 17 routers, un par domaine ; erreurs.py ; _shared.py
│   ├── auth.py, mail.py             ← Comptes, sessions, e-mail de réinitialisation
│   ├── collection_store.py          ← Exemplaires : lecture, écriture, statistiques
│   ├── user_decks.py                ← Decks d'un compte : lecture, écriture
│   ├── disponibilite.py             ← Possédée, libre, utilisée, à vérifier : la règle unique
│   ├── cartes_inutilisees.py        ← Cartes possédées qu'aucun deck ne cite
│   ├── accueil.py                   ← Ce que l'accueil propose de faire
│   ├── recommandations.py           ← Cartes à ajouter, à retirer, et pourquoi
│   ├── roles_deck.py                ← Rôle d'une carte (pioche, accélération…)
│   ├── diagnostic_deck.py           ← Rôles, terrains et sources d'un deck, et leurs repères
│   ├── deck_bracket.py, combos.py   ← Bracket estimé, combos à deux cartes
│   ├── deck_categories.py           ← Les cinquante catégories de cartes, pour l'analyse d'un deck
│   ├── commander_curve.py           ← Courbe de mana de référence par commandant
│   ├── commanders.py                ← Écriture canonique d'un commandant ou d'une paire
│   ├── card_commander_matcher.py    ← Référentiel commun aux trois recherches de commandant
│   ├── collection_advisor.py        ← Commandants jouables avec sa collection
│   ├── commander_swap.py            ← Autre commandant pour un deck
│   ├── deplacements.py              ← Cartes mieux placées dans un autre deck
│   ├── buylist.py, nouveautes.py    ← Buylist, nouvelles cartes
│   ├── precons.py                   ← Préconstruits (MTGJSON)
│   ├── theme_collections.py         ← Collections à thème
│   ├── deck_import/, import_store.py ← Lecture d'une liste, reconnaissance, écriture unique
│   ├── modeles.py                   ← Calculs du réentraînement, vérifiables par les tests
│   ├── moxfield_client.py           ← Ancien stockage des decks en fichiers, que plus rien n'importe
│   ├── moxfield_scraper/            ← Collecte des decks publics (administration)
│   ├── recommandation_populaire.py  ← Ancienne analyse (`POST /upload-deck`), sans écran
│   └── db/                          ← Ré-exports de mtgdb ; engine.py recrée le pool de connexions
│
├── scripts/                         ← Statistiques, modèles, maintenance ; deck_improver.py,
│                                      le moteur IA, est le seul embarqué en production
├── tests/                           ← pytest : unitaires, contrats, navigation, accessibilité
├── deploy/                          ← Mise en ligne, catalogue, sauvegardes
└── docs/PROJECT_DOCUMENTATION.md    ← Ce fichier

data/, outputs/, uploads/, logs/     ← Générés ou lus sur place, hors du dépôt pour l'essentiel
```

---

## 4. Gestion des dépendances

```powershell
uv add --no-sync <package>             # Ajouter une dépendance
uv remove --no-sync <package>          # Retirer une dépendance
uv sync --inexact --no-group ml        # Synchroniser l'environnement

# Mettre à jour mtgdb après un push dans MTG-DB :
uv lock --upgrade-package mtgdb
uv sync --inexact --no-group ml
```

Un `uv sync` nu installe aussi le groupe `ml`, dont `uv.lock` fige numba à 0.53.1 :
l'installation échoue en Python 3.12. `--no-group ml` l'écarte, et `--inexact` laisse
en place ce qu'un poste a déjà de ce groupe. Seuls les scripts d'apprentissage en ont
besoin ; le serveur et les tests s'en passent.

**Règle absolue** : ne jamais utiliser `pip install` / `pip uninstall` dans ce projet.  
Toujours committer `pyproject.toml` ET `uv.lock` ensemble.

### D'où vient le catalogue Magic

**ManaMind ne fabrique pas le catalogue, il le reçoit.** Les tables `scryfall_*` et
`cardmarket_*` appartiennent au dépôt **MTG-DB**, qui en est le seul écrivain. Sur
le poste de travail, elles sont d'ailleurs la propriété du rôle `postgres`, quand le
reste appartient à `manamind` : une migration de ce projet ne peut pas les modifier.

Deux chemins d'alimentation, selon la machine :

| Machine | Comment le catalogue arrive |
|---|---|
| Serveur (Hetzner) | `deploy/pull_catalogue.sh`, en lecture seule depuis la base partagée Render (`relictrade`). Il se lance depuis `/admin` ; rien ne le planifie d'office, voir `deploy/README-HETZNER.md`. |
| Poste de travail | Le pipeline MTG-DB écrit directement dans la base locale : tâche planifiée `MTG-DB Update`, deux fois par jour ; les tags des cartes, une fois par semaine. |

Conséquence pratique : **un catalogue vide ou périmé ne se répare pas depuis ce dépôt.**
Il faut tirer le catalogue (serveur) ou lancer le pipeline MTG-DB (`MTG-DB\update.ps1`, poste).

L'onglet **Catalogue** de `/admin` met ces gestes derrière un bouton, et
n'offre que ce que la machine sait faire — le tirage en ligne, l'import sur le
poste. Une action indisponible reste affichée avec son motif : savoir qu'elle
existe ailleurs vaut mieux que de la voir disparaître. Cinq actions :

| Action | Où | Ce qu'elle fait |
|---|---|---|
| Tirer le catalogue partagé | serveur | `deploy/pull_catalogue.sh --yes`, quelques minutes |
| Compléter les jetons | poste | `MTG-DB/scripts/backfill_card_parts.py` : relit le dernier fichier Scryfall téléchargé et n'écrit que les liaisons carte → jeton manquantes, moins d'une minute |
| Import complet | poste | `MTG-DB/scripts/import_scryfall.py`, environ deux heures |
| Mettre à jour les decks préconstruits | partout | `python -m manamind.precons` : télécharge depuis MTGJSON les decks Commander officiels qui manquent |
| Mettre à jour les combos à deux cartes | partout | `python -m manamind.combos` : relit l'export public de Commander Spellbook, quelques secondes |

Une seule à la fois — elles écrivent dans les tables du catalogue, ou les lisent — et le journal du
sous-processus défile à l'écran. La tâche survit à la fermeture de l'onglet :
elle est reprise au vol à la réouverture.

**Les jetons viennent de la même source.** `scryfall_card_parts` traduit le champ
`all_parts` du bulk Scryfall : pour chaque carte, les jetons, emblèmes et moitiés
de fusion qu'elle met en jeu, désignés par l'impression exacte. C'est ce qui permet
de répondre « de quels jetons ai-je besoin pour jouer ce deck ? » sans deviner —
le texte d'oracle dit « create a 1/1 white Soldier creature token », il ne dit pas
lequel des trois jetons Soldat 1/1 blancs du catalogue est le bon. La table se
remplit à chaque import complet de MTG-DB, et le tirage la copie sur le serveur.

Deux pièges à connaître :

- `pull_catalogue.sh` fait un `pg_dump --schema-only --clean --if-exists` : il **supprime
  et recrée** les tables du catalogue, séquences comprises, puis rebâtit les vues
  matérialisées de ManaMind qui en dépendent (`card_min_price`). Tout ce qu'un script local
  aurait écrit entre deux tirages est perdu — c'est voulu, la source fait autorité.
- `mtgdb` est installé ici en copie, pas en éditable : un correctif poussé dans MTG-DB
  n'arrive qu'après les deux commandes `uv` du début de cette section.

---

## 5. Analyse d'un deck

### Ce que renvoie « Améliorer »

**Fichiers** : `src/manamind/recommandations.py`, page `improve.html`
**Route** : `GET /api/v2/decks/{deck_id}/recommendations`

La page a quatre vues : Analyse, Cartes à ajouter, Cartes à retirer, Nouveautés. Une
même réponse sert les trois premières : `diagnostic`, `additions`, `cuts`, plus
`reference` (les decks auxquels on compare, et la confiance qu'ils méritent) et `rates`
(le taux de chaque carte du deck, que citent les fenêtres de l'analyse). Rien n'est
écrit : ni liste corrigée, ni échange proposé d'office. L'analyse lit en plus
`GET /api/v2/decks/{deck_id}/categories` (`deck_categories.py`), et les nouveautés
`GET /api/commander-new-cards` (`nouveautes.py`) : les cartes sorties depuis moins de
six mois que jouent déjà plus de 1 % des decks du commandant.

La référence est l'ensemble des decks publics du même commandant. À moins de cinq
decks, on se rabat sur la paire que complète une carte de la liste, ou sur la moitié
d'une paire trop peu jouée, et la page le dit. Sans cela, aucun taux n'est montré.
L'accueil suit la même règle (`choisir_reference`) ; la Buylist n'en reprend que le
premier repli, la paire que complète la liste (`nom_des_statistiques`).
La confiance se lit au nombre de decks : 5, 20 puis 100 (`DECKS_MIN`, `DECKS_MOYEN`,
`DECKS_BON`).

### Cartes à ajouter

Quatre composantes, chacune entre 0 et 1, classent les cartes :

| Composante | Poids | Ce qu'elle mesure |
|---|---|---|
| `popularite` | 60 % | part des decks du commandant qui jouent la carte |
| `synergie` | 25 % | cartes du deck qui lui sont liées (`card_neighbors`) |
| `specificite` | 10 % | combien de fois elle est plus jouée ici que dans les decks de ses couleurs |
| `besoin` | 5 % | un rôle qui manque nettement au deck |

Les poids vivent dans `POIDS`. **Ils ont été mesurés**, pas choisis : dix cartes
cachées à 1 200 decks publics, puis le compte de celles que rendent les 42 premières
propositions. Ces poids en retrouvent 44,4 % ; la popularité seule, 42,6 % ; la
pondération envisagée au départ (35 / 30 / 20 / 15), 32,2 %. Refaire cette mesure
avant de les changer.

- **Pertinence, disponibilité et prix restent séparés** : les deux derniers
  accompagnent la carte et servent de filtres, ils n'entrent pas dans l'ordre.
- **Aucune note n'est renvoyée** : trois mots (`strong`, `good`, `fair`) et des
  raisons écrites depuis le calcul qu'elles expliquent.
- Une donnée absente n'est pas un zéro : elle sort du calcul, et le poids des autres
  composantes augmente d'autant. Une carte que le catalogue ne connaît pas se dit « sans
  statistique ».
- **« Liée » veut dire « jouée dans le même type de decks »**, et rien de plus :
  `card_neighbors` vient d'un modèle qui rapproche les cartes aux contextes
  semblables, il ne compte pas les decks où deux cartes se trouvent ensemble.
  Aucune phrase ne dit « souvent jouée avec ».
- Une carte se propose à partir de 1 % des decks du commandant (`TAUX_MIN`). La réponse
  s'arrête aux 250 premières (`AJOUTS_MAX`), sans jamais écarter une carte
  jouée par 20 % des decks ni une carte que le joueur possède ou suppose posséder : le
  filtre « Disponibles » n'en oublie donc aucune.
- **La liste s'ouvre sur toutes les cartes**, possédées ou non, d'où que l'on vienne.
  Seule l'entrée « Améliorer avec ma collection », dans le menu d'un deck, la limite à
  « Mes cartes ». Une carte inutilisée dont on suit le lien (`card=`) passe en tête.

### Cartes à retirer

Une carte rare n'est pas une mauvaise carte. `retraits` range les cartes en deux
groupes : `candidate` (« À examiner en premier ») et `uncertain` (« À regarder de
près »). Une carte n'est `candidate` que si moins de 5 % des decks la jouent
(`TAUX_RARE`), qu'une autre raison s'y ajoute (un rôle, des terrains ou un coût en excès,
aucun lien avec le reste du deck) et que rien ne plaide pour elle : ni liens, ni combo
connu, ni thème que le deck joue vraiment, ni rôle qui lui manque. Une carte récente ne
l'est jamais. Un deck incomplet, comparé à moins de 20 autres, ou fait au moins pour
moitié de cartes rares (`PART_ATYPIQUE`) n'en reçoit aucune, sauf celle que le format
interdit. Sans decks auxquels comparer, la liste est vide.

Une carte solide n'est pas dans la liste : assez jouée ailleurs, assez liée au reste du
deck (`TENUE_SOLIDE`), ou moitié d'un combo complet. La plupart le sont. Elles sont
écartées avant tout calcul de raisons, et `cuts` ne les porte pas : il n'en reste que le
taux, dans `rates`.

Mesure de contrôle, faite en décembre 2026 : 2,5 % des cartes choisies par un joueur
sont classées « à examiner en premier », contre 54,2 % des cartes étrangères glissées
dans son deck.

### Analyse

La première vue d'« Améliorer » montre les chiffres sans les commenter : la courbe de
mana, les symboles, les sources, les terrains et le coût moyen, puis les quinze
catégories que jouent le plus les decks du commandant (`deck_categories.py`), chacune
avec le compte du deck, leur moyenne et ce qui manque. Chaque barre, chaque ligne ouvre
les cartes qu'elle compte. L'interaction (destruction ciblée, destruction de masse,
contresorts) se lit à part, quel que soit son rang : un deck qui n'en joue pas n'a pas à
la chercher. Sans decks auxquels comparer, les rôles du deck remplacent les catégories.

`diagnostic_deck.py` donne les rôles, les terrains et les sources, avec ce à quoi ils se
comparent. La moyenne des autres decks **situe**, elle ne prescrit pas : aucune phrase
ne juge le deck. Neuf rôles (`roles_deck.py`) : pioche, accélération, interaction (qui
réunit destruction ciblée, destruction de masse et contresorts), protection, tuteurs,
récupération du cimetière. Ils reposent sur des listes de tags explicites : un tag
inconnu ne donne aucun rôle. Un rôle « manque » ou est « en trop », pour les ajouts et
les retraits, à partir d'un écart-type et de deux cartes (`ECART_Z`, `ECART_CARTES`).

La moyenne d'un rôle est celle d'un deck de cent cartes, qui joue environ 64 sorts chez
huit commandants sur dix (`SORTS`). Une liste publique sur cinq dépasse les cent
cartes : sans cette mise à l'échelle, la moyenne s'écartait de 7 % de celle des listes
de cent, contre 3 % désormais. Elle réduit, mais n'agrandit jamais : les decks d'un
commandant de terrains jouent moins de 64 sorts. Une liste de moins de 95 cartes ou de
plus de 110 (`TAILLE_COMPARABLE`) se compare à proportion de ses sorts : la réponse porte
alors `scaled`, et la page le dit. Les catégories suivent la même mise à l'échelle
(`echelle`).

Les repères de terrains et de sources viennent de decks complets de tous les
commandants (`REPERES_TERRAINS`, `REPERES_SOURCES`), selon le coût moyen des sorts et la
part de la couleur : les statistiques par commandant ne comptent pas les terrains de
base. Ils ne servent que de 95 à 110 cartes, et seule une couleur nettement sous son
repère se signale.

### Bracket et combos

`deck_brackets` et `bracket_detail` (`deck_bracket.py`) sont les seuls points d'entrée
des écrans. Le bracket **estimé** est un plancher, selon les règles du 14 décembre 2026.
Il part de 2 (le 1 ne se déduit pas d'une liste), et le critère le plus exigeant l'emporte :

| Critère | Bracket 3 | Bracket 4 | Bracket 5 |
|---|---|---|---|
| Cartes « Game Changer » | 1 à 3 | 4 à 6 | 7 et plus |
| Mana rapide permanent (aussi des Game Changers) | | 1 à 3 | 4 et plus |
| Destruction massive de terrains | | | 1 et plus |
| Tours supplémentaires | | 2 et plus | |
| Combos à deux cartes détectés | | 1 et plus | s'il détruit les terrains en masse |

Le bracket **déclaré** par le joueur (`user_deck_bracket`) l'emporte à l'affichage, sans
effacer l'estimation.

`combos.py` tient une copie locale des combos à deux cartes de **Commander
Spellbook** (tables `two_card_combos` et `combo_sync`) :

```powershell
$env:PYTHONPATH = "src"     # le paquet n'est pas installé dans le venv
.venv\Scripts\python.exe -m manamind.combos           # synchronise si la source a changé
.venv\Scripts\python.exe -m manamind.combos --force   # relit tout
```

- Même geste dans l'administration : « Mettre à jour les combos à deux cartes ».
  **À lancer une fois après la première mise en ligne** ; d'ici là, la fiche d'un deck
  affiche « Analyse indisponible », jamais « aucun combo ».
- Afficher un deck n'appelle aucun service et n'envoie de liste à personne.
- **Détecté** : mène à une victoire, une boucle ou un verrou, ou détruit les terrains en
  masse, sans rien demander qu'une partie ordinaire n'apporte ; il fixe un bracket 4 au
  moins. **Possible** : demande autre chose, ou ne conclut pas ; il se signale sans relever le bracket.
- Conditions d'utilisation de la source : la citer, avec un lien, sur tout écran qui
  montre un combo, et ne pas vendre ses données.
- Limites : combos à trois cartes et combos à carte générique ne sont pas repris.

### Référentiels en mémoire

Le catalogue utile à l'analyse et les taux d'inclusion sont lus une fois au
démarrage, en tâche de fond (`recommandations.precharger`, une centaine de Mo), puis
relus sans faire attendre personne : chaque jour pour l'analyse, chaque heure pour la
recherche d'un commandant (`card_commander_matcher.py`). Une analyse prend 0,1 s au lieu
de 4,5 s, la recherche d'un commandant dans sa collection 0,1 s au lieu de 22 s.

### Moteur entraîné

`POST /api/deck/analyze`, `GET /api/deck/explanation` et `POST /api/engine/start` sont
réservés aux administrateurs, **vérifiés par le serveur**. Le moteur
(`scripts/deck_improver.py`, groupe `analyze`) se charge en tâche de fond au démarrage :
une minute environ, plus d'un gigaoctet. `GET /api/engine/status` dit s'il est prêt.
L'écran (`static/js/moteur-ia.js`), un volet sous la vue Analyse, ne paraît que pour eux ;
aucune page n'emploie `explanation` ni `start`.

### Analyse d'origine

`recommandation_populaire.py`, derrière `POST /upload-deck`, n'est plus appelée par
aucun écran. Elle est conservée, et demande une session.

---

## 6. Serveur FastAPI (`server.py`)

```powershell
.venv\Scripts\python.exe start.py
# → http://127.0.0.1:8080
```

### Routes — Pages

L'arborescence suit les objets que l'on manipule : sa collection, ses decks, sa
buylist. Chaque page est un fichier HTML servi par `routers/pages.py` (`auth.py` pour
les comptes, `server.py` pour l'accueil) avec `Cache-Control: no-cache, no-store, must-revalidate`.

| Route | Fichier servi | Rôle |
|---|---|---|
| `/` | `dashboard.html` | Accueil : la collection, les decks et la Buylist en trois cases, decks récents, ce qu'il y a à faire |
| `/collection` | `collection.html` | Collection : recherche, filtres, édition des exemplaires (`?edition=unknown` : éditions à préciser, `?game_changer=yes` : Game Changers, puis ceux que l'on n'a pas) |
| `/collection/ajout` | `collection_add.html` | Ajout par recherche illustrée (`?q=`) |
| `/collection/import` | `collection_import.html` | Import : déposer, vérifier, confirmer (`?type=deck` : vers un deck) |
| `/collection/boosters` | `collection_boosters.html` | Extensions ouvertes, cartes d'une extension (`?q=&scope=`) |
| `/collection/inutilisees` | `collection_unused.html` | Cartes qu'aucun deck ne cite (`?fit=decks` : celles qui iraient à un deck) |
| `/collection/themes`, `/collection/themes/{id}` | `collection_themes.html`, `collection_theme.html` | Collections à thème (leurs données sont réservées à l'administration) |
| `/collection/buylist` | `collection_buylist.html` | Buylist (`?vue=liste\|nouveautes\|ajoutees\|masquees&prix=&deck=&terrains=`) |
| `/collection/commandants` | `collection_commanders.html` | Trouver un commandant avec sa collection |
| `/collection/commandants/{nom}` | `collection_commander_build.html` | Ce qu'un commandant ferait de sa collection |
| `/cartes/commandant` | `card_commander.html` | Trouver un commandant pour une carte, ou par son nom |
| `/decks` | `decks.html` | Decks : liste, tri, ajout |
| `/decks/nouveau` | `deck_new.html` | Création d'un deck, ajout de cartes à un deck (`?deck=&q=&view=`) |
| `/decks/precons` | `deck_precons.html` | Préconstruits : consulter la liste, puis l'ajouter |
| `/decks/{deck_id}` | `deck_detail.html` | Fiche d'un deck : cartes, jetons, bracket, combos, manquantes |
| `/decks/deplacements` | `deck_moves.html` | Cartes mieux placées dans un autre deck |
| `/decks/commandant`, `/decks/commandant/detail` | `deck_swap.html`, `deck_swap_detail.html` | Trouver un commandant depuis un deck |
| `/analyse` | `improve.html` | Améliorer : `#analyse`, `#ajouter`, `#retirer`, `#nouveautes` (`?deck=&own=&min=&max=&role=&hide=&sort=&card=`) |
| `/profil` | `profile.html` | Profil, préférences, avis, soutien |
| `/admin` | `admin.html` | Administration : collecte à l'ouverture, `#catalogue`, `#comptes`, `#avis` |
| `/login`, `/register`, `/mot-de-passe`, `/mentions-legales` | `login.html`, `register.html`, `password.html`, `legal.html` | Comptes et pages légales |

`{autre adresse}` : un fichier de la racine s'il porte une extension admise (HTML, image…),
sinon `introuvable.html` pour un navigateur et une erreur JSON pour un script.

Hors des pages :

| Route | Rôle |
|---|---|
| `/static/…` | Styles, scripts et images, revalidés à chaque chargement (`no-cache`) |
| `/manifest.webmanifest`, `/sw.js` | Installation sur l'écran d'accueil ; servis depuis la racine, pour que le service worker couvre tout le site |
| `/health` | État de la base et du moteur IA ; 503 si la base ne répond pas. Le conteneur et la mise en ligne l'interrogent |
| `/docs`, `/redoc`, `/openapi.json` | Documentation de l'API produite par FastAPI |

#### Adresses remplacées

Elles redirigent en permanence (301), deck désigné compris.

| Ancienne adresse | Mène à |
|---|---|
| `/decks/alleger`, `/deck-trim` | `/analyse#retirer` |
| `/decks/ameliorer`, `/deck-build` | `/analyse?own=mine#ajouter` |
| `/decks/analyse`, `/analyse/poussee`, `/deck-select` | `/analyse#analyse` (`/decks/analyse?collection=1` : `/analyse?own=mine#ajouter`) |
| `/deck-edit/{deck_id}` | `/decks/{deck_id}` |
| `/results`, `/deck-config`, `/deck-edit`, `/deck-moves`, `/commander-suggest`, `/commander-swap`, `/collection-manage`, `/collection-commanders` | leur équivalent actuel (`_LEGACY_REDIRECTS`) |

### Routes — API

Près de 150 routes. Toute route qui lit ou écrit les données d'un compte vérifie la
session ; une route d'administration vérifie en plus le rôle (`require_admin`). Masquer un
lien dans la page ne protège rien. **Admin** marque ci-dessous les routes réservées à
l'administration.

#### Accueil et profil

| Méthode | Route | Description |
|---|---|---|
| GET | `/api/dashboard` | Decks récents, chiffres, étapes de l'installation, `collection_known`, `ready_decks` (ceux qui peuvent s'analyser) |
| GET | `/api/dashboard/actions` | Suggestions avec la collection, nouveautés, cartes inutilisées |
| GET | `/api/dashboard/shopping` | Nombre de cartes de la Buylist et illustration de la première ; `added` quand elle ne tient que des cartes ajoutées à la main, et `href` ouvre alors leur onglet |
| GET/PUT/DELETE | `/api/profile` | Profil (dont `onboarding_dismissed`), modification, suppression du compte |
| POST | `/api/profile/collection-checked` | Déclare la collection à jour |
| GET/PUT | `/api/profile/card-zoom` | Taille des vignettes, de 50 à 200 % par pas de 10 |
| GET/POST | `/api/profile/recent-searches` | Les cinq dernières recherches de cartes |
| POST | `/api/feedback` | Envoie un avis à l'administration (4 000 caractères au plus) |

Les nombres de l'accueil sont **ceux des pages qu'ils ouvrent** (pour « Suggestions avec
votre collection », celui des cartes disponibles de la liste ouverte) : `accueil.py` appelle
les mêmes fonctions qu'elles. Seuils : une carte libre compte comme amélioration à
partir de 20 % des decks du commandant, une carte inutilisée comme utile à partir de 10 %.

La Buylist se recalcule à chaque ouverture de l'accueil. Seul le classement de
chaque commandant reste en mémoire (`buylist._classement`), sous la date de ses
statistiques : une collecte qui les change le périme.

#### Collection et cartes

| Méthode | Route | Description |
|---|---|---|
| GET/DELETE | `/api/v2/collection` | Exemplaires paginés et filtrés ; avec `game_changer=yes`, la première page donne aussi dans `missing` les Game Changers que l'on n'a pas. Vider la collection |
| GET | `/api/v2/collection/facets` | Valeurs de filtres avec effectifs |
| GET | `/api/v2/collection/unused` | Cartes qu'aucun deck ne cite, la part des decks qui les jouent, et le deck que chacune pourrait rejoindre |
| GET | `/api/v2/collection/dormant` | Rares et mythiques qu'aucun deck ne cite, les plus chères d'abord |
| POST | `/api/v2/collection/items` | Ajout d'un exemplaire ou d'un lot (`entries`) |
| PATCH/DELETE | `/api/v2/collection/items/{id}` | Modification, suppression d'un exemplaire ; quantité de 0 à 9 999, un rangement ou une note envoyés vides s'effacent. Devenu pareil à une autre ligne, il la rejoint sans rien lui effacer |
| POST | `/api/v2/collection/items/{id}/printing` | Édition possédée d'un exemplaire ; `quantity` n'en change qu'une partie, et la ligne se scinde |
| POST | `/api/v2/collection/adjust` | Un exemplaire de plus ou de moins, par nom (boutons + et −) ; `line`, la ligne touchée au geste précédent, est reprise d'abord, une ligne annotée en dernier |
| GET | `/api/v2/cards/suggest?q=` | Complétion : tolère accents, apostrophes, ligatures, noms français |
| POST | `/api/v2/cards/resolve` | Résout un lot de noms : image, prix, possession, statut |
| GET | `/api/v2/cards/{nom}/detail` | Fiche d'une carte ; `can_lead` : peut mener un deck ; `buylist` : les decks pour lesquels elle a été ajoutée à la Buylist, `null` si elle n'y est pas |
| POST/DELETE | `/api/v2/cards/{nom}/printing` | Édition à montrer là où l'on n'a pas d'exemplaire identifié ; DELETE revient au choix par défaut |
| GET | `/api/v2/sets`, `/api/v2/sets/{code}/cards` | Extensions, et leurs cartes avec disponibilité |
| GET/POST | `/api/opened-sets` | Extensions que l'utilisateur dit avoir ouvertes |

#### Collections à thème (Admin)

| Méthode | Route | Description |
|---|---|---|
| GET/POST | `/api/v2/themes` | Collections avec progression et valeur ; création, refusée si les critères sont trop larges |
| GET | `/api/v2/themes/functions` | Les 400 fonctions de cartes les plus courantes, pour aider la saisie |
| POST | `/api/v2/themes/preview` | Chiffres et douze cartes d'exemple pour des critères, sans rien enregistrer |
| GET/PUT/DELETE | `/api/v2/themes/{id}` | Critères et éditions groupées par carte ; modification ; suppression |
| POST | `/api/v2/themes/{id}/duplicate` | Copie une collection |
| POST | `/api/v2/themes/{id}/editions` | Déclare une édition possédée ou non, dans cette collection seulement |
| POST/DELETE | `/api/v2/themes/{id}/complete/{card_id}` | Déclare toutes les éditions d'une carte possédées, ou revient dessus |
| POST | `/api/v2/themes/{id}/buylist` | Ajoute à la Buylist les cartes nommées (`names`), ou toutes celles à qui il manque une édition |

#### Import

| Méthode | Route | Description |
|---|---|---|
| POST | `/api/import/parse` | Lit une liste collée (`{ text }`, 2 Mo au plus) |
| POST | `/api/import/upload` | Lit un fichier déposé (5 Mo au plus) |
| POST | `/api/import/resolve` | Reconnaît les cartes et dresse le bilan (`deck.review`) |
| POST | `/api/import/confirm` | Écrit dans la collection, dans un nouveau deck, ou les deux |

Rien n'est écrit avant `/confirm`, qui rend les nombres **réellement** écrits. La page
tire une clé par liste (`import_key`) : un second envoi avec la même clé ne réécrit
rien et rend la première réponse. La même liste sous une autre clé, dans les 24 heures, répond
`{ "ok": false, "duplicate": … }` tant que `allow_duplicate` n'est pas posé. Elle se
reconnaît à son `fingerprint`, l'empreinte de la liste telle que déposée, rendue par
`/parse` et `/upload` : une ligne corrigée entre-temps n'en fait pas une autre. La réserve
importée après son deck n'est pas un doublon ; le deck et sa réserve, après le deck seul,
en sont un. Les reçus (`user_import_receipts`) sont purgés après 30 jours ; ce n'est pas un
historique.

Un fichier JSON se lit par ses clés, sans souci de capitales ni de tirets : `cards`,
`mainboard` ou `mainBoard`, `set_code` ou `setCode`. Le commandant donné à part et répété
dans la liste ne compte qu'une fois ; sa ligne la plus détaillée reste.

La reconnaissance part d'un bloc (`deck_import/catalogue.py`) : nom anglais, puis nom
imprimé dans l'une des onze langues du catalogue. Un gros import recompte ensuite les
statistiques PostgreSQL de deux colonnes : sans cela, les requêtes qui suivent
choisissaient un mauvais plan.

#### Decks et analyse

| Méthode | Route | Description |
|---|---|---|
| GET/POST | `/api/v2/decks` | Decks avec illustration, valeur, bracket ; création |
| GET | `/api/v2/decks/cards-index` | Noms des cartes de chaque deck, pour chercher un deck par son contenu |
| POST | `/api/v2/decks/last` | Retient le dernier deck choisi : les écrans d'analyse s'ouvrent dessus |
| GET | `/api/v2/decks/{id}` | Cartes d'un deck, disponibilité, bracket détaillé, combos |
| GET | `/api/v2/decks/{id}/recommendations` | Rôles, terrains et sources, ajouts, retraits (section 5) |
| GET | `/api/v2/decks/{id}/categories` | Les quinze catégories les plus jouées, et leurs cartes |
| GET | `/api/v2/decks/{id}/missing` | Cartes manquantes et coût : `card_name`, `quantity`, `unit_price`, `total_eur` |
| POST | `/api/v2/decks/{id}/bracket` | Bracket déclaré, de 1 à 5 ; `null` revient au bracket calculé |
| POST | `/api/v2/decks/{id}/commander` | Remplace le commandant, en ajoute un second ou en retire un (`mode=replace\|add\|remove`) |
| POST | `/api/v2/decks/{id}/lead` | Celui des deux commandants qui illustre le deck |
| GET/POST | `/api/v2/decks/{id}/tokens` | Jetons que le deck met en jeu, mis de côté ou manquants ; en met un de côté |
| DELETE | `/api/v2/decks/{id}/tokens/{clé}` | Retire un jeton mis de côté |
| GET | `/api/v2/game-changers?identity=&commander=` | Game Changers jouables dans ces couleurs, les plus joués avec le commandant d'abord |
| POST | `/api/deck-card/add`, `/api/deck-card/remove` | Ajoute ou retire une carte **du deck** ; le dernier exemplaire du commandant ne se retire pas (400) |
| DELETE | `/api/moxfield-decks/{id}` | Supprime un deck ; la collection n'est pas touchée |
| GET | `/api/deck-txt/{id}` | Liste du deck en texte, pour la copier ou l'exporter |
| POST | `/api/deck-rename/{id}` | Renomme un deck |
| GET | `/api/deck-moves` | Cartes mieux placées dans un autre deck ; propose, ne déplace rien (`stats.dismissed` : propositions écartées) ; un commandant à moins de cinq decks publics n'y sert pas de repère |
| GET/POST | `/api/v2/hidden-moves` | Déplacements écartés ; en écarte un, qui ne sera plus proposé |
| DELETE | `/api/v2/hidden-moves/{id}` | Remet un déplacement dans les propositions |
| GET | `/api/precons`, POST `/api/precons/{id}/add` | Préconstruits ; en fait un deck du compte, et ajoute ses cartes à la collection si `add_to_collection` |
| GET | `/api/v2/stats/mana-curve?commander=` | Courbe et coût moyens des decks publics d'un commandant |
| GET | `/api/commander-new-cards?commander=` | Cartes de moins de six mois jouées par plus de 1 % des decks du commandant |
| GET | `/api/collection-suggest?commander=&top=` | Cartes disponibles de la collection les plus jouées avec ce commandant, pour composer un deck |
| GET | `/api/engine/status` | Le moteur IA est-il chargé, ou son chargement a-t-il échoué |
| POST | `/api/deck/analyze` | **Admin.** Analyse d'une liste par le moteur IA : score, ajouts, retraits, remplacements |

#### Trouver un commandant

| Méthode | Route | Description |
|---|---|---|
| GET | `/api/collection-commanders` | Commandants que sa collection permet de jouer |
| GET | `/api/v2/commander-build/{nom}?deck=` | Cartes disponibles, employées ailleurs, manquantes ; `deck` écarte celles que ce deck contient déjà |
| GET | `/api/commander-suggest?card=&mode=mine\|all` | Commandants qui jouent une carte |
| GET | `/api/commander-search?q=` | Commandants par leur nom, anglais ou français, sans souci d'accents ni d'apostrophes |
| GET | `/api/commander-swap?deck=&sort=&max_colors=&candidate=` | Autres commandants pour un deck ; `candidate` en détaille un |

« À acheter » compte ce dont aucun exemplaire n'est libre, comme la Buylist : une carte
seulement supposée n'est pas déduite.

#### Buylist

| Méthode | Route | Description |
|---|---|---|
| GET | `/api/v2/buylist?top=` | Cartes à acheter, les plus jouées d'abord (100 par défaut, 200 au plus), et toutes celles ajoutées à la main |
| GET | `/api/v2/buylist/new` | Cartes de moins de six mois jouées par au moins 7 % des decks d'un de ses commandants |
| GET/PUT | `/api/v2/buylist/decks` | Decks, retenus ou écartés de l'analyse ; `excluded` donne la liste complète des écartés |
| GET/POST/DELETE | `/api/v2/buylist/hidden` | Cartes masquées ; en masque une pour les decks indiqués ; la remet pour tous |
| GET/POST/DELETE | `/api/v2/buylist/pinned` | Cartes ajoutées à la main et leurs decks ; ajout et retrait, pour un deck (`deck_id`) ou pour tous |

Une seule lecture de `/api/v2/buylist`
sert deux onglets : « Ma liste » montre les suggestions, « Ajoutées manuellement » les
cartes marquées `pinned`, et aucune ne paraît dans les deux. Une carte ajoutée nomme les
decks pour lesquels elle l'a été, même si l'analyse ne la leur propose pas, et compte un
exemplaire par deck qui l'attend.

La fiche d'une carte, la même sur tous les écrans, l'ajoute ou la retire, comme le menu des
vignettes dans Améliorer et parmi les Game Changers d'un deck, et le bouton des collections
à thème. `MM.toggleBuylist` fait l'appel et l'annonce, puis émet `mm:buylist-change` : un
écran qui montre la Buylist l'écoute. Depuis un deck, ou une carte proposée pour un deck
(option `deck` d'une vignette), le geste ne vaut que pour lui ; ailleurs, ou pour une carte
ajoutée sans deck (`decks` vide), il vaut pour tous. Un deck supprimé n'attend plus rien :
une carte ajoutée pour lui seul vaut alors pour tous.

Le total de « Ma liste » compte ses 100 premières cartes, à l'édition la moins chère ;
une carte sans prix n'y entre pas, et la page le dit. `decks_unknown` compte les decks
dont aucun autre deck du commandant n'est connu : la page ne prétend pas que rien ne
leur manque.

**Les statistiques écrivent mal près de quatre cents noms** (« Atraxa, Praetors'Voice »,
« Dusk //Dawn »). `card_commander_matcher.Referentiel.corrections` rend celui du catalogue,
à employer dès qu'on compare ces noms à un deck ou à une collection : sans cela, une
carte déjà dans le deck revenait à acheter. De même, `commanders.commander_spellings`
donne les noms sous lesquels un commandant peut y être rangé : « Minsc & Boo, Timeless
Heroes », une seule carte, y est devenue « Boo, Timeless Heroes & Minsc ». À l'inverse,
`commanders.commander_names` rend les cartes que nomme un deck, une fois recollés les noms
qui portent un « & » ; `_LEAD_SQL` suit la même règle dans les requêtes.

#### Administration

Toutes ces routes sont réservées au rôle `admin`.

| Méthode | Route | Description |
|---|---|---|
| GET | `/api/admin/stats` | Decks collectés, commandants couverts, date du dernier entraînement ; gardés en mémoire |
| POST | `/api/admin/stats/refresh` | Recalcule ces chiffres |
| GET | `/api/admin/commanders` | Commandants suivis : rang, decks en base, dernière collecte |
| POST | `/api/admin/commanders/sync` | Inscrit les commandants découverts dans les decks collectés |
| POST | `/api/admin/scrape/recent` | Collecte les decks publics récents |
| POST | `/api/admin/scrape/stale` | Collecte une série de commandants : les plus anciennement traités, ou ceux qui ont le moins de decks (`mode=min_decks`) |
| POST | `/api/admin/scrape/commander?name=` | Collecte un commandant nommé, même inconnu de la table |
| GET | `/api/admin/scrape/status/{job_id}` | Avancement et journal d'une tâche, collecte ou réentraînement |
| POST | `/api/admin/scrape/stop/{job_id}` | Demande l'arrêt propre d'une collecte |
| GET | `/api/admin/scrape/timing` | Durées moyennes, qui servent à annoncer celle d'un lancement |
| POST | `/api/admin/scrape/timing/reset?mode=` | Oublie la durée moyenne d'un mode |
| POST | `/api/admin/ml/retrain` | Enchaîne les étapes demandées (`steps`) : `stats`, `tfidf`, `models`, `reload`, `publish` ; toutes par défaut |
| GET | `/api/admin/catalogue` | Contenu du catalogue, actions possibles sur cette machine, tâche en cours |
| POST | `/api/admin/catalogue/run` | Lance une action : `pull` (catalogue partagé), `tokens` (jetons), `import` (import complet), `precons` (préconstruits) ou `combos` |
| GET | `/api/admin/catalogue/job` | Avancement de la tâche en cours ou de la dernière |
| POST | `/api/admin/catalogue/stop` | Interrompt la tâche en cours |
| GET | `/api/admin/users` | Comptes, avec leurs nombres de cartes et de decks |
| PATCH/DELETE | `/api/admin/users/{id}` | Rôle et activation ; suppression, adresse e-mail répétée. Le dernier administrateur actif est protégé |
| POST | `/api/admin/users/{id}/password` | Tire un nouveau mot de passe, montré une seule fois |
| GET/POST | `/api/admin/invitations` | Les cinquante dernières ; crée un lien valable sept jours, pour un seul compte |
| DELETE | `/api/admin/invitations/{token}` | Révoque une invitation qui n'a pas servi |
| GET | `/api/admin/feedback` | Avis reçus, les non traités d'abord |
| POST | `/api/admin/feedback/{id}/handled` | Marque un avis comme traité, ou le remet en attente |
| DELETE | `/api/admin/feedback/{id}` | Supprime un avis |

La collecte et le réentraînement ne tournent que sur le poste de travail : en ligne,
ils répondent 503. Leurs tâches vivent en mémoire, un redémarrage les oublie. Une action du
catalogue à laquelle il manque un outil répond 503 avec le motif ; une seule tourne à la
fois (409).

#### Comptes et connexion

| Méthode | Route | Description |
|---|---|---|
| GET | `/auth/options` | Ce que les pages publiques doivent savoir : inscriptions ouvertes, envoi d'e-mails, adresse de contact |
| POST | `/auth/register` | Inscription, par invitation (`token`) ou libre si elle est ouverte ; ouvre la session |
| POST | `/auth/login`, `/auth/logout` | Ouvre et ferme la session (cookie `HttpOnly`) |
| GET | `/auth/me` | Le compte connecté, ou `authenticated: false` |
| POST | `/auth/password/forgot` | Envoie un lien de réinitialisation ; 503 si l'envoi d'e-mails n'est pas réglé |
| POST | `/auth/password/reset` | Nouveau mot de passe, avec le lien reçu (une heure, un seul usage) ; ouvre la session |

L'adresse de retour (`?next=`) n'accepte qu'un chemin du site. Une demande de nouveau mot de
passe répond la même chose que l'adresse soit connue ou non, et l'e-mail part après la
réponse.

#### Routes sans appelant

Aucun écran ne les appelle plus ; ne rien bâtir dessus.

| Méthode | Route | Description |
|---|---|---|
| GET/DELETE | `/api/collection` | Ancienne liste de la collection ; la vide. Remplacée par `/api/v2/collection` |
| PATCH/DELETE | `/api/collection/{nom}` | Quantité ou suppression d'une carte, par nom |
| GET | `/api/cards/search`, `/api/cards/autocomplete` | Cartes par nom ; remplacées par `/api/v2/cards/suggest` |
| GET | `/api/cards/image`, `/api/cards/price` | Image, demandée à Scryfall puis à la base ; prix, lu dans une table vide en production |
| GET | `/api/v2/cards/{nom}/printings` | Éditions d'une carte ; `/detail` les donne déjà |
| GET | `/api/card-inclusion` | Part des decks d'un commandant qui jouent une carte |
| POST | `/api/deck-freq` | La même part, pour une liste de cartes |
| GET | `/api/my-decks`, `/api/moxfield-decks`, `/api/deck-detail/{id}` | Anciennes listes de decks et ancien contenu d'un deck |
| GET | `/api/deck-composition`, `/api/deck-baseland-counts` | Types de cartes d'un deck et leur moyenne ; ses terrains de base |
| GET | `/api/deck-trim?deck=` | Cartes à retirer, sous l'ancien format |
| POST | `/upload-deck` | Analyse par popularité d'un fichier `.txt` de 500 Ko au plus |
| POST | `/api/engine/start` | **Admin.** Charge le moteur IA |
| GET | `/api/deck/explanation` | **Admin.** Pourquoi le moteur IA recommande une carte |

### Erreurs

`routers/erreurs.py` : les erreurs HTTP (401, 403, 404, 405…), une demande invalide (422),
trop de tentatives (429) et une panne (500) répondent en français, au même format
(`{ "error": … }`). Un navigateur qui demande une page inconnue reçoit `introuvable.html`.

### Migrations au démarrage

`server.py` lance `alembic upgrade head` à chaque démarrage, y compris par `start.py`. Une
migration qui échoue ou dépasse deux minutes empêche le démarrage. Une base qui porte une révision
inconnue du code l'empêche aussi : revenir à une version antérieure du code demande
d'abord un `alembic downgrade`.

---

## 7. Decks et origine Moxfield

Les decks d'un compte vivent en base : `user_moxfield_decks` (un deck par ligne) et
`user_deck_cards` (ses cartes). Leur nom vient des débuts du projet, quand les listes
arrivaient de Moxfield : **tout deck y est rangé**, qu'il soit importé, créé à la main
ou tiré d'un préconstruit. `src/manamind/user_decks.py` crée les decks et écrit leur
liste ; renommer un deck (`routers/decks.py`), désigner ses commandants ou ses jetons
(`routers/decks_v2.py`) se fait dans la route.

- Une liste s'importe par fichier ou par copier-coller (section 6, « Import »).
  L'application n'interroge pas Moxfield pour les decks d'un utilisateur.
- Un deck peut n'avoir **aucun commandant** : l'import qui n'en reconnaît pas écrit
  « Unknown » dans `commander` ; `NULL` se lit de même
  (`MM.commanderMissing`). Il accepte des cartes, mais n'est comparé à aucun autre.
- Deux commandants s'écrivent dans la même colonne, séparés par « & »
  (`src/manamind/commanders.py`).
- `src/manamind/moxfield_scraper/` collecte, depuis l'administration, les decks publics
  dont sortent les statistiques. Le serveur en ligne ne collecte rien : la route y répond 503.
- `src/manamind/moxfield_client.py` (fichiers JSON et `.txt` d'avant les comptes) n'est
  plus importé par l'application.

---

## 7b. Interface

### Socle partagé

| Fichier | Rôle |
|---|---|
| `static/css/tokens.css` | Jetons de design : couleurs, typographie, espacements, rayons |
| `static/css/app.css` | Composants : coquille de navigation, vignettes, panneaux, modales |
| `static/js/mm.js` | Client API, session, navigation, disponibilité, vignettes, filtres, fenêtres |
| `static/js/analyse.js` | L'analyse d'un deck, première vue de « Améliorer » |
| `static/js/moteur-ia.js` | L'analyse par le modèle entraîné, réservée aux administrateurs |
| `static/js/commandants.js` | Les trois façons de trouver un commandant |
| `static/js/themes.js` | L'éditeur de critères des collections à thème |
| `static/js/compte.js`, `static/css/compte.css` | Connexion, inscription, mot de passe : pages hors de la coquille |
| `static/js/sw.js` | Service worker : réseau d’abord, toujours ; le cache ne sert que hors ligne. Changer `VERSION` quand un fichier du socle disparaît |

`MM.boot({ title, nav, section, sub, back, actions })` construit la coquille autour de `#page`. Toute page nouvelle se réduit à un `#page` et un appel à `MM.boot`.

### Navigation

Cinq destinations (Accueil, Ma collection, Mes decks, Améliorer, Buylist), puis une rubrique « Découvrir ». Le menu se décrit une fois dans `mm.js` : `NAV_GROUPS` pour la barre latérale, `SECTIONS` pour les vues d'une rubrique (affichées en tête de page), `TABS` pour la barre du bas du téléphone.

| Rubrique | Vues |
|---|---|
| Ma collection | Consulter, Ajouter des cartes, Importer, Collections à thème (administrateurs) |
| Mes decks | Consulter, Créer, Importer, Decks préconstruits |
| Améliorer un deck | Analyse, Cartes à ajouter, Cartes à retirer, Nouveautés, Optimiser entre mes decks |
| Trouver un commandant | Pour une carte, Avec ma collection, Pour remplacer un commandant |

- `nav` désigne l'entrée active, `sub` la vue ; `section` ne se donne que si la page montre les vues d'une autre rubrique que la sienne.
- Une entrée `admin: true` ne s'affiche qu'à un administrateur. **La route vérifie elle-même le rôle** : masquer un lien ne protège rien.
- Le profil porte ce qui n'est pas une destination : avis, soutien, extensions ouvertes, données. Au téléphone, il s'ouvre depuis l'en-tête. Les mentions légales sont au pied du menu.
- Toute adresse remplacée garde une redirection dans `routers/pages.py`. `tests/test_navigation.py` relève les adresses écrites dans le front et échoue sur un lien mort, un appel sans route ou une clé de menu inconnue.

### Vignettes

`MM.cardTile(item, { variant, … })` dessine toute carte que l'on peut régler, acheter ou explorer. Les collections à thème et le choix d'une édition ont leur propre vignette, sur les mêmes classes et `MM.img.frame`. La variante dit à quoi sert l'écran :

| `variant` | Écrans | Ce qu'elle montre d'abord | Ce que règlent + et − |
|---|---|---|---|
| `collection` | collection, ajout, carte dont on cherche le commandant | édition, prix | **Ma collection** |
| `deck` | fiche d'un deck, fenêtre d'ajout d'une carte | quantité dans le deck, ce qui lui manque | **Ce deck** |
| `analysis` | améliorer, création d'un deck, déplacements, changement de commandant | popularité, motif principal | une action d'abord, « Ajouter au deck » ou « Retirer du deck » ; + et − (**Ce deck**) au-delà d'un exemplaire |
| `buy` | Buylist, cartes « À acheter » | prix, commandants concernés dans la Buylist | rien : « Acheter » |
| `discover` | accueil, commandants, cartes inutilisées | popularité | rien : « Trouver un commandant », ou « Voir le deck » |

- **Une action dominante par vignette** ; les autres dans le menu « … » (feuille au téléphone).
- **Rien n'est écrit sous une carte que l'on a**, libre ou déjà utilisée : son statut allongeait chaque vignette. L'illustration ne signale que ce qui demande l'attention : « À vérifier » partout, « Non possédée » ou « 1 possédée sur 2 » là où l'on compose un deck (variantes `deck` et `analysis`), sauf `gap: false` quand l'écran le dit déjà. Les filtres et la fiche d'une carte gardent tout le reste.
- **Un Game Changer porte une pastille « GC »**, au coin de l'illustration, sous le bandeau du nom. `MM.img.frame` la pose dès que la carte a `game_changer` : toute route qui rend des cartes à dessiner donne ce champ. Quand l'image est trop petite (vue en liste de la collection, suggestions de saisie, « Cette session », lignes d'un import, deck en création, combos, remplacements du moteur), elle suit le nom, par `MM.gameChanger`. Seul le choix d'une édition s'en passe : la carte y est déjà nommée au-dessus.
- Le réglage nomme toujours sa destination, à l'écran et pour les lecteurs d'écran (« Ajouter un exemplaire de Sol Ring à ma collection »).
- Une seule écoute, dans le socle, fait l'appel, met à jour toutes les vignettes de la carte et émet `mm:card-change`. Une page n'applique jamais elle-même la différence. Un ajout à la Buylist passe de même par `MM.toggleBuylist`, qui émet `mm:buylist-change`.
- Sur une page qui propose des cartes pour plusieurs decks (accueil, nouveautés, cartes inutilisées), l'option `deck` dit pour lequel : la fiche s'ouvre pour lui.
- `MM.cardTile` lève une erreur si la variante manque : une vignette sans variante perdrait ses boutons en silence.
- Le réglage « Zoom » (`MM.cardZoom`, de 50 à 200 %) change la taille de toutes les vignettes ; le profil le retient.

### Disponibilité

Le statut d'une carte se décide **une seule fois**, dans `src/manamind/disponibilite.py` :

| Statut | Affichage | Règle |
|---|---|---|
| `free` | Disponible | possédée, et un exemplaire au moins n'est cité par aucun deck |
| `taken` | Déjà utilisée | possédée, mais les decks citent tous les exemplaires |
| `assumed` | À vérifier | non enregistrée, commune ou peu commune d'une extension ouverte |
| `missing` | Non possédée | aucun exemplaire |
| `unknown` | Collection non renseignée | collection vide : on ne sait rien, et on ne l'affirme pas |

Une carte citée par un deck en engage autant d'exemplaires que sa liste en compte. S'y ajoutent « Dans ce deck » et « Édition à préciser », qui complètent un statut sans le remplacer. Pour une carte du deck affiché, les mots se règlent sur lui : « Possédée », « Déjà utilisée ailleurs » ou « 1 possédée sur 2 ». Côté serveur, `Inventaire.charger(session, user_id)` lit la collection, les decks et les extensions ouvertes en trois requêtes ; `completer(cartes)` pose les champs `owned, used, free, opened, unknown_printing, deck_count, status`. Côté page, `MM.availability` leur donne leurs mots, leur pictogramme et leur couleur. Une carte supposée n'est **jamais** présentée comme possédée.

Un nom de carte recto verso s'écrit de trois façons : « A // B » dans le catalogue, « A » dans les statistiques et beaucoup de listes, « A / B » dans certains exports. `cle` (Python) et `cle_sql` (SQL) les ramènent à la face avant, `nom_sql` au nom entier du catalogue. Comparer deux `mm_normalize_name()` ne suffit pas : une carte notée « A / B » passait pour inconnue.

### Filtres

`MM.filters({ panel, trigger, recap, list, fold, active, reset, count, unit })` : panneau en place sur ordinateur, que le bouton « Filtres » replie avec `fold`, feuille inférieure au téléphone, avec le nombre de filtres actifs, leur rappel en pastilles que l'on retire une à une, « Réinitialiser » et « Afficher N cartes » dans la feuille, « Tout effacer » dans le rappel. Le rappel se place après le panneau : au-dessus, il repoussait les réglages sous la souris. `MM.urlState` écrit les filtres dans l'adresse ; `MM.place` retrouve la liste et la position par « Précédent ».

### Accessibilité

Cible : WCAG 2.2 AA, sans conformité revendiquée. Ce que le socle garantit, et que les pages n'ont pas à refaire :

- fenêtres : focus enfermé et rendu au bouton d'origine, page inerte derrière, Échap ferme une couche à la fois ;
- `MM.announce(texte, { urgent })` et `MM.toast` : annonces sans déplacement du focus ; une erreur reste affichée ;
- `MM.keepFocus(dessiner)` : redessiner une liste sans renvoyer le clavier en haut de page ;
- double appui : le second temps est ignoré s'il tombe sur autre chose que le premier (page qui vient de s'ouvrir, ligne remontée à la place d'une autre) ;
- cibles de 44 px au doigt, contours de champ à 3:1 (`--line-control`), `prefers-reduced-motion` ;
- la couleur ne porte jamais le sens seule : pictogramme et mot l'accompagnent (`MM.fmt.color` nomme une couleur de mana).

`tests/test_accessibilite.py` calcule les contrastes des jetons et relit les pages. Il ne remplace ni un lecteur d'écran, ni un vrai téléphone.

### Parcours

- **Première visite** : trois entrées (« J'ai déjà des decks », « J'ai une collection », « Je cherche une idée »), chacune avec ses étapes, qui se passent et se reprennent. Tant que la collection est vide, l'application dit « Collection non renseignée » et n'affirme jamais qu'une carte manque.
- **Accueil** : la collection, les decks et la Buylist en trois cases, « Decks récents », « Premiers pas » tant qu'il en reste, « Suggestions avec votre collection », « Cartes inutilisées à rejouer », « Nouvelles cartes qui renforceraient vos decks », et « Decks par bracket ». Chaque nombre est celui de la page qu'il ouvre ; une section vide disparaît. Tant qu'il manque des cartes ou des decks, une invitation tient la place des trois cases.
- **Ma collection** : sous le nombre d'exemplaires, celui des éditions à préciser ouvre leur liste ; à partir de trente jours sans ajout, un rappel propose d'ajouter des cartes ou de confirmer qu'elle est à jour. Parmi les filtres, « Game Changers » ne garde que les cartes à pastille « GC » ; sous la dernière, ceux que l'on n'a pas se montrent grisés, et leur « + » les ajoute. Les autres filtres, la recherche et le tri valent pour les deux ; une finition, « À préciser », « Disponible » ou « Déjà utilisée » ne décrivent que ce que l'on a.
- **Améliorer** : une carte à la fois, jamais d'échange automatique ni de validation en lot.
- **Buylist** : « Ma liste » (ce qui manque aux decks), « Nouveautés », « Ajoutées manuellement ». On y choisit les decks analysés ; la liste s'exporte en texte.
- **Terminer le deck** (`/decks/nouveau?deck=`) : le deck existe dès que son commandant est choisi. Quatre listes : « Vos cartes » (un exemplaire est libre), « À vérifier » (supposées par une extension ouverte), « Dans vos decks », « À acheter ». Une carte déjà dans le deck n'est dans aucune. Collection vide : « À acheter » devient « Ses cartes les plus jouées ».
- **Fiche d'un deck** : le bracket, les combos détectés, la liste des cartes et les jetons qu'elles mettent en jeu. Les jetons vivent dans `user_deck_tokens` et n'entrent ni dans le compte de cartes, ni dans la courbe, ni dans la valeur.

### Direction artistique

Interface sombre où l'illustration des cartes porte la couleur ; le chrome reste neutre. Typographie Marcellus (titres) et Inter (données). Les visuels d'ambiance utilisent le cadrage `art_crop` de Scryfall, que donne `MM.scryfallArt(id)` pour une impression, ou `MM.img.art(carte)` d'après l'URL de son image.

---

## 8. Dataset de decklists

### Structure

Les decks publics vivent en base, sur le poste de travail, dans `deck_cards` : une
ligne par carte et par deck. Le collecteur Moxfield
([`src/manamind/moxfield_scraper/README.md`](../src/manamind/moxfield_scraper/README.md))
y écrit directement, sans fichier intermédiaire.

- **Volume** (décembre 2026) : environ 860 000 decks, 3 200 commandants et paires,
  66 millions de lignes
- **Plafond** : après une collecte lancée depuis l'administration, seuls les 1 000 decks
  les plus récemment modifiés de chaque commandant restent

`deck_cards` est vide en production : le site en ligne n'en reçoit que les statistiques.

### Commandants disponibles

`commanders` (environ 1 750 lignes) liste ceux que la collecte suit : rang, couleurs,
date de dernière collecte, nombre de decks enregistrés ce jour-là. `deck_cards` en connaît
davantage, car les decks récents apportent des commandants non suivis ; le bouton de
synchronisation de l'administration (`POST /api/admin/commanders/sync`) les inscrit.

L'administration compte un commandant comme couvert à partir de 100 decks : environ 1 700
le sont.

### Normalisation des commandants

Un commandant s'écrit de la même façon dans toutes les tables ; le collecteur y veille
(`normalize_commander_sep`, dans `parser.py`) :

- deux partenaires : `A & B`, noms triés par ordre alphabétique ;
- carte recto-verso : `Face avant // Face arrière`.

`scripts/normalize_commander_names.py` réconcilie les tables si elles divergent (simulation
sans `--yes`).

Ajout d'un commandant : dans Administration, « Collecter par commandant », saisir son nom.
La collecte l'inscrit dans `commanders` et calcule ses taux d'inclusion.

### Format decklist utilisateur (texte)

```
1 Elvish Mystic
1 Llanowar Elves
...

1 Lathril, Blade of the Elves
```

Règles : quantité + espace + nom. Sans titre de section, une ou deux cartes isolées dans le
dernier bloc sont lues comme commandants, si elles peuvent l'être.

---

## 9. Scripts de statistiques

Ils tournent sur le poste de travail et écrivent dans sa base.

### `mox_to_stats.py` — stats brutes

Calcule les statistiques d'inclusion depuis `deck_cards`, commandant par commandant.

```powershell
.venv\Scripts\python.exe scripts/mox_to_stats.py                              # tout recalculer (~20 min)
.venv\Scripts\python.exe scripts/mox_to_stats.py --commander "The Ur-Dragon"  # un seul commandant
.venv\Scripts\python.exe scripts/mox_to_stats.py --global-only                # statistiques globales seulement
```

| Table | Contenu | Lignes (décembre 2026) |
|---|---|---|
| `deck_stat_commander` | Taux d'inclusion de chaque carte, par commandant | 5,8 millions |
| `deck_stat_commander_curve` | Courbe et coût de mana moyens, par commandant | 3 200 |
| `deck_stat_global` | Fréquence et IDF de chaque carte, tous commandants confondus | 36 000 |

- Un deck proche d'un préconstruit de son commandant pèse moins dans le taux d'inclusion :
  poids plein jusqu'à 30 % de cartes communes, un dixième à partir de 70 % (`precons.py`).
- Le calcul complet retire les commandants qui n'ont plus de deck. Si `deck_cards` est vide,
  il s'arrête sans rien toucher.
- `--commander` ne recalcule pas `deck_stat_global`.

### `compute_commander_tfidf.py` — profils TF-IDF

Remplit les colonnes `idf`, `tfidf` et `tfidf_norm` de `deck_stat_commander`. À lancer après
`mox_to_stats.py`, même pour un seul commandant : celui-ci réécrit ses lignes sans TF-IDF, et
le moteur d'analyse ignore les lignes qui n'en ont pas.

```powershell
.venv\Scripts\python.exe scripts/compute_commander_tfidf.py
.venv\Scripts\python.exe scripts/compute_commander_tfidf.py --no-csv   # base seulement
```

**Formules :**
- `TF(card, commander) = inclusion_rate / 100`
- `IDF(card) = ln(nb_commandants / nb_commandants_jouant_la_carte)`
- `TF-IDF = TF × IDF`
- `TF-IDF normalisé = TF-IDF / max(TF-IDF du commandant)` → score entre 0 et 1

Sans `--no-csv`, il écrit aussi `data/stats/commander_tfidf.csv` (plus de 400 Mo), que lit
encore `cluster_cards.py`.

**Exemple — Galadriel, Light of Valinor (top 5, décembre 2026) :**

| Carte | Inclusion | IDF | TF-IDF | Norm |
|---|---|---|---|---|
| Galadhrim Brigade | 40,4 % | 3,21 | 1,297 | 1,00 |
| Elrond, Master of Healing | 33,2 % | 3,79 | 1,259 | 0,97 |
| Elvish Warmaster | 45,5 % | 2,73 | 1,241 | 0,96 |
| Arwen, Weaver of Hope | 57,3 % | 2,01 | 1,154 | 0,89 |
| Rejuvenating Springs | 57,3 % | 1,95 | 1,118 | 0,86 |

> Sol Ring et les autres staples universels ont un IDF très faible → descendent dans le classement malgré un inclusion_rate élevé.

---

## 10. Card2Vec et le réentraînement

`scripts/retrain_models.py` entraîne un modèle Word2Vec sur les decks de `deck_cards` : chaque
deck = une phrase, chaque carte = un mot. Il en tire les voisins, les vecteurs des commandants,
les familles de cartes et le modèle XGBoost qui prédit le taux d'inclusion.

### Hyperparamètres

| Paramètre | Valeur | Raison |
|---|---|---|
| `vector_size` | 128 | Compromis expressivité / taille |
| `window` | 100 | Couvre le deck entier ; les cartes sont mélangées, leur ordre en base n'a pas de sens |
| `min_count` | 5 | Ignorer les cartes vues moins de 5 fois |
| `sg` | 1 | Skip-Gram (meilleur sur vocabulaires avec mots rares) |
| `negative` | 10 | Negative sampling |
| `sample` | 1e-4 | Sous-échantillonnage des staples ultra-fréquents (Sol Ring…) |
| `epochs` | 10 | |

### Sorties

`data/` est ignoré par git : ces fichiers n'existent que sur le poste, et sur le serveur pour
ceux qui y sont envoyés.

| Fichier | Contenu | Serveur |
|---|---|---|
| `data/embeddings/card_embeddings.npy` | Matrice float32 (environ 34 000 cartes × 128) | oui |
| `data/embeddings/card_index.json` | `{ card_name: index }` pour indexer `.npy` | oui |
| `data/embeddings/commander_embeddings.npy`, `.json` | Vecteurs des commandants (environ 3 200 × 128) et leur index | oui |
| `data/models/xgb_card2vec.json` | Modèle XGBoost | oui |
| `data/embeddings/card2vec.model` | Modèle Gensim complet | non |
| `data/embeddings/card_neighbors.csv` | 20 voisins cosinus par carte | table `card_neighbors` |
| `data/clustering/card_cluster_full.csv` | Famille de chaque carte | table `card_clusters_global` |

Le serveur reçoit aussi `cluster_annotations.json` et `cluster_taxonomy.json`
(`data/clustering/`), les noms des familles, que le réentraînement ne modifie pas.

### Chercher les voisins d'une carte

```python
from gensim.models import Word2Vec

model = Word2Vec.load("data/embeddings/card2vec.model")
model.wv.most_similar("Cultivate", topn=3)
# → [("Rampant Growth", 0.96), ("Kodama's Reach", 0.95), ("Farseek", 0.95)]
```

### Commander Embedding pondéré TF-IDF

```
v(commander) = Σ tfidf_norm(card, commander) × v(card)
               ─────────────────────────────────────────
                       Σ tfidf_norm(card, commander)
```

Produit un vecteur par commandant dans le même espace que les cartes.

### Pipeline complet (ordre d'exécution)

Le bouton « Lancer le réentraînement » de la page Administration enchaîne tout,
sur le poste de travail ; chaque étape peut se décocher. En ligne, il répond que
l'outil est indisponible.

```powershell
# 1. Statistiques par commandant et globales (deck_cards → deck_stat_*)
.venv\Scripts\python.exe scripts/mox_to_stats.py

# 2. Profils TF-IDF (lit et écrit la DB)
.venv\Scripts\python.exe scripts/compute_commander_tfidf.py

# 3. Modèles : Card2Vec, voisins, commandants, familles de cartes, XGBoost
#    (~2 h sur le corpus complet ; --commanders 30 --dry-run pour un essai rapide)
.venv\Scripts\python.exe scripts/retrain_models.py

# 4. Rechargement du moteur d'analyse : fait par le bouton ; à la main, redémarrer le serveur local

# 5. Publication, dans Git Bash (tables de statistiques, et modèles s'ils ont changé)
bash deploy/publier.sh --yes
```

`retrain_models.py` calcule tout dans `data/retrain_work/` et ne remplace rien
avant la fin. Il refuse un modèle trop gros pour le serveur en ligne (plus de
80 000 cartes, 10 000 commandants ou 150 Mo de fichiers chargés) ou moins bon
(R² sous 0,5 sur des commandants non vus) : l'ancien reste alors en place, et les
autres étapes du bouton continuent. Ce qu'il remplace est sauvegardé dans
`data/models_backup/<date>/`, tables `card_clusters_global` et `card_neighbors` comprises.

Les familles de cartes gardent leurs numéros et leurs noms : leur centre est
recalculé dans le nouvel espace et les cartes nouvelles y sont rangées. Refaire les
familles elles-mêmes (`cluster_cards.py`, puis annotation) reste un travail manuel,
comme les groupes propres à chaque commandant (`cluster_by_commander.py`, tables
`commander_clusters` et `commander_cluster_meta`).

`build_card2vec.py`, `import_deck_cards.py` et `import_decklists_to_postgres.py` lisent
l'ancien corpus CSV ; `build_ml_dataset.py` et `evaluate_models.py` en prolongent la
chaîne. Ne pas les lancer : plusieurs écrivent aux mêmes endroits que la chaîne actuelle.

---

## 11. Package MTG-DB

Les modèles SQLAlchemy et les migrations du catalogue sont dans un dépôt séparé, partagé entre ManaMind et RELIC-Trade (dépôt MTG-TRADE-FAB).

- **Repo** : https://github.com/Middel7/MTG-DB
- **Installation** : via `pyproject.toml` → `mtgdb @ git+https://github.com/Middel7/MTG-DB.git`, version figée dans `uv.lock`

ManaMind ne définit **aucun modèle DB en propre**. `src/manamind/db/` ré-exporte `Base` et six modèles de `mtgdb` ; seul `engine.py` ajoute quelque chose : il recrée l'engine avec un pool explicite (5 connexions, 10 de plus en pointe). Les tables propres à ManaMind n'ont pas de modèle : le code les lit et les écrit en SQL (`text()`).

Pour modifier le schéma du catalogue : modifier dans MTG-DB, committer, pusher, puis, dans ManaMind, `uv lock --upgrade-package mtgdb` et `uv sync --inexact --no-group ml`.

### Structure de mtgdb

```
src/mtgdb/
├── db/base.py      ← DeclarativeBase (Base)
├── db/engine.py    ← SessionLocal, DATABASE_URL, get_db, check_connection
├── db/models/      ← un fichier par table du catalogue (section 13), et deck_stats.py
├── scryfall/       ← import du catalogue Scryfall
└── cardmarket/     ← import des produits et des prix Cardmarket
```

Les modèles : `Card`, `CardFace`, `CardPart`, `CardPrinting`, `CardPrice`, `CardTag`, `MtgSet`, `CardmarketProduct`, `CardmarketPriceGuideEntry`, `CardmarketImportFile`, `ImportRun`, `SourcePublication`, `DeckStatGlobal`, `DeckStatCommander`.

### Migrations Alembic

Chaque dépôt a les siennes, et sa propre table de version :

- **MTG-DB** (`mtgdb_alembic_version`) : le catalogue ;
- **ManaMind** (`alembic_version`, dossier `alembic/versions/`) : les tables de ManaMind, listées en section 13.

```powershell
# Migrations de ManaMind (le serveur les applique aussi à son démarrage)
.venv\Scripts\python.exe -m alembic upgrade head

# Migrations du catalogue, depuis le dépôt MTG-DB
alembic upgrade head
```

Trois règles pour une migration de ManaMind :

- elle s'écrit à la main (`python -m alembic revision -m "…"`) : sans modèle, l'autogenerate ne voit pas ces tables. `include_object` et `MANAMIND_TABLES` (`alembic/env.py`) l'empêchent aussi de toucher au catalogue ;
- elle ne touche pas au catalogue et se défait entièrement : `tests/test_migrations.py` vérifie les deux, sans base ;
- elle ne vise jamais la base partagée : `env.py` s'arrête s'il y reconnaît des tables de RELIC.

`deck_stat_global` et `deck_stat_commander` ont un modèle dans `mtgdb`, mais appartiennent à ManaMind, qui y ajoute des colonnes et les remplit.

---

## 12. Base de données PostgreSQL

### Installation et configuration

**Option A — Installateur Windows**
1. Télécharger sur https://www.postgresql.org/download/windows/
2. Installer, retenir le mot de passe `postgres`

**Option B — Docker** (version 18, celle de la production)
```powershell
docker run --name manamind-postgres `
  -e POSTGRES_USER=manamind `
  -e POSTGRES_PASSWORD=manamind `
  -e POSTGRES_DB=manamind `
  -p 127.0.0.1:5432:5432 -d postgres:18
```

**Créer la base et l'utilisateur :**
```sql
CREATE USER manamind WITH PASSWORD 'motdepasse';
CREATE DATABASE manamind OWNER manamind;
GRANT ALL PRIVILEGES ON DATABASE manamind TO manamind;
```

**Fichier `.env` à la racine :**
```
DATABASE_URL=postgresql://manamind:motdepasse@127.0.0.1:5432/manamind
POSTGRES_URL=postgresql://postgres:motdepasse@127.0.0.1:5432/manamind
```

`.env.example` liste les autres variables. `POSTGRES_URL` ne sert qu'à créer le schéma : une migration modifie `user_deck_cards` par cette connexion, et s'arrête si la variable manque. Si un seul rôle possède toute la base (option B), c'est la même adresse que `DATABASE_URL`.

Sans `DATABASE_URL`, les migrations du démarrage échouent et le serveur ne démarre pas.

**Remplir une base vide, dans cet ordre :**
1. le catalogue, avec `deploy/pull_catalogue.sh` (ci-dessous) ;
2. les tables de ManaMind et la vue `card_min_price`, bâtie sur le catalogue, en deux commandes : `alembic upgrade 20260904_card_min_price`, puis `alembic upgrade head`. La migration suivante ouvre une seconde connexion (`POSTGRES_URL`), qui ne voit que les tables déjà validées ;
3. les statistiques, calculées sur le poste de travail et publiées par `deploy/push_manamind_data.sh`.

**Vérifier la connexion :**
```powershell
.venv\Scripts\python.exe -c "from src.manamind.db.engine import check_connection; print(check_connection())"
```

### Import du catalogue

ManaMind n'importe pas le catalogue : il en reçoit une copie (voir section 4).

```bash
# Copier le catalogue partagé (Git Bash ou serveur ; lecture seule à la source)
export CATALOGUE_DATABASE_URL='…' TARGET_DATABASE_URL='…'
./deploy/pull_catalogue.sh
```

```powershell
# Ou, sur un poste dont la base est alimentée par MTG-DB, depuis le dépôt MTG-DB :
.\update.ps1             # Scryfall, Cardmarket, Game Changers, tags
.\update.ps1 --dry-run   # affiche le plan sans rien exécuter
```

`pull_catalogue.sh` **remplace** les tables du catalogue, et recrée ensuite `card_min_price`. Après un import de prix par MTG-DB, cette vue se recalcule à la main :

```powershell
.venv\Scripts\python.exe scripts/refresh_card_prices.py
```

**Ordres de grandeur :**

| Table | Lignes |
|---|---|
| `scryfall_cards` | ~40 000 |
| `scryfall_card_printings` | ~550 000, toutes langues |
| `scryfall_card_prices` | vide en production ; des dizaines de millions sur un poste alimenté par MTG-DB |
| `cardmarket_price_guide_entries` | un seul relevé après `pull_catalogue.sh` ; tout l'historique sur le poste |
| `deck_stat_global` | ~35 000 |
| `deck_stat_commander` | plusieurs millions |

**Valider la base :**
```powershell
.venv\Scripts\python.exe scripts/validate_mtg_cards_db.py
```

### Résolution des problèmes courants

| Problème | Solution |
|---|---|
| `could not connect to server` | Démarrer PostgreSQL ou le container Docker |
| `password authentication failed` | Vérifier `DATABASE_URL` dans `.env` |
| `database "manamind" does not exist` | Recréer la base (étape ci-dessus) |
| `ModuleNotFoundError: psycopg2` | `uv sync --inexact --no-group ml` |
| `Alembic upgrade head échoué` au démarrage | Lancer `.venv\Scripts\python.exe -m alembic upgrade head` pour lire l'erreur entière. Le plus souvent : `DATABASE_URL` ou `POSTGRES_URL` absente de `.env`, ou catalogue pas encore copié |

---

## 13. Schéma de la base de données

### Catalogue (écrit par MTG-DB, lu par ManaMind)

```
scryfall_mtg_sets
  code (UNIQUE)
    ▲
    │ set_code (FK, SET NULL)
    │
scryfall_card_printings ─────► scryfall_cards
  id (PK)          card_id (FK)  id (PK)
  scryfall_id (UNIQUE)           oracle_id (UNIQUE)
  oracle_id                      name / normalized_name
  set_code (FK)                  mana_cost / mana_value
  collector_number / lang        type_line / oracle_text
  rarity / released_at           colors [] / color_identity []
  image_normal / image_status    keywords [] / legal_commander
  finishes [] / illustration_id  edhrec_rank / game_changer
  printed_name / cardmarket_id     ▲
    ▲            │                 │ card_id (FK, cascade)
    │            │                 ├── scryfall_card_faces  face_name / mana_cost / image_normal
    │            │                 ├── scryfall_card_parts  jetons, emblèmes et fusions liés à la carte
    │            │                 └── scryfall_card_tags   tag_name (rôle de la carte)
    │            ▼ cardmarket_id = id_product (sans FK)
    │          cardmarket_products ◄── cardmarket_price_guide_entries
    │                                    low_price / trend_price / foil_trend / captured_at
    └── scryfall_card_prices  printing_id (FK) / currency / price_type / price / date

cardmarket_import_files, import_runs, mtgdb_source_publications : journal des imports
v_cardmarket_latest_prices_by_printing : vue, dernier prix Cardmarket de chaque impression
```

`scryfall_cards` porte une ligne par carte, `scryfall_card_printings` une ligne par édition **et par langue**. Le prix de référence d'une carte se lit dans `card_min_price`, jamais dans `scryfall_card_prices`, vide en production.

### Tables de ManaMind

Créées par les migrations de ce dépôt. Les tables de comptes désignent leur utilisateur par `user_id`, et disparaissent avec lui, sauf les invitations. Aucune n'a de clé étrangère vers le catalogue, que `pull_catalogue.sh` supprime et recrée.

| Table | Contenu |
|---|---|
| **Comptes** | |
| `users` | Un compte : e-mail, mot de passe haché ou compte Google, pseudo, rôle (`user` ou `admin`) |
| `user_profiles` | Avatar, bannière, commandant favori, dernier deck ouvert, taille des cartes, recherches récentes |
| `invitations` | Liens d'invitation, leur auteur, leur échéance et qui s'en est servi |
| `password_resets` | Demandes de nouveau mot de passe : empreinte du lien, échéance, date d'usage |
| `user_feedback` | Retours envoyés depuis l'application, et leur date de traitement |
| **Collection** | |
| `user_collection` | Une ligne par carte, édition, finition, langue et état : quantité, emplacement, note |
| `user_opened_sets` | Extensions ouvertes : leurs cartes sont supposées, pas possédées |
| `user_preferred_printings` | Édition choisie pour illustrer une carte |
| `user_import_receipts` | Une ligne par import confirmé, purgée après 30 jours : le même import envoyé deux fois n'est écrit qu'une |
| `theme_collections` | Critères d'une collection à thème ; la liste des cartes se recalcule à l'ouverture |
| `theme_collection_owned` | Éditions déclarées possédées dans une collection à thème |
| `theme_collection_complete` | Cartes déclarées complètes dans une collection à thème |
| **Decks** | |
| `user_moxfield_decks` | Un deck, importé ou créé ici : `deck_id`, nom, commandant, adresse d'origine |
| `user_deck_cards` | Les cartes de chaque deck, reliées par `deck_id` |
| `user_deck_tokens` | Les jetons d'un deck, hors du compte de ses cartes |
| `user_deck_lead` | Celui des deux commandants qui illustre le deck |
| `user_deck_bracket` | Bracket choisi à la main ; sinon il est calculé à la lecture |
| `user_hidden_moves` | Déplacements de cartes entre decks masqués par l'utilisateur |
| **Buylist** | |
| `user_buylist_pinned` | Cartes ajoutées à la main |
| `user_buylist_pinned_decks` | Pour quels decks chacune a été ajoutée |
| `user_buylist_hidden` | Recommandations masquées, par carte et par deck |
| `user_buylist_excluded_decks` | Decks écartés de l'analyse |
| **Données publiques copiées** | |
| `precon_decks`, `precon_deck_cards` | Préconstruits Commander publiés par MTGJSON, et leurs cartes dans l'édition exacte |
| `two_card_combos` | Combos à deux cartes de Commander Spellbook : cartes et éventuel commandant exigé (`oracle_id`), nature, conditions, effets |
| `combo_sync` | Une seule ligne : version et date de la dernière synchronisation. Vide, l'analyse se dit indisponible |
| **Decks publics et statistiques** | |
| `commanders` | Commandants suivis par la collecte : rang, decks extraits, date du dernier passage |
| `deck_cards` | Decks publics collectés, une ligne par carte. Reste sur le poste : vide en production |
| `deck_cards_import_progress` | Reprise de `scripts/import_deck_cards.py` |
| `deck_stat_global`, `deck_stat_commander`, `deck_stat_commander_curve` | Statistiques, détaillées ci-dessous |
| **Modèles** | |
| `card_neighbors` | Cartes les plus proches de chaque carte (Card2Vec) |
| `card_clusters_global` | Groupe de chaque carte, tous commandants confondus |
| `card_tag_clusters`, `tag_cluster_probabilities` | Lien entre les tags et ces groupes |
| `commander_clusters`, `commander_cluster_meta` | Groupes de cartes jouées ensemble avec un commandant, et leur résumé |
| `commander_cluster_progress` | Reprise de `scripts/cluster_by_commander.py` |

S'y ajoutent la vue matérialisée `card_min_price` (`card_id`, `price` : tendance Cardmarket de l'édition la moins chère, à défaut son prix le plus bas) et la fonction `mm_normalize_name()`, qui normalise un nom en SQL comme `normalize_card_name` le fait en Python.

Les statistiques et les modèles se calculent sur le poste et remplacent ceux du serveur (`PUBLISHED_TABLES`, `deploy/push_manamind_data.sh`). Les comptes, collections et decks n'y figurent jamais. Les combos et les préconstruits non plus : chaque machine synchronise les siens.

### `deck_stat_global`

| Colonne | Type | Description |
|---|---|---|
| `card_name` | TEXT UNIQUE | Nom de la carte |
| `decks_count` | BIGINT | Nb de decks contenant la carte, tous commandants confondus |
| `total_decks` | BIGINT | Nb de decks des commandants qui jouent la carte, et non de toute la base |
| `global_frequency` | FLOAT | `decks_count / total_decks × 100` |
| `commanders_count` | INTEGER | Nb de commandants distincts jouant la carte |
| `idf` | FLOAT | `ln(nb_commandants / commanders_count)` |
| `computed_at` | TIMESTAMPTZ | Date du dernier calcul |

### `deck_stat_commander`

| Colonne | Type | Description |
|---|---|---|
| `commander` | VARCHAR(255) | Nom canonique du commandant |
| `card_name` | TEXT | Nom de la carte |
| `decks_with_card` | INTEGER | Nb de decks de CE commandant contenant la carte |
| `total_decks` | INTEGER | Nb total de decks pour CE commandant |
| `inclusion_rate` | FLOAT | Part des decks qui jouent la carte, en %. Un deck resté proche d'un préconstruit compte moins (`deck_weights`, `precons.py`) : ce n'est donc pas toujours `decks_with_card / total_decks` |
| `idf`, `tfidf`, `tfidf_norm` | FLOAT | Spécificité de la carte pour ce commandant, écrite par `scripts/compute_commander_tfidf.py` ; absentes du modèle `mtgdb` |
| `computed_at` | TIMESTAMPTZ | Date du dernier calcul |

Contrainte unique : `(commander, card_name)`.

### `deck_stat_commander_curve`

Courbe de mana de référence, servie par `GET /api/v2/stats/mana-curve` aux écrans
qui affichent un deck (fiche du deck, résultats d'analyse, création de deck) pour
situer son coût moyen face aux autres decks du même commandant.

| Colonne | Type | Description |
|---|---|---|
| `commander` | TEXT (PK) | Nom canonique du commandant |
| `decks` | INTEGER | Nb de decks publics pris en compte |
| `avg_mana_value` | NUMERIC(6,3) | Coût de mana moyen des sorts, moyenné deck par deck |
| `curve` | NUMERIC(6,3)[] | Huit parts (coûts 0 à 6, puis 7 et plus), en % des sorts |
| `computed_at` | TIMESTAMPTZ | Date du dernier calcul |

Terrains et commandant exclus du calcul : les premiers valent zéro et tireraient
toutes les moyennes vers le bas, le second est imposé et non choisi. Chaque deck
compte pour un, quelle que soit la longueur de sa liste.

La table se remplit à la première demande — un commandant absent est calculé puis
enregistré (~0,1 s) — et `scripts/mox_to_stats.py` la réécrit en même temps que
`deck_stat_commander` : tout seul après une collecte par commandant, à la main après
une collecte de decks récents. Rien ne se calcule en production, où `deck_cards`
est vide : la table y arrive toute faite du poste.

Un recalcul complet dure une vingtaine de minutes, pendant lesquelles le site lit ces
deux tables : il remplace donc les commandants un à un, et ne retire qu'à la fin ceux
qui n'ont plus de deck. Si `deck_cards` est vide, il s'arrête : rien n'est retiré.

### Requêtes types (SQLAlchemy)

```python
from sqlalchemy import select, text
from src.manamind.db.engine import SessionLocal
from src.manamind.db.models import Card

query = "sol ring"

with SessionLocal() as session:
    # Recherche de cartes par nom
    stmt = (select(Card).where(Card.name.ilike(f"%{query}%"))
            .order_by(Card.edhrec_rank.asc().nulls_last()).limit(100))
    cards = session.scalars(stmt).all()

    # Prix de référence d'une carte, en euros (None si elle n'est pas cotée)
    price = session.scalar(
        text("SELECT price FROM card_min_price WHERE card_id = :card_id"),
        {"card_id": cards[0].id})

    # Cartes légales en Commander dans une identité couleur
    stmt = (select(Card).where(Card.legal_commander.is_(True),
                               Card.color_identity.contained_by(["W", "U"]))
            .order_by(Card.edhrec_rank.asc().nulls_last()))
    azorius = session.scalars(stmt).all()
```

Une jointure sur un nom de carte compare `scryfall_cards.normalized_name`, déjà normalisé et indexé, à `mm_normalize_name(nom)`. Appeler la fonction des deux côtés rend la requête quadratique.

### Partage de la base entre projets

Le catalogue ne contient que des données Magic : un autre projet peut le lire, par les modèles de `mtgdb` ou en SQL (attention aux colonnes de type tableau). Les tables de ManaMind, elles, portent des comptes et des collections : elles ne se partagent pas.

---

## 14. Standards de développement

### Code

- Type hints obligatoires sur toutes les fonctions publiques
- Formatage : `ruff check --fix` puis `ruff format` (line-length=100), sur les fichiers que l'on écrit : le code existant ne suit pas encore tout, et un passage sur `src/` entier noierait le changement
- Logs informatifs à chaque étape importante (`import logging`)
- Un fichier = une responsabilité principale

### Sécurité

- `.env` jamais commité
- Encodage UTF-8 partout (`utf-8-sig` pour les fichiers Windows)
- Requêtes paramétrées SQLAlchemy (pas de concaténation SQL)

### Architecture DB

- Ne jamais modifier les modèles DB dans ManaMind → modifier dans MTG-DB
- Les migrations du catalogue sont dans MTG-DB ; celles des tables de ManaMind, dans `alembic/versions/`. Une table nouvelle s'ajoute à `MANAMIND_TABLES` (`alembic/env.py`) et, si elle porte des données de comptes, à `PROTECTED_TABLES` (`deploy/push_manamind_data.sh`)
- `tests/test_migrations.py` refuse une migration qui touche au catalogue, que son retour ne défait pas, ou dont l'identifiant dépasse 32 caractères
- Ne jamais `pip install mtgdb` → utiliser la dépendance git dans `pyproject.toml`

---

## 15. Commandes utiles

```powershell
# Démarrer le serveur
.venv\Scripts\python.exe start.py

# Lancer les tests
.venv\Scripts\python.exe -m pytest                                        # tout
.venv\Scripts\python.exe -m pytest tests --ignore=tests/moxfield_scraper   # ~6 s, sans base
.venv\Scripts\python.exe -m pytest tests/moxfield_scraper                  # crée puis supprime un schéma PostgreSQL

# Mettre à jour les combos à deux cartes, puis les préconstruits
# (aussi dans l'administration, onglet « Catalogue »)
$env:PYTHONPATH = "src"     # le paquet n'est pas installé dans le venv
.venv\Scripts\python.exe -m manamind.combos
.venv\Scripts\python.exe -m manamind.precons

# Recalculer les prix de référence, après un import de prix
.venv\Scripts\python.exe scripts/refresh_card_prices.py

# Recalculer les statistiques des decks récupérés
.venv\Scripts\python.exe scripts/mox_to_stats.py

# Valider la base de données (plusieurs minutes : tous les prix sont relus)
.venv\Scripts\python.exe scripts/validate_mtg_cards_db.py

# Mettre à jour mtgdb après un push dans MTG-DB
uv lock --upgrade-package mtgdb
uv sync --inexact --no-group ml     # jamais nu : section 4

# Appliquer les migrations de ManaMind (le serveur le fait aussi à son démarrage)
.venv\Scripts\python.exe -m alembic upgrade head

# Vérifier le linting
.venv\Scripts\ruff.exe check src/
.venv\Scripts\ruff.exe format <fichiers modifiés>
```

Depuis Git Bash, pour publier les statistiques et les modèles calculés sur le poste :

```bash
./deploy/publier.sh --check   # compare poste et serveur, n'écrit rien
./deploy/publier.sh           # publie, après confirmation
```

---

## 16. Historique des changements majeurs

### 2027-01-02

**Les Game Changers que l'on n'a pas** — sous le filtre « Game Changers » de « Ma
collection », la liste reste la même ; dessous, ceux qui manquent se montrent grisés, avec
leur nombre. Le « + » leur rend leurs couleurs sur place ; un Game Changer retiré de la liste
les rejoint. En vue « Liste », les cartes que l'on n'a pas se lisent en lignes, comme les
autres, y compris sous une recherche.

**Documentation** relue en entier contre le code : toutes les routes, toutes les tables, la
mise en ligne, et l'historique de juillet à décembre 2026, qui manquait.

### 2027-01-01

**Accueil en trois cases, vignettes allégées**

- **Accueil** : le bandeau présente la collection, les decks et la Buylist, chacun avec son
  illustration et son nombre, au lieu d'une seule proposition. L'encadré « À vérifier »
  n'y est plus.
- **Ma collection** reprend ce que cet encadré rappelait : les éditions à préciser, et
  une collection où rien n'est entré depuis un mois.
- **Buylist** : la page « Mes achats » reprend ce nom partout, à la même adresse.
- **Cartes à ajouter** : la liste s'ouvre sur toutes les cartes et dit combien sont
  disponibles. Les liens de l'accueil et des cartes inutilisées y posaient « Disponibles ».
- **Vignettes** : plus de mention de disponibilité sous les cartes. L'illustration ne
  signale que ce qui est à vérifier et, là où l'on compose un deck, ce que l'on ne
  possède pas.
- **Game Changers** : une pastille « GC » dorée sous le nom de la carte, partout où elle
  se montre. Écrite en doré sur sombre au bas de l'image, elle passait inaperçue ; elle
  manquait aux cartes cherchées par leur nom, à celles d'un commandant, aux collections à
  thème et aux lignes d'un import. Un filtre de « Ma collection » ne garde qu'eux, et dit
  combien il y en a.
- **Fiche d'une carte** : « Ajouter à ma buylist », devant « Acheter », sur tous les écrans.
  Depuis un deck, la carte n'est ajoutée que pour lui, et la Buylist le nomme.

**Retours sur l'interface** — après une première utilisation de la refonte.

- **Améliorer** : la vue « Diagnostic », faite de constats, redevient une vue
  « Analyse » en chiffres et en barres, dans l'esprit de l'ancienne page : la courbe de
  mana, les couleurs et les terrains, puis les quinze catégories les plus jouées face à
  la moyenne des decks du commandant. `diagnostic.js` devient `analyse.js`.
- **Mes achats** : un troisième onglet, « Ajoutées manuellement », sépare ce que l'on a
  choisi de ce que l'application suggère. Une carte ajoutée nomme les decks pour
  lesquels elle l'a été.
- **Cartes à retirer** : la partie « Solides dans ce deck » est retirée. Les raisons de
  garder ces cartes ne sont plus calculées ni envoyées ; la réponse pèse 13 % de moins.
- **Accueil** : « Améliorations sans achat » devient « Suggestions avec votre collection » ;
  les cartes inutilisées à rejouer passent avant les « Nouvelles cartes qui renforceraient
  vos decks ».
- **Mes decks** au téléphone : la tuile entière répond à l'appui, au lieu du seul titre.
- **Menu** : « Trouver un commandant pour une carte ».
- **Coin haut droit** : le numéro de version, qui valait toujours 0 en ligne, est retiré
  avec sa route `/api/version`.

### 2026-12-31

**Refonte de l'expérience : navigation, vignettes, analyse d'un deck, import** —
treize changements livrés ensemble.

- **Navigation** : cinq destinations et une rubrique « Découvrir » ; au téléphone, cinq
  onglets avec « Améliorer » au centre, le profil dans l'en-tête. Les adresses
  remplacées redirigent.
- **Une vignette, cinq variantes** (`MM.cardTile`) : les boutons + et − nomment ce
  qu'ils règlent, « Ma collection » ou « Ce deck ».
- **Disponibilité** (`disponibilite.py`) : une seule règle, six statuts, jamais une
  carte supposée présentée comme possédée.
- **Améliorer** réunit diagnostic, ajouts et retraits. `deck_trim.html`,
  `deck_analyze.html` et `results.html` disparaissent ; « Alléger un deck » devient
  « Cartes à retirer ». Analyse calculée en une requête, 4,5 s → 0,1 s.
- **Trouver un commandant** : trois entrées pour un même calcul, gardé en mémoire
  (22 s → 0,1 s avec sa collection, 13 s → 0,2 s depuis un deck).
- **Combos à deux cartes** : copie locale de Commander Spellbook, « Pourquoi ce
  bracket ? », bracket estimé et bracket déclaré distincts.
- **Import** : Déposer, Vérifier, Confirmer. Onze langues reconnues, bilan ligne par
  ligne, second envoi sans effet. Mille lignes : 6 min → 1 s.
- **Accueil** : ce qu'il y a à faire, aux nombres des pages ouvertes ; première
  utilisation en trois parcours.
- **Mes cartes inutilisées** : nouvelle page, avec la part des decks qui jouent chaque
  carte et celui que chacune pourrait rejoindre, quand il y en a un.
- **Filtres** au téléphone : une feuille inférieure commune.
- **Accessibilité** : cible WCAG 2.2 AA portée par le socle et relue par les tests.
- **Francisation** : « Donner mon avis », « Soutenir ManaMind », erreurs du serveur.
- `auth-guard.js` est supprimé : l'administration passe par `MM.boot`.
- Migrations : `20261230_import_receipts`, `20261230_two_card_combos`.
- Après la mise en ligne : lancer une fois « Mettre à jour les combos à deux cartes »
  dans l'administration.

### 2026-12-13 au 2026-12-30

**Brackets, Game Changers et nouveautés**

- **Bracket** : il suit les règles du 14 décembre 2026 et se lit sur chaque deck ;
  « Mes decks » se trie par bracket, puis par valeur.
- **Game Changers** : la fiche d'un deck les compte, les montre en tête de liste et propose
  ceux que les couleurs du commandant permettent. Un Game Changer mis de côté pour un deck
  n'est à acheter que pour lui.
- **Nouveautés** : les cartes récentes déjà jouées avec un commandant ont leur onglet dans
  l'analyse, puis dans la Buylist.
- **Buylist** : cartes regroupées par deck, commandant en tête, et filtre par tranche de prix.
- **Commandant pour une carte** : la carte cherchée s'ajoute au deck de son choix, ou s'en
  retire, depuis la liste des commandants.
- **Changer de commandant** : la recherche part au clic sur « Lancer », une fois le deck, le
  classement et les couleurs réglés.
- **Confort** : un zoom agrandit ou réduit les cartes, et chaque champ de recherche propose
  les cinq dernières recherches ; le profil retient les deux.
- **Administration** : le réentraînement va jusqu'aux modèles du moteur IA et laisse le
  poste utilisable pendant qu'il tourne.

### 2026-11

**Analyse par catégories, éditions et collections à thème**

- **Analyse d'un deck** : les quinze catégories les plus jouées se comparent aux decks du
  même commandant. Un clic sur une catégorie ou sur un coût de la courbe montre les cartes,
  qui s'ajoutent et se retirent sur place. Terrains et coût moyen se lisent face à la moyenne.
- **Résultats** : trois onglets (ajouter, retirer, analyse) au lieu d'une longue page.
  « Améliorer avec ma collection » devient un filtre de la même analyse. Les ajouts
  affichent leur part des decks au lieu d'un score, et 42 propositions restent après filtrage.
- **Ma collection** : chaque exemplaire a son édition, sa finition, sa langue et sa valeur.
  La fiche d'une carte s'ouvre en grand et regroupe les éditions qui partagent une illustration.
- **Collections à thème** : l'administrateur suit un thème, édition par édition ou
  illustration par illustration.
- **Recherche d'une carte** : Entrée montre toutes les cartes qui répondent, les plus jouées
  d'abord.
- **Statistiques** : un préconstruit joué sans retouche pèse moins dans les pourcentages.
- **Moteur IA** : il tient dans la mémoire du serveur et se charge en ligne.

### 2026-10

**Buylist, préconstruits et ouverture des comptes**

- **Ma buylist** : une nouvelle page liste les cartes à acheter pour compléter ses decks. On
  y masque une recommandation, on choisit les decks analysés, on ajoute une carte à la main
  et on exporte la liste en texte.
- **Decks préconstruits** : un deck officiel s'ajoute en un clic ; ses cartes n'entrent dans
  la collection que sur demande.
- **Bracket** : chaque deck affiche le sien, calculé ou choisi à la main.
- **Comptes** : inscription sans invitation quand `INSCRIPTIONS_OUVERTES` le permet, mot de
  passe oublié, suppression de son compte, mentions légales.
- **Prix** : une carte est cotée à la tendance Cardmarket de son édition la moins chère.
- **Import** : sont reconnus les commandants des exports Moxfield, les cartes doubles citées
  par leur recto, les noms d'illustration et les listes en français rangées par type.
- **Decks** : on choisit le commandant principal d'un duo, on retrouve un deck par une carte
  qu'il contient, et chaque catégorie donne la chance d'en piocher une carte.
- **Cartes d'art et éditions numériques** : elles ne représentent plus une carte ; les
  cartes d'art quittent aussi la collection et les decks.
- **Logo** : ManaMind a le sien, qui sert d'icône à l'application.
- **Administration** : le réentraînement publie ses calculs sur le site en ligne.

### 2026-09-14 au 2026-09-22

**Mise en ligne et passage au téléphone**

- **Mise en ligne** : l'application tourne sur un serveur Hetzner. Une fusion dans `main` la
  met à jour seule, si les tests passent.
- **Téléphone et tablette** : écrans, boutons et vignettes revus pour le doigt ; Chrome
  propose d'installer l'application.
- **Écrans d'analyse** : chacun explique ce qu'il fait avant de se lancer, et s'ouvre sur le
  dernier deck choisi.
- **Courbe de mana** : elle se compare à celle des autres decks du même commandant.
- **Jetons** : un onglet de la fiche d'un deck dit lesquels il faut pour le jouer.
- **Cartes** : on choisit l'édition affichée, possédée ou non. Une carte recto-verso n'est
  plus comptée deux fois.
- **Decks** : un deck peut avoir deux commandants et se renomme d'un double-clic.
- **Connexion** : nouvelle page, avec une illustration et quatre arguments.
- **Retours et soutien** : un bouton envoie un message à l'administrateur, un lien permet
  d'offrir un café.
- **Administration** : gestion des comptes, mise à jour du catalogue, lecture des retours,
  collecte d'un commandant nommé.
- **Catalogue** : ManaMind n'a plus d'importeur Scryfall ; MTG-DB est seul à l'écrire.

### 2026-09-03 au 2026-09-05

**Decks carte par carte, recherche en toutes langues**

- **Créer un deck** carte par carte, le reprendre s'il est incomplet, y régler le nombre
  d'exemplaires et désigner son commandant. Deux decks peuvent avoir le même commandant :
  les cartes sont rattachées au deck (`deck_id`), et non au nom du commandant.
- **Recherche** : une carte se trouve sous son nom dans n'importe quelle langue.
- **Une seule vignette** dans tout le projet, une fiche détaillée par carte et un seul prix
  de référence, au lieu de trois calculs selon l'écran.
- **Analyse** : ajouts et retraits se font depuis les résultats, et s'annulent.
- **Cartes à changer de deck** : une proposition s'écarte et se retrouve.
- **Extensions ouvertes** : un écran pour les choisir ; l'analyse en tient compte.
- **Vitesse** : les requêtes de l'accueil, des decks et de « Decks à construire » sont
  allégées.

### 2026-09-02

**Refonte complète du front-end** — nouvelle direction artistique (sombre,
illustrations en héros), navigation par objets (collection / decks) au lieu
d'une grille d'outils, parité mobile via barre d'onglets.

- Design system : `static/css/tokens.css`, `static/css/app.css`, `static/js/mm.js`
- 18 pages réécrites ; anciennes URL redirigées en 301
- `auth-guard.js` remplacé par `MM.boot` (conservé pour `admin.html` seul)

**Collection par exemplaire** (migration `20260902_collection_v2`) —
`user_collection` porte désormais édition, numéro de collecteur, finition,
langue, état, rangement et dates. L'édition présente dans `raw_line` a été
rétro-remplie ; les doublons ont été fusionnés, sans changer le total
d'exemplaires. Les analyses continuent d'agréger par nom de carte.

**Normalisation des noms** (migration `20260903_norm_name`) — la fonction SQL
`mm_normalize_name()` reproduit `scryfall_cards.normalized_name` (NFD, accents
supprimés). `LOWER(TRIM())` faisait échouer la jointure pour les 132 cartes
accentuées (Lórien Revealed, Khârn the Betrayer…).

**Résolution matérialisée** (migration `20260903_coll_card_id`) —
`user_collection.card_id` et `printing_id` évitent de résoudre le nom à chaque
lecture. Avec la lecture directe des prix Cardmarket (au lieu de la vue
`v_cardmarket_latest_prices_by_printing`, qui se matérialise en entier) :
facettes 4 000 → 47 ms, liste 1 030 → 30 ms, agrégats 1 880 → 74 ms.

**Corrections** — quantités des exemplaires en double additionnées au lieu
d'être écrasées (`/api/collection-commanders`) ; les lignes non identifiées ne
sont plus enregistrées à l'import ; le prix d'une carte de deck est le minimum
de ses impressions et non celui d'une réimpression premium.

### 2026-07

**Comptes, base de données et collecte**

- **Comptes** (le 11) : inscription, connexion, rôles utilisateur et administrateur ; chacun
  a sa collection et ses decks.
- **Données** (le 12) : la collection, les decks et les statistiques quittent les fichiers
  CSV et TXT pour PostgreSQL. Les migrations s'appliquent au démarrage du serveur, et
  `GET /health` dit son état.
- **Import** (le 12) : Arena, XMage, Forge, MTGO, Cockatrice, CSV et JSON, avec détection du
  format.
- **Collecte Moxfield** (le 13) : `src/manamind/moxfield_scraper/`, lancée depuis une page
  d'administration.

### 2026-06-25

**Intégration Moxfield complète :**
- `moxfield_client.py` : ajout de `mark_as_synced()` — met à jour le mtime du cache JSON pour effacer l'état "modifié localement" sans refetch
- `server.py` : nouvel endpoint `POST /api/deck-txt/{id}/mark-synced`
- `/deck-config` : après clic "Copier", l'UI se met à jour inline (pill → Moxfield, boutons réactivés) sans rechargement

**Suppression de pages et routes :**
- `cards.html` supprimé — page de recherche de cartes par DB PostgreSQL
- `deck_suggest.html` supprimé — page de suggestions d'ajouts par détection de commandant
- Routes supprimées : `GET /cards`, `GET /deck-suggest`, `POST /api/deck-suggest`
- `suggest_additions()` dans `card_commander_matcher.py` n'est plus appelée
- Liens de nav retirés de : `deck_build.html`, `commander_suggest.html`, `deck_moves.html`, `deck_trim.html`, `deck_config.html`, `results.html`, `recommendations_view_slide16.html`
- `collection_suggest.html` avait déjà été supprimé (session précédente) ; `GET /api/collection-suggest` **conservé** car utilisé par `deck_build.html`

**Refonte de la page d'accueil (`recommendations_view_slide16.html`) :**
- Nouvelle zone de saisie avec 3 onglets : Deck Moxfield / Coller une liste / Fichier .txt
- Onglet Moxfield : charge `GET /api/moxfield-decks` et affiche les decks configurés
- Sélection d'un deck → `GET /api/deck-txt/{id}` → révélation du commandant
- Les 2 algos (Analyse Populaire + Deck Mentor IA) fonctionnent avec toutes les sources
- `pendingFile` remplacé par `pendingText` (texte brut normalisé), envoyé comme `Blob` en FormData pour V1

---

## 17. Priorités de développement

1. **Génération automatique des archétypes** — `scripts/cluster_archetype.py` part de trois
   archétypes dont les commandants sont écrits à la main. Les déduire des decks (k-means ou
   HDBSCAN sur `data/stats/commander_tfidf.csv`).
2. **Dataset** — ajouter de nouveaux commandants et rafraîchir les decks automatiquement : la
   collecte se lance à la main, depuis l'administration du poste de travail.
3. **Combos** — les combos à trois cartes, et les conditions qui restent affichées en anglais
   quand `condition_fr` (`src/manamind/combos.py`) ne sait pas les traduire.
