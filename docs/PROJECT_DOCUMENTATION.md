# ManaMind AI — Documentation

> Source unique de vérité pour le projet. Mise à jour obligatoire à chaque changement d'architecture.  
> Utilisable directement comme contexte pour tout assistant externe (ChatGPT, Claude, etc.).  
> Dernière mise à jour : 2027-01-01

```powershell
# Activer le venv, puis lancer le serveur
cd /d C:\Users\fabie\Documents\GitHub\ManaMind_AI

.venv\Scripts\python.exe start.py
# → http://127.0.0.1:8080

# Le compte administrateur est admin@manamind.app. Son mot de passe ne figure
# pas ici : un identifiant en clair dans un fichier versionné n'est pas
# documenté, il est publié. Pour le définir ou le changer :
#   .venv\Scripts\python.exe scripts\migrate_to_admin.py --email admin@manamind.app
# Le script le demande alors sans l'afficher ni le laisser dans l'historique
# du terminal.

# ⚠ Ne PAS utiliser `uv run` : numba 0.53.1 (dépendance de umap-learn) est
# incompatible Python 3.12 et fait échouer la résolution de l'environnement uv.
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
| Langage | Python 3.12.8 (version exacte requise) |
| API Web | FastAPI + Uvicorn (`server.py`) |
| Gestion dépendances | `uv` (jamais `pip` directement) |
| Base de données | PostgreSQL (via `.env`) |
| Front | HTML, CSS et JavaScript sans framework ni bundler ; PWA |
| ORM | SQLAlchemy 2.0 (`Mapped`/`mapped_column`) |
| Migrations | Alembic 1.13+ : tables de ManaMind ici, catalogue dans MTG-DB |
| Package partagé | `mtgdb` — `git+https://github.com/Middel7/MTG-DB.git` |
| Linting/Format | `ruff` (line-length=100) |

---

## 3. Structure du dépôt

```
ManaMind_AI/
├── server.py                        ← Point d'entrée FastAPI
├── start.py                         ← Lanceur : migrations, puis serveur
├── pyproject.toml / uv.lock         ← Dépendances (toujours committés ensemble)
├── alembic.ini / alembic/           ← Migrations des tables de ManaMind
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
│   ├── card_commander_matcher.py    ← Référentiel commun aux trois recherches de commandant
│   ├── collection_advisor.py        ← Commandants jouables avec sa collection
│   ├── commander_swap.py            ← Autre commandant pour un deck
│   ├── deplacements.py              ← Cartes mieux placées dans un autre deck
│   ├── buylist.py, nouveautes.py    ← Buylist, nouvelles cartes
│   ├── precons.py                   ← Préconstruits (MTGJSON)
│   ├── theme_collections.py         ← Collections à thème
│   ├── deck_import/, import_store.py ← Lecture d'une liste, reconnaissance, écriture unique
│   ├── moxfield_scraper/            ← Collecte des decks publics (administration)
│   ├── recommandation_populaire.py  ← Ancienne analyse (`POST /upload-deck`), sans écran
│   └── db/                          ← Ré-exports de mtgdb (ne pas modifier)
│
├── scripts/                         ← Statistiques, modèles, maintenance
├── tests/                           ← pytest : unitaires, contrats, navigation, accessibilité
├── deploy/                          ← Mise en ligne, catalogue, sauvegardes
└── docs/PROJECT_DOCUMENTATION.md    ← Ce fichier

data/, outputs/, uploads/            ← Générés ou lus sur place, hors du dépôt pour l'essentiel
```

---

## 4. Gestion des dépendances

```powershell
uv add <package>          # Ajouter une dépendance
uv remove <package>       # Retirer une dépendance
uv sync                   # Synchroniser l'environnement

# Mettre à jour mtgdb après un push dans MTG-DB :
uv lock --upgrade-package mtgdb
uv sync
```

**Règle absolue** : ne jamais utiliser `pip install` / `pip uninstall` dans ce projet.  
Toujours committer `pyproject.toml` ET `uv.lock` ensemble.

### D'où vient le catalogue Magic

**ManaMind ne fabrique pas le catalogue, il le reçoit.** Les tables `scryfall_*` et
`cardmarket_*` appartiennent au dépôt **MTG-DB**, qui en est le seul écrivain. Elles
sont d'ailleurs la propriété du rôle `postgres` en base, quand tout le reste appartient
à `manamind` : ce projet n'a tout simplement pas le droit d'y toucher.

Deux chemins d'alimentation, selon la machine :

| Machine | Comment le catalogue arrive |
|---|---|
| Serveur (Hetzner) | `./deploy/pull_catalogue.sh`, en lecture seule depuis la base partagée Render (`relictrade`). Cron hebdomadaire, voir `deploy/README-HETZNER.md`. |
| Poste de travail | Le pipeline MTG-DB écrit directement dans la base locale : tâche planifiée `MTG-DB Update` (`MTG-DB\update.ps1`), deux fois par jour. |

Conséquence pratique : **un catalogue vide ou périmé ne se répare pas depuis ce dépôt.**
Il faut lancer `pull_catalogue.sh` (serveur) ou le pipeline MTG-DB (poste).

L'onglet **Catalogue** de `/admin` met ces deux gestes derrière un bouton, et
n'offre que ce que la machine sait faire — le tirage en ligne, l'import sur le
poste. Une action indisponible reste affichée avec son motif : savoir qu'elle
existe ailleurs vaut mieux que de la voir disparaître. Trois actions :

| Action | Où | Ce qu'elle fait |
|---|---|---|
| Tirer le catalogue partagé | serveur | `deploy/pull_catalogue.sh --yes`, quelques minutes |
| Compléter les jetons | poste | `MTG-DB/scripts/backfill_card_parts.py` : relit le dernier fichier Scryfall téléchargé et n'écrit que les liaisons carte → jeton manquantes, ~20 s |
| Import complet | poste | `MTG-DB/scripts/import_scryfall.py`, environ deux heures |

Une seule à la fois — elles écrivent dans les mêmes tables — et le journal du
sous-processus défile à l'écran. La tâche survit à la fermeture de l'onglet :
elle est reprise au vol à la réouverture.

**Les jetons viennent de la même source.** `scryfall_card_parts` traduit le champ
`all_parts` du bulk Scryfall : pour chaque carte, les jetons, emblèmes et moitiés
de fusion qu'elle met en jeu, désignés par l'impression exacte. C'est ce qui permet
de répondre « de quels jetons ai-je besoin pour jouer ce deck ? » sans deviner —
le texte d'oracle dit « create a 1/1 white Soldier creature token », il ne dit pas
lequel des trois jetons Soldat 1/1 blancs du catalogue est le bon. La table se
remplit au prochain import complet MTG-DB ; tant qu'elle est vide, l'onglet Jetons
d'un deck n'affiche rien.

Deux pièges à connaître :

- `pull_catalogue.sh` fait un `pg_dump --schema-only --clean --if-exists` : il **supprime
  et recrée** les tables du catalogue, séquences comprises. Tout ce qu'un script local
  aurait écrit entre deux tirages est perdu — c'est voulu, la source fait autorité.
- `mtgdb` est installé ici en copie, pas en éditable : un correctif poussé dans MTG-DB
  n'arrive qu'après `uv lock --upgrade-package mtgdb && uv sync`.

---

## 5. Analyse d'un deck

### Ce que renvoie « Améliorer »

**Fichier** : `src/manamind/recommandations.py`
**Route** : `GET /api/v2/decks/{deck_id}/recommendations`

Une seule réponse alimente les trois vues : `diagnostic`, `additions`, `cuts`, plus
`reference` (les decks auxquels on compare, et la confiance qu'ils méritent) et `rates`
(le taux de chaque carte du deck, que citent les fenêtres de l'analyse). Rien n'est
écrit : ni liste corrigée, ni échange proposé d'office.

La référence est l'ensemble des decks publics du même commandant. À moins de cinq
decks, on se rabat sur la paire que complète une carte de la liste, ou sur la moitié
d'une paire trop peu jouée, et la page le dit. Sans cela, aucun taux n'est montré.
Buylist, nouveautés et accueil suivent la même règle (`nom_des_statistiques`) : un deck
dont une seule moitié de paire est enregistrée y est comparé aux decks de la paire.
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
- Une donnée absente n'est pas un zéro : une carte trop récente pour les
  statistiques se dit « sans statistique ».
- **« Liée » veut dire « jouée dans le même type de decks »**, et rien de plus :
  `card_neighbors` vient d'un modèle qui rapproche les cartes aux contextes
  semblables, il ne compte pas les decks où deux cartes se trouvent ensemble.
  Aucune phrase ne dit « souvent jouée avec ».
- La réponse s'arrête aux 250 premières cartes (`AJOUTS_MAX`), sans jamais écarter
  une carte jouée par 20 % des decks ni une carte que le joueur possède ou suppose
  posséder : le filtre « Disponibles » n'en oublie donc aucune.
- **La liste s'ouvre sur toutes les cartes**, possédées ou non, d'où que l'on vienne.
  Seule l'entrée « Améliorer avec ma collection », dans le menu d'un deck, la limite à
  « Mes cartes ». Une carte inutilisée dont on suit le lien (`card=`) passe en tête.

### Cartes à retirer

Une carte rare n'est pas une mauvaise carte. `retraits` ne la désigne que si
plusieurs raisons convergent, et range les cartes en deux groupes : `candidate`
(« À examiner en premier ») et `uncertain` (« À regarder de près »). Pèsent en faveur
d'une carte ses liens avec le reste du deck, un combo connu, un thème que le deck joue
vraiment. Un deck incomplet, comparé à moins de 20 autres, ou fait pour plus de moitié
de cartes rares (`PART_ATYPIQUE`) ne reçoit aucune carte « à examiner en premier », sauf
celle que le format interdit.

Une carte solide n'est pas dans la liste : assez jouée ailleurs, assez liée au reste du
deck (`TENUE_SOLIDE`), ou moitié d'un combo complet. La plupart le sont. Elles sont
écartées avant tout calcul de raisons, et `cuts` ne les porte pas : il n'en reste que le
taux, dans `rates`.

Mesure de contrôle : 2,5 % des cartes choisies par un joueur sont classées « à
examiner en premier », contre 54,2 % des cartes étrangères glissées dans son deck.

### Analyse

La première vue d'« Améliorer » montre les chiffres sans les commenter : la courbe de
mana, les symboles, les sources, les terrains et le coût moyen, puis les quinze
catégories que jouent le plus les decks du commandant (`deck_categories.py`), chacune
avec le compte du deck, leur moyenne et ce qui manque. Chaque barre, chaque ligne ouvre
les cartes qu'elle compte. L'interaction (destruction ciblée, destruction de masse,
contresorts) se lit à part, quel que soit son rang : un deck qui n'en joue pas n'a pas à
la chercher.

`diagnostic_deck.py` donne les rôles, les terrains et les sources, avec ce à quoi ils se
comparent. La moyenne des autres decks **situe**, elle ne prescrit pas : aucune phrase
ne juge le deck. Neuf rôles (`roles_deck.py`) : pioche, accélération, interaction (qui
réunit destruction ciblée, destruction de masse et contresorts), protection, tuteurs,
récupération du cimetière. Ils reposent sur des listes de tags explicites : un tag
inconnu ne donne aucun rôle.

La moyenne d'un rôle est celle d'un deck de cent cartes, qui joue 64 sorts chez
presque tous les commandants (`SORTS`). Une liste publique sur cinq dépasse les cent
cartes : sans cette mise à l'échelle, la moyenne s'écartait de 7 % de celle des listes
de cent, contre 3 % désormais. Elle réduit, mais n'agrandit jamais : les decks d'un
commandant de terrains jouent moins de 64 sorts. Une liste en chantier, ou de plus de
110 cartes, se compare à proportion de ses sorts : la réponse porte alors `scaled`, et
la page le dit. Les catégories suivent la même mise à l'échelle (`echelle`).

Les repères de terrains et de sources viennent de decks complets de tous les
commandants (`REPERES_TERRAINS`, `REPERES_SOURCES`), selon le coût moyen des sorts et la
part de la couleur : les statistiques par commandant ne comptent pas les terrains de
base. Seule une couleur nettement sous son repère se signale.

### Bracket et combos

`deck_brackets` et `bracket_detail` (`deck_bracket.py`) sont les seuls points d'entrée
des écrans. Le bracket **estimé** est un plancher tiré de cinq critères (cartes
« Game Changer », mana rapide, destruction massive de terrains, tours
supplémentaires, combos à deux cartes) ; le bracket **déclaré** par le joueur
l'emporte à l'affichage, sans effacer l'estimation.

`combos.py` tient une copie locale des combos à deux cartes de **Commander
Spellbook** (tables `two_card_combos` et `combo_sync`) :

```powershell
.venv\Scripts\python.exe -m manamind.combos           # synchronise si la source a changé
.venv\Scripts\python.exe -m manamind.combos --force   # relit tout
```

- Même geste dans l'administration : « Mettre à jour les combos à deux cartes ».
  **À lancer une fois après la première mise en ligne** ; d'ici là, la fiche d'un deck
  affiche « Analyse indisponible », jamais « aucun combo ».
- Afficher un deck n'appelle aucun service et n'envoie de liste à personne.
- **Détecté** : mène à une victoire, une boucle ou un verrou sans rien demander de
  plus ; il fixe un bracket 4 au moins. **Possible** : demande autre chose, ou ne
  conclut pas ; il se signale sans relever le bracket.
- Conditions d'utilisation de la source : la citer, avec un lien, sur tout écran qui
  montre un combo, et ne pas vendre ses données.
- Limites : combos à trois cartes et combos à carte générique ne sont pas repris.

### Référentiels en mémoire

Le catalogue utile à l'analyse et les taux d'inclusion sont lus une fois au
démarrage, en tâche de fond (`recommandations.precharger`, environ 90 Mo), puis
relus chaque jour, sans faire attendre personne. Une analyse prend 0,1 s au lieu de
4,5 s, la recherche d'un commandant dans sa collection 0,1 s au lieu de 22 s.

### Moteur entraîné (« Deck Mentor IA »)

`POST /api/deck/analyze`, `GET /api/deck/explanation` et `POST /api/engine/start` sont
réservés aux administrateurs, **vérifiés par le serveur**. L'écran
(`static/js/moteur-ia.js`) s'ouvre depuis « Améliorer », et n'y paraît que pour eux.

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
buylist. Chaque page est un fichier HTML servi par `routers/pages.py` (ou `auth.py`
pour les comptes) avec `Cache-Control: no-cache, no-store, must-revalidate`.

| Route | Fichier servi | Rôle |
|---|---|---|
| `/` | `dashboard.html` | Accueil : la collection, les decks et la Buylist en trois cases, decks récents, ce qu'il y a à faire |
| `/collection` | `collection.html` | Collection : recherche, filtres, édition des exemplaires (`?edition=unknown` : éditions à préciser, `?game_changer=yes` : Game Changers, puis ceux que l'on n'a pas) |
| `/collection/ajout` | `collection_add.html` | Ajout par recherche illustrée (`?q=`) |
| `/collection/import` | `collection_import.html` | Import : déposer, vérifier, confirmer (`?type=deck` : vers un deck) |
| `/collection/boosters` | `collection_boosters.html` | Extensions ouvertes, cartes d'une extension (`?q=&scope=`) |
| `/collection/inutilisees` | `collection_unused.html` | Cartes qu'aucun deck ne cite (`?fit=decks` : celles qui iraient à un deck) |
| `/collection/themes`, `/collection/themes/{id}` | `collection_themes.html`, `collection_theme.html` | Collections à thème |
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
| `/admin` | `admin.html` | Administration ; `#catalogue`, `#comptes`, `#avis` |
| `/login`, `/register`, `/mot-de-passe`, `/mentions-legales` | `login.html`, `register.html`, `password.html`, `legal.html` | Comptes et pages légales |

`{autre adresse}` : `introuvable.html` pour un navigateur, une erreur JSON pour un script.

#### Adresses remplacées

Aucune adresse n'a été retirée : toutes redirigent, deck et filtres compris.

| Ancienne adresse | Mène à |
|---|---|
| `/decks/alleger`, `/deck-trim` | `/analyse#retirer` |
| `/decks/ameliorer`, `/deck-build` | `/analyse?own=mine#ajouter` |
| `/decks/analyse`, `/analyse/poussee`, `/deck-select` | `/analyse#analyse` |
| `/results`, `/deck-config`, `/deck-edit`, `/deck-moves`, `/commander-suggest`, `/commander-swap`, `/collection-manage`, `/collection-commanders` | leur équivalent actuel (`_LEGACY_REDIRECTS`) |

### Routes — API

Toute route vérifie la session ; une route d'administration vérifie en plus le rôle
(`Depends(require_admin)`). Masquer un lien dans la page ne protège rien.

#### Accueil et profil

| Méthode | Route | Description |
|---|---|---|
| GET | `/api/dashboard` | Decks récents, chiffres, étapes de l'installation, `collection_known`, `ready_decks` (ceux qui peuvent s'analyser) |
| GET | `/api/dashboard/actions` | Suggestions avec la collection, nouveautés, cartes inutilisées |
| GET | `/api/dashboard/shopping` | Nombre de cartes de la Buylist et illustration de la première ; `added` quand elle ne tient que des cartes ajoutées à la main, et `href` ouvre alors leur onglet |
| GET/PUT/DELETE | `/api/profile` | Profil (dont `onboarding_dismissed`), modification, suppression du compte |
| POST | `/api/profile/collection-checked` | Déclare la collection à jour |
| GET/PUT | `/api/profile/card-zoom` | Taille des vignettes |
| GET/POST | `/api/profile/recent-searches` | Dernières recherches de cartes |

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
| POST | `/api/v2/collection/items` | Ajout d'un exemplaire ou d'un lot (`entries`) |
| PATCH/DELETE | `/api/v2/collection/items/{id}` | Modification, suppression d'un exemplaire ; quantité de 0 à 9 999, un rangement ou une note envoyés vides s'effacent. Devenu pareil à une autre ligne, il la rejoint sans rien lui effacer |
| POST | `/api/v2/collection/adjust` | Un exemplaire de plus ou de moins, par nom (boutons + et −) ; `line`, la ligne touchée au geste précédent, est reprise d'abord, une ligne annotée en dernier |
| GET | `/api/v2/cards/suggest?q=` | Complétion : tolère accents, apostrophes, ligatures, noms français |
| POST | `/api/v2/cards/resolve` | Résout un lot de noms : image, prix, possession, statut |
| GET | `/api/v2/cards/{nom}/detail` | Fiche d'une carte ; `can_lead` : peut mener un deck ; `buylist` : les decks pour lesquels elle a été ajoutée à la Buylist, `null` si elle n'y est pas |
| POST/DELETE | `/api/v2/cards/{nom}/printing` | Édition préférée d'une carte |
| GET | `/api/v2/sets`, `/api/v2/sets/{code}/cards` | Extensions, et leurs cartes avec disponibilité |
| GET/POST | `/api/opened-sets` | Extensions que l'utilisateur dit avoir ouvertes |
| … | `/api/v2/themes…` | Collections à thème (liste, aperçu, édition, duplication, ajout à la Buylist) |

#### Import

| Méthode | Route | Description |
|---|---|---|
| POST | `/api/import/parse` | Lit une liste collée (`{ text }`, 2 Mo au plus) |
| POST | `/api/import/upload` | Lit un fichier déposé (5 Mo au plus) |
| POST | `/api/import/resolve` | Reconnaît les cartes et dresse le bilan (`deck.review`) |
| POST | `/api/import/confirm` | Écrit dans la collection, dans un nouveau deck, ou les deux |

Rien n'est écrit avant `/confirm`, qui rend les nombres **réellement** écrits. La page
tire une clé par liste (`import_key`) : un second envoi avec la même clé ne réécrit
rien et rend la première réponse. La même liste sous une autre clé répond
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
| GET | `/api/v2/decks/{id}` | Cartes d'un deck, disponibilité, bracket détaillé, combos |
| GET | `/api/v2/decks/{id}/recommendations` | Rôles, terrains et sources, ajouts, retraits (section 5) |
| GET | `/api/v2/decks/{id}/categories` | Les quinze catégories les plus jouées, et leurs cartes |
| GET | `/api/v2/decks/{id}/missing` | Cartes manquantes et coût : `card_name`, `quantity`, `unit_price`, `total_eur` |
| POST | `/api/v2/decks/{id}/bracket`, `/commander`, `/lead` | Bracket déclaré, commandant, carte illustrant le deck |
| GET/POST/DELETE | `/api/v2/decks/{id}/tokens…` | Jetons du deck, mis de côté ou manquants |
| POST | `/api/deck-card/add`, `/api/deck-card/remove` | Ajoute ou retire une carte **du deck** ; le dernier exemplaire du commandant ne se retire pas (400) |
| GET/DELETE | `/api/moxfield-decks…` | Liste courte des decks ; suppression (404 si le deck n'existe pas) |
| POST | `/api/deck-rename/{id}` | Renomme un deck |
| GET | `/api/deck-moves` | Cartes mieux placées dans un autre deck ; propose, ne déplace rien (`stats.dismissed` : propositions écartées) ; un commandant à moins de cinq decks publics n'y sert pas de repère |
| GET | `/api/precons`, POST `/api/precons/{id}/add` | Préconstruits, ajout au compte |
| GET | `/api/v2/stats/mana-curve?commander=` | Courbe et coût moyens des decks publics d'un commandant |
| GET | `/api/deck-trim?deck=` | Ancien calcul des retraits ; plus aucun écran ne l'appelle |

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

`/api/v2/buylist` (liste), `/new` (nouveautés), `/decks` (decks retenus), `/hidden` et
`/pinned` (cartes masquées, ajoutées à la main). Une seule lecture de `/api/v2/buylist`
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

`/api/admin/stats`, `/commanders`, `/scrape/*`, `/ml/retrain`, `/catalogue*` (dont la
mise à jour des combos), `/users*`, `/invitations*`, `/feedback*`.

#### Comptes

`/auth/register`, `/login`, `/logout`, `/me`, `/options`, `/password/forgot`,
`/password/reset`. L'adresse de retour (`?next=`) n'accepte qu'un chemin du site.
Une demande de nouveau mot de passe répond la même chose que l'adresse soit connue ou
non, et l'e-mail part après la réponse.

> **Supprimées (2026-12-31)**, sans appelant : `/api/dashboard/highlights`,
> `/api/card-source`, `/api/card-in-decks`.

### Erreurs

`routers/erreurs.py` : 404, 405, 422, 429 et 500 répondent en français, au même format
(`{ "error": …, "detail": … }`).

### Migrations au démarrage

`start.py` et `server.py` lancent `alembic upgrade head`. Une base qui porte une révision
inconnue du code empêche le démarrage : revenir à une version antérieure du code demande
d'abord un `alembic downgrade`.

---

## 7. Decks et origine Moxfield

Les decks d'un compte vivent en base : `user_moxfield_decks` (un deck par ligne) et
`user_deck_cards` (ses cartes). Leur nom vient des débuts du projet, quand les listes
arrivaient de Moxfield : **tout deck y est rangé**, qu'il soit importé, créé à la main
ou tiré d'un préconstruit. `src/manamind/user_decks.py` en est le seul écrivain.

- Une liste s'importe par fichier ou par copier-coller (section 6, « Import »).
  L'application n'interroge pas Moxfield pour les decks d'un utilisateur.
- Un deck peut n'avoir **aucun commandant** (`commander` vaut alors `NULL`). Il
  accepte des cartes, mais n'est comparé à aucun autre.
- `src/manamind/moxfield_scraper/` collecte, depuis l'administration, les decks publics
  dont sortent les statistiques. Le serveur en ligne ne collecte rien.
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
| `static/js/themes.js` | Collections à thème |
| `static/js/compte.js`, `static/css/compte.css` | Connexion, inscription, mot de passe : pages hors de la coquille |
| `static/js/sw.js` | Service worker : réseau d’abord, toujours ; le cache ne sert que hors ligne. Changer `VERSION` quand un fichier du socle disparaît |

`MM.boot({ title, nav, section, sub, back, actions })` construit la coquille autour de `#page`. Toute page nouvelle se réduit à un `#page` et un appel à `MM.boot`.

### Navigation

Cinq destinations (Accueil, Ma collection, Mes decks, Améliorer, Buylist), puis une rubrique « Découvrir ». Le menu se décrit une fois dans `mm.js` : `NAV_GROUPS` pour la barre latérale, `SECTIONS` pour les vues d'une rubrique (affichées en tête de page), la barre du bas pour le téléphone.

- `nav` désigne l'entrée active, `sub` la vue ; `section` ne se donne que si la page montre les vues d'une autre rubrique que la sienne.
- Une entrée `admin: true` ne s'affiche qu'à un administrateur. **La route vérifie elle-même le rôle** : masquer un lien ne protège rien.
- Le profil porte ce qui n'est pas une destination : avis, soutien, mentions légales. Au téléphone, il s'ouvre depuis l'en-tête.
- Toute adresse remplacée garde une redirection dans `routers/pages.py`. `tests/test_navigation.py` relève les adresses écrites dans le front et échoue sur un lien mort, un appel sans route ou une clé de menu inconnue.

### Vignettes

`MM.cardTile(item, { variant, … })` est le seul dessin d'une carte. La variante dit à quoi sert l'écran :

| `variant` | Écrans | Ce qu'elle montre d'abord | Ce que règlent + et − |
|---|---|---|---|
| `collection` | collection, ajout, thèmes, inutilisées | édition, prix | **Ma collection** |
| `deck` | fiche et création d'un deck | quantité dans le deck, ce qui lui manque | **Ce deck** |
| `analysis` | améliorer, déplacements | popularité, motif principal | rien : une action, « Ajouter au deck » ou « Retirer du deck » |
| `buy` | Buylist | prix, commandants concernés | rien : « Acheter » |
| `discover` | commandants, cartes inutilisées | affinité | rien : l'action d'exploration |

- **Une action dominante par vignette** ; les autres dans le menu « … » (feuille au téléphone).
- **Rien n'est écrit sous une carte que l'on a**, libre ou déjà utilisée : son statut allongeait chaque vignette. L'illustration ne signale que ce qui demande l'attention : « À vérifier » partout, « Non possédée » ou « 1 possédée sur 2 » là où l'on compose un deck (variantes `deck` et `analysis`), sauf `gap: false` quand l'écran le dit déjà. Les filtres et la fiche d'une carte gardent tout le reste.
- **Un Game Changer porte une pastille « GC »**, au coin de l'illustration, sous le bandeau du nom. `MM.img.frame` la pose dès que la carte a `game_changer` : toute route qui rend des cartes à dessiner donne ce champ. Quand l'image est trop petite (vue en liste de la collection, suggestions de saisie, « Cette session », lignes d'un import, deck en création, combos, remplacements du moteur), elle suit le nom, par `MM.gameChanger`. Seul le choix d'une édition s'en passe : la carte y est déjà nommée au-dessus.
- Le réglage nomme toujours sa destination, à l'écran et pour les lecteurs d'écran (« Ajouter un exemplaire de Sol Ring à ma collection »).
- Une seule écoute, dans le socle, fait l'appel, met à jour toutes les vignettes de la carte et émet `mm:card-change`. Une page n'applique jamais elle-même la différence.
- Sur une page qui propose des cartes pour plusieurs decks (accueil, nouveautés, cartes inutilisées), l'option `deck` dit pour lequel : la fiche s'ouvre pour lui.
- `MM.cardTile` lève une erreur si la variante manque : une vignette sans variante perdrait ses boutons en silence.

### Disponibilité

Le statut d'une carte se décide **une seule fois**, dans `src/manamind/disponibilite.py` :

| Statut | Affichage | Règle |
|---|---|---|
| `free` | Disponible | possédée, et un exemplaire au moins n'est cité par aucun deck |
| `taken` | Déjà utilisée | possédée, mais les decks citent tous les exemplaires |
| `assumed` | À vérifier | non enregistrée, commune ou peu commune d'une extension ouverte |
| `missing` | Non possédée | aucun exemplaire |
| `unknown` | Collection non renseignée | collection vide : on ne sait rien, et on ne l'affirme pas |

Une carte citée par un deck en engage autant d'exemplaires que sa liste en compte. S'y ajoutent « Dans ce deck » et « Édition à préciser », qui complètent un statut sans le remplacer. Côté serveur, `Inventaire.charger(session, user_id)` lit la collection, les decks et les extensions ouvertes en trois requêtes ; `completer(cartes)` pose les champs `owned, used, free, opened, unknown_printing, deck_count, status`. Côté page, `MM.availability` leur donne leurs mots, leur pictogramme et leur couleur. Une carte supposée n'est **jamais** présentée comme possédée.

Un nom de carte recto verso s'écrit de trois façons : « A // B » dans le catalogue, « A » dans les statistiques et beaucoup de listes, « A / B » dans certains exports. `cle` (Python) et `cle_sql` (SQL) les ramènent à la face avant, `nom_sql` au nom entier du catalogue. Comparer deux `mm_normalize_name()` ne suffit pas : une carte notée « A / B » passait pour inconnue.

### Filtres

`MM.filters({ panel, trigger, recap, active, reset, count })` : panneau en place sur ordinateur, feuille inférieure au téléphone, avec le nombre de filtres actifs, leur rappel, « Réinitialiser » et « Afficher N cartes ». Le rappel se place après le panneau : au-dessus, il repoussait les réglages sous la souris. `MM.urlState` écrit les filtres dans l'adresse ; `MM.place` retrouve la liste et la position par « Précédent ».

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
- **Accueil** : la collection, les decks et la Buylist en trois cases, les decks récents, puis ce qu'il y a à faire. Chaque nombre est celui de la page qu'il ouvre ; une section vide disparaît. Tant qu'il manque des cartes ou des decks, une invitation tient la place des trois cases.
- **Ma collection** : sous le nombre d'exemplaires, celui des éditions à préciser ouvre leur liste ; passé trente jours sans ajout, un rappel propose d'ajouter des cartes ou de confirmer qu'elle est à jour. Parmi les filtres, « Game Changers » ne garde que les cartes à pastille « GC » ; sous la dernière, ceux que l'on n'a pas se montrent grisés, et leur « + » les ajoute. Les autres filtres, la recherche et le tri valent pour les deux ; une finition, « À préciser », « Disponible » ou « Déjà utilisée » ne décrivent que ce que l'on a.
- **Améliorer** : Analyse, Cartes à ajouter, Cartes à retirer, Nouveautés, Optimiser entre mes decks. Une carte à la fois, jamais d'échange automatique ni de validation en lot.
- **Trouver un commandant** : avec ma collection, depuis une carte, depuis un deck.
- **Terminer le deck** (`/decks/nouveau?deck=`) : « Vos cartes » (un exemplaire est libre), « À vérifier » (supposées par une extension ouverte), « Dans vos decks », « À acheter ». Une carte déjà dans le deck n'est dans aucune.
- **Fiche d'un deck** : la liste des cartes et les jetons qu'elles mettent en jeu. Les jetons vivent dans `user_deck_tokens` et n'entrent ni dans le compte de cartes, ni dans la courbe, ni dans la valeur.

### Direction artistique

Interface sombre où l'illustration des cartes porte la couleur ; le chrome reste neutre. Typographie Marcellus (titres) et Inter (données). Les visuels d'ambiance utilisent le cadrage `art_crop` de Scryfall, dérivé de l'URL d'image en remplaçant `/normal/` par `/art_crop/`.

---

## 8. Dataset de decklists

### Structure

- **Dossier** : `data/Decklists/<Commandant>/` — un sous-dossier par commandant
- **Format CSV** : séparateur `;`, colonnes `Card Name`, `Quantity`, `Commander` (`YES`/`NO`)
- **Volume** : 36 443 decklists valides, 34 commandants, 25 130 cartes uniques

### Commandants disponibles (34)

Aesi, Atraxa, Brago, Captain N'ghathrod, Chulane, Edgar Markov, Eluge, Feather, Galadriel, Isshin, Kaalia, Korvold, Krenko, Kyler, Lathril, Meren, Miirym, Muldrotha, Nekusar, Omnath, Orah, Pantlaza, Prosper, Selvala, Shadowfax, Tatyova, Teysa Karlov, The Ur-Dragon, Urza Chief Artificer, Voja, Wilhelt, Yuriko, Zimone and Dina, Zurgo Helmsmasher

### Normalisation des commandants

- **Fichier** : `data/commander_aliases.json` (44 entrées → 34 noms canoniques)
- Mappe les variantes (underscores, apostrophes) vers le nom canonique
- Tout nom absent = parasite ignoré silencieusement
- **Ne jamais modifier** les noms de dossiers sans mettre à jour ce fichier
- Ajout d'un commandant : créer le sous-dossier dans `data/Decklists/` + entrée dans `commander_aliases.json` + relancer `compute_deck_stats.py` pour mettre à jour la DB

### Format decklist utilisateur (texte)

```
1 Elvish Mystic
1 Llanowar Elves
...

1 Lathril, Blade of the Elves
```

Règles : quantité + espace + nom, commandant = dernière section séparée par une ligne vide.

---

## 9. Scripts de statistiques

### `compute_deck_stats.py` — stats brutes

Calcule les statistiques d'inclusion depuis les CSV et les persiste en PostgreSQL. Streaming (une deck à la fois) — scalable à 100k+ decklists.

```powershell
uv run python scripts/compute_deck_stats.py              # DB uniquement (défaut)
uv run python scripts/compute_deck_stats.py --db-only    # DB seulement (explicite)
uv run python scripts/compute_deck_stats.py --top 200    # top 200 au lieu de 100
```

**Sortie** : écriture directe en base PostgreSQL — TRUNCATE + bulk INSERT par batches de 2 000.

Résultat actuel : 25 130 lignes dans `deck_stat_global`, 120 799 dans `deck_stat_commander`.

### `compute_commander_tfidf.py` — profils TF-IDF

Lit la DB et génère les profils TF-IDF par commandant. Dépend de `deck_stat_commander` et `deck_stat_global`.

```powershell
uv run python scripts/compute_commander_tfidf.py
```

**Formules :**
- `TF(card, commander) = inclusion_rate / 100`
- `IDF(card) = log(nb_commandants / nb_commandants_jouant_la_carte)` — déjà calculé dans `deck_stat_global`
- `TF-IDF = TF × IDF`
- `TF-IDF normalisé = TF-IDF / max(TF-IDF du commandant)` → score entre 0 et 1

**Sorties dans `data/stats/` :**

| Fichier | Contenu |
|---|---|
| `commander_tfidf.csv` | Toutes les 120 799 paires (commander, carte) avec scores |
| `commander_profiles/<slug>.csv` | Top 500 cartes TF-IDF par commandant |
| `commander_profiles_json/<slug>.json` | Top 20 cartes en JSON par commandant |
| `commander_summary.csv` | Résumé par commandant (deck_count, top_card, mean/max tfidf) |
| `commander_top_signatures.csv` | Top 20 cartes signatures pour les 34 commandants |

**Exemple — Galadriel, Light of Valinor (top 5) :**

| Carte | Inclusion | IDF | TF-IDF | Norm |
|---|---|---|---|---|
| Spara's Headquarters | 47.87% | 1.58 | 0.757 | 1.00 |
| Elrond, Master of Healing | 35.08% | 2.14 | 0.751 | 0.99 |
| Rejuvenating Springs | 60.40% | 1.22 | 0.739 | 0.98 |
| Galadhrim Brigade | 45.11% | 1.58 | 0.713 | 0.94 |
| Seaside Citadel | 36.81% | 1.92 | 0.706 | 0.93 |

> Sol Ring et les autres staples universels ont un IDF très faible → descendent dans le classement malgré un inclusion_rate élevé.

---

## 10. Script `build_card2vec.py` — Card2Vec

Entraîne un modèle Word2Vec sur les 36 443 decklists. Chaque deck = une phrase, chaque carte = un mot.

```powershell
uv run python scripts/build_card2vec.py
# ~5-10 min selon le CPU
```

### Hyperparamètres

| Paramètre | Valeur | Raison |
|---|---|---|
| `vector_size` | 128 | Compromis expressivité / taille |
| `window` | 10 | Large pour capturer la synergie globale d'un deck |
| `min_count` | 5 | Ignorer les cartes présentes dans moins de 5 decks |
| `sg` | 1 | Skip-Gram (meilleur sur vocabulaires avec mots rares) |
| `negative` | 10 | Negative sampling |
| `sample` | 1e-4 | Sous-échantillonnage des staples ultra-fréquents (Sol Ring…) |
| `epochs` | 10 | |

### Sorties dans `data/embeddings/`

| Fichier | Contenu |
|---|---|
| `card2vec.model` | Modèle Gensim complet (`Word2Vec.load(path)`) |
| `card_embeddings.npy` | Matrice float32 (16 040 × 128), triée alphabétiquement par token |
| `card_embeddings.csv` | card_name + 128 colonnes `v0`…`v127` |
| `card_index.json` | `{ card_name: index }` pour indexer `.npy` |
| `token_to_name.json` | `{ token_normalisé: nom_original }` — nécessaire pour l'affichage |
| `card_neighbors.csv` | 20 voisins cosinus par carte (16 040 × 20 lignes) |
| `commander_embeddings.npy` | Vecteurs commandants pondérés TF-IDF (34 × 128) |
| `commander_embeddings.json` | `{ commander: [float × 128], commander_to_index: {...} }` |

### Utilisation de `nearest_neighbors`

```python
from gensim.models import Word2Vec
import json

model = Word2Vec.load("data/embeddings/card2vec.model")
token_to_name = json.loads(open("data/embeddings/token_to_name.json").read())

# depuis scripts/build_card2vec.py
from scripts.build_card2vec import nearest_neighbors
neighbors = nearest_neighbors("Cultivate", model, token_to_name, top_n=10)
# → [("Kodama's Reach", 0.92), ("Farseek", 0.89), ...]
```

### Commander Embedding pondéré TF-IDF

```
v(commander) = Σ tfidf_norm(card, commander) × v(card)
               ─────────────────────────────────────────
                       Σ tfidf_norm(card, commander)
```

Produit un vecteur par commandant dans le même espace que les cartes — permet de calculer la proximité commandant ↔ carte sans entraînement supplémentaire.

### Pipeline complet (ordre d'exécution)

Le bouton « Lancer le réentraînement » de la page Administration enchaîne tout,
sur le poste de travail :

```powershell
# 1. Statistiques par commandant et globales (deck_cards → deck_stat_*)
.venv\Scripts\python.exe scripts/mox_to_stats.py

# 2. Profils TF-IDF (lit la DB)
.venv\Scripts\python.exe scripts/compute_commander_tfidf.py

# 3. Modèles : Card2Vec, voisins, commandants, familles de cartes, XGBoost
#    (lit deck_cards, ~1 h ; --commanders 30 --dry-run pour un essai rapide)
.venv\Scripts\python.exe scripts/retrain_models.py

# 4. Publication (tables + modèles modifiés)
bash deploy/publier.sh --yes
```

`retrain_models.py` calcule tout dans `data/retrain_work/` et ne remplace rien
avant la fin. Il refuse un modèle trop gros pour le serveur en ligne (plus de
80 000 cartes, 10 000 commandants ou 150 Mo de fichiers chargés) ou moins bon
(R² sous 0,5 sur des commandants non vus) : l'ancien reste alors en place. Ce
qu'il remplace est sauvegardé dans `data/models_backup/<date>/`, tables
`card_clusters_global` et `card_neighbors` comprises.

Les familles de cartes (`cluster_annotations.json`, `cluster_taxonomy.json`)
gardent leurs numéros et leurs noms : leur centre est recalculé dans le nouvel
espace et les cartes nouvelles y sont rangées. Refaire les familles elles-mêmes
(`cluster_cards.py`, puis annotation) reste un travail manuel.

`build_card2vec.py`, `build_ml_dataset.py` et `evaluate_models.py` lisent
l'ancien corpus CSV et servent à l'analyse, plus à la production.

---

## 11. Package MTG-DB

Les modèles SQLAlchemy et migrations Alembic sont dans un package Python séparé, partagé entre ManaMind et MTG-TRADE-FAB.

- **Repo** : https://github.com/Middel7/MTG-DB
- **Installation** : via `pyproject.toml` → `mtgdb @ git+https://github.com/Middel7/MTG-DB.git`

ManaMind ne définit **aucun modèle DB en propre**. Tous les fichiers `src/manamind/db/` sont des re-exports depuis `mtgdb`. Pour modifier le schéma : modifier dans MTG-DB, committer, pusher, puis `uv lock --upgrade-package mtgdb` dans ManaMind.

### Structure de mtgdb

```
MTG-DB/src/mtgdb/db/
├── base.py          ← DeclarativeBase (Base)
├── engine.py        ← SessionLocal, DATABASE_URL, get_db, check_connection
└── models/
    ├── card.py                      ← scryfall_cards
    ├── card_face.py                 ← scryfall_card_faces
    ├── card_printing.py             ← scryfall_card_printings
    ├── card_price.py                ← scryfall_card_prices
    ├── card_tag.py                  ← scryfall_card_tags
    ├── mtg_set.py                   ← scryfall_mtg_sets
    ├── import_run.py                ← import_runs
    └── deck_stats.py                ← deck_stat_global, deck_stat_commander
```

### Migrations Alembic

Celles du **catalogue** sont gérées dans MTG-DB, et nulle part ailleurs. Les tables propres à ManaMind (comptes, collections, decks, combos…) ont les leurs ici, dans `alembic/versions/` : `alembic/env.py` (`MANAMIND_TABLES`) dit lesquelles, pour qu'une migration automatique ne touche jamais au catalogue partagé. Chaîne de MTG-DB :

```
392e971f (init) → ... → 20260620_add_scryfall_card_tags → 20260620_add_deck_stats_tables (HEAD)
```

```powershell
# Appliquer toutes les migrations (depuis MTG-DB)
cd c:\Users\fabie\Documents\GitHub\MTG-DB
alembic upgrade head
```

---

## 12. Base de données PostgreSQL

### Installation et configuration

**Option A — Installateur Windows**
1. Télécharger sur https://www.postgresql.org/download/windows/
2. Installer, retenir le mot de passe `postgres`

**Option B — Docker**
```powershell
docker run --name manamind-postgres `
  -e POSTGRES_USER=manamind `
  -e POSTGRES_PASSWORD=manamind `
  -e POSTGRES_DB=manamind `
  -p 5432:5432 -d postgres:16
```

**Créer la base et l'utilisateur :**
```sql
CREATE USER manamind WITH PASSWORD 'motdepasse';
CREATE DATABASE manamind OWNER manamind;
GRANT ALL PRIVILEGES ON DATABASE manamind TO manamind;
```

**Fichier `.env` à la racine :**
```
DATABASE_URL=postgresql://manamind:motdepasse@localhost:5432/manamind
```

Si `.env` est absent : `SessionLocal = None`, les routes `/api/cards/search` retournent HTTP 503.

**Vérifier la connexion :**
```powershell
uv run python -c "from src.manamind.db.engine import check_connection; print(check_connection())"
```

### Import des données Scryfall

```powershell
# Depuis le repo MTG-DB :
cd c:\Users\fabie\Documents\GitHub\MTG-DB
uv run python scripts/import_scryfall.py          # Import standard (~5-10 min)
uv run python scripts/import_scryfall.py --force  # Force re-téléchargement
uv run python scripts/import_scryfall.py --dry-run # Simulation sans DB
```

L'import est idempotent : `ON CONFLICT DO UPDATE` pour les cartes, `ON CONFLICT DO NOTHING` pour les prix.

**Volumes attendus après import :**

| Table | Lignes |
|---|---|
| `scryfall_cards` | ~30 000 |
| `scryfall_card_faces` | ~20 000 |
| `scryfall_card_printings` | ~30 000 |
| `scryfall_mtg_sets` | ~900 |
| `scryfall_card_prices` | ~90 000 |
| `deck_stat_global` | 25 130 |
| `deck_stat_commander` | 120 799 |

**Valider la base :**
```powershell
uv run python scripts/validate_mtg_cards_db.py
```

### Résolution des problèmes courants

| Problème | Solution |
|---|---|
| `could not connect to server` | Démarrer PostgreSQL ou le container Docker |
| `password authentication failed` | Vérifier `DATABASE_URL` dans `.env` |
| `database "manamind" does not exist` | Recréer la base (étape ci-dessus) |
| `ModuleNotFoundError: psycopg2` | `uv sync` |
| `DATABASE_URL absente` | Copier `.env.example` en `.env` |

---

## 13. Schéma de la base de données

```
scryfall_mtg_sets
  code (PK)
    ▲
    │ set_code (FK, SET NULL)
    │
scryfall_cards ◄────────────── scryfall_card_printings ◄──── scryfall_card_prices
  id (PK)                         id (PK)                       id (PK)
  oracle_id (UNIQUE)               scryfall_id (UNIQUE)          printing_id (FK)
  name / normalized_name           oracle_id                     source / currency
  mana_cost / mana_value           card_id (FK)                  price_type / price
  type_line / oracle_text          set_code (FK)                 date
  colors [] / color_identity []    rarity / image_normal
  keywords [] / legal_commander    scryfall_uri
  edhrec_rank / game_changer
    │
    └── scryfall_card_faces (cascade delete)
          face_name / mana_cost / oracle_text / image_normal

import_runs         (standalone — audit des imports Scryfall)
deck_stat_global    (standalone — fréquence globale des cartes)
deck_stat_commander (standalone — taux d'inclusion par commandant)
deck_stat_commander_curve (standalone — courbe de mana moyenne par commandant)
```

### `deck_stat_global`

| Colonne | Type | Description |
|---|---|---|
| `card_name` | TEXT UNIQUE | Nom de la carte |
| `decks_count` | BIGINT | Nb de decks distincts contenant la carte |
| `total_decks` | BIGINT | Nb total de decks dans le dataset |
| `global_frequency` | FLOAT | `decks_count / total_decks × 100` |
| `commanders_count` | INTEGER | Nb de commandants distincts jouant la carte |
| `idf` | FLOAT | `log(nb_commandants / commanders_count)` |
| `computed_at` | TIMESTAMPTZ | Date du dernier calcul |

### `deck_stat_commander`

| Colonne | Type | Description |
|---|---|---|
| `commander` | VARCHAR(255) | Nom canonique du commandant |
| `card_name` | TEXT | Nom de la carte |
| `decks_with_card` | INTEGER | Nb de decks de CE commandant contenant la carte |
| `total_decks` | INTEGER | Nb total de decks pour CE commandant |
| `inclusion_rate` | FLOAT | `decks_with_card / total_decks × 100` |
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
enregistré (~0,1 s) — et `scripts/mox_to_stats.py` la réécrit après chaque scrape,
en même temps que `deck_stat_commander`.

Un recalcul complet dure une vingtaine de minutes, pendant lesquelles le site lit ces
deux tables : il remplace donc les commandants un à un, et ne retire qu'à la fin ceux
qui n'ont plus de deck. Si `deck_cards` est vide, il s'arrête : rien n'est retiré.

### Tables de ManaMind ajoutées le 2026-12-30

Elles appartiennent au rôle `manamind` et sont créées par les migrations de ce dépôt.

| Table | Migration | Contenu |
|---|---|---|
| `user_import_receipts` | `20261230_import_receipts` | Une ligne par import confirmé (`user_id`, `import_key`, `fingerprint`, `result`), purgée après 30 jours : le même import envoyé deux fois n'est écrit qu'une |
| `two_card_combos` | `20261230_two_card_combos` | Combos à deux cartes de Commander Spellbook : les deux cartes et l'éventuel commandant exigé (`oracle_id`), leur nature, leurs conditions, leurs effets |
| `combo_sync` | `20261230_two_card_combos` | Une seule ligne : version et date de la dernière synchronisation. Vide, l'analyse se dit indisponible |

`two_card_combos` n'a pas de clé étrangère vers `scryfall_cards` : le serveur supprime et
recrée cette table en rafraîchissant le catalogue. `user_import_receipts` est protégée de la
publication des statistiques (`PROTECTED_TABLES`, `deploy/push_manamind_data.sh`) ; les
combos n'y figurent pas non plus : chaque machine synchronise les siens.

### Requêtes types (SQLAlchemy)

```python
# Recherche de cartes par nom
stmt = select(Card).where(Card.name.ilike(f"%{query}%")).order_by(Card.edhrec_rank.asc().nulls_last()).limit(100)

# Prix EUR le plus récent
stmt = select(CardPrice.price).join(CardPrinting).where(
    CardPrinting.card_id == card_id,
    CardPrice.currency == "eur",
    CardPrice.price_type == "regular",
).order_by(CardPrice.date.desc()).limit(1)

# Cartes légales Commander d'une identité couleur
stmt = select(Card).where(
    Card.legal_commander == True,
    Card.color_identity.contained_by(["W", "U"]),
).order_by(Card.edhrec_rank.asc().nulls_last())
```

### Partage de la base entre projets

La base ne contient que des données MTG — aucune logique applicative propre à ManaMind. N'importe quel autre projet peut s'y connecter.

| Option | Quand |
|---|---|
| Python + SQLAlchemy | Accès complet, copier les modèles ou utiliser `MetaData.reflect()` |
| Autre langage | Connexion PostgreSQL native (attention aux colonnes `text[]`) |
| API REST | `GET /api/cards/search?q=...` si le serveur tourne |

---

## 14. Standards de développement

### Code

- Type hints obligatoires sur toutes les fonctions publiques
- Formatage : `ruff check --fix src/ && ruff format src/` (line-length=100)
- Logs informatifs à chaque étape importante (`import logging`)
- Un fichier = une responsabilité principale

### Sécurité

- `.env` jamais commité
- Encodage UTF-8 partout (`utf-8-sig` pour les fichiers Windows)
- Requêtes paramétrées SQLAlchemy (pas de concaténation SQL)

### Architecture DB

- Ne jamais modifier les modèles DB dans ManaMind → modifier dans MTG-DB
- Les migrations du catalogue sont dans MTG-DB ; celles des tables de ManaMind, dans `alembic/versions/`. Une table nouvelle s'ajoute à `MANAMIND_TABLES` (`alembic/env.py`) et, si elle porte des données de comptes, à `PROTECTED_TABLES` (`deploy/push_manamind_data.sh`)
- Ne jamais `pip install mtgdb` → utiliser la dépendance git dans `pyproject.toml`

---

## 15. Commandes utiles

```powershell
# Démarrer le serveur
.venv\Scripts\python.exe start.py

# Lancer les tests (les deux parties sont indépendantes)
.venv\Scripts\python.exe -m pytest tests --ignore=tests/moxfield_scraper   # ~4 s
.venv\Scripts\python.exe -m pytest tests/moxfield_scraper                  # crée puis supprime un schéma PostgreSQL

# Mettre à jour les combos à deux cartes
.venv\Scripts\python.exe -m manamind.combos

# Mettre à jour les préconstruits
.venv\Scripts\python.exe -m manamind.precons

# Valider la base de données
.venv\Scripts\python.exe scripts/validate_mtg_cards_db.py

# Mettre à jour mtgdb après un push dans MTG-DB
uv lock --upgrade-package mtgdb
uv sync

# Appliquer les migrations de ManaMind
.venv\Scripts\python.exe -m alembic upgrade head

# Vérifier le linting
ruff check src/
ruff format src/
```

---

## 16. Historique des changements majeurs

### 2027-01-02

**Les Game Changers que l'on n'a pas** — sous le filtre « Game Changers » de « Ma
collection », la liste reste la même ; dessous, ceux qui manquent se montrent grisés, avec
leur nombre. Le « + » leur rend leurs couleurs sur place ; un Game Changer retiré de la liste
les rejoint. En vue « Liste », les cartes que l'on n'a pas se lisent en lignes, comme les
autres, y compris sous une recherche.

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
rétro-remplie ; les doublons ont été fusionnés (4 408 lignes → 2 176
exemplaires, total d'exemplaires inchangé). Les analyses continuent d'agréger
par nom de carte.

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

Faits depuis la version précédente de cette liste : les recommandations lisent
`deck_stat_commander` (section 5), le modèle XGBoost tourne dans le serveur, et
l'interface a ses filtres par rôle et sa version mobile.

1. **Génération automatique des archétypes** — clustering sur `commander_tfidf.csv` (k-means ou HDBSCAN).
2. **Dataset** — ajouter de nouveaux commandants, rafraîchir automatiquement les sources.
3. **Combos** — les combos à trois cartes, et les prérequis encore affichés en anglais.
