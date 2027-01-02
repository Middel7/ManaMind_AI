# Prompt de challenge qualité — ManaMind AI

> À copier-coller tel quel dans ChatGPT. Le but n'est pas d'obtenir un résumé
> du projet, mais une contradiction argumentée sur sa qualité technique.
> État des lieux relevé le 2027-01-02 sur la branche `main`.

---

## Rôle que tu dois tenir

Tu es un architecte logiciel senior chargé d'un audit contradictoire. Le projet
ci-dessous est décrit par l'équipe qui l'a écrit : considère cette description
comme le point de vue de l'accusé, pas comme la vérité. Ton travail est de
produire les questions et les objections qui feraient mal en revue
d'architecture, puis de les hiérarchiser.

Tu n'as pas accès au dépôt. Tu ne peux donc pas vérifier : formule tes attaques
sous forme d'hypothèses de défaillance falsifiables, chacune assortie du test ou
de la commande qui permettrait de la confirmer ou de l'infirmer.

---

## 1. Ce que fait le produit

Application web de gestion de collection et de decks Magic: The Gathering, format
Commander/EDH, à usage privé (quelques utilisateurs ; inscription sur invitation,
ou libre et plafonnée si une variable d'environnement l'ouvre).

Fonctions :
- gérer une collection physique, exemplaire par exemplaire (édition, numéro de
  collecteur, finition, langue, état, rangement) ;
- importer une collection ou un deck (fichier ou texte, plusieurs formats) ;
- suivre ses decks, leur taux de possession, leur coût de complétion ;
- analyser un deck et proposer des cartes à ajouter ou à retirer, avec la raison
  de chacune, à partir de statistiques d'inclusion calculées sur plus de 800 000
  decks publics ;
- repérer les combos à deux cartes et estimer le bracket d'un deck ;
- trouver un commandant : pour une carte, avec sa collection, ou en remplacement
  de celui d'un deck ;
- tenir une liste d'achats (« Buylist »), repérer les cartes inutilisées et celles
  qui serviraient mieux dans un autre deck ;
- un écran d'administration (collecte, statistiques, catalogue, comptes, avis).

Équipe : un développeur, assisté d'agents LLM. Plus de 600 commits et près de
200 fusions.

---

## 2. Chiffres du dépôt (mesurés, pas estimés)

| Mesure | Valeur |
|---|---|
| Fichiers Python | un peu plus de 200, migrations comprises |
| Lignes Python (`src/` + `scripts/` + `tests/`) | environ 45 000, dont 10 500 de tests |
| Endpoints HTTP (décorateurs `@router.*`) | près de 180, répartis sur 17 routers |
| Pages HTML servies | 27 fichiers, environ 14 000 lignes |
| JS partagé | `static/js/mm.js`, 4 300 lignes, et six fichiers plus petits (1 750 lignes) |
| CSS | `app.css` 2 800 lignes, `compte.css` 300, `tokens.css` 130 |
| Migrations Alembic dans ce dépôt | près de 50 |
| Tests | plus de 1 300, tous verts, moins de 10 s d'exécution |
| Violations `ruff check .` | près de 3 000 (dont 977 `ANN001`, 873 `ANN201`, 458 `E501`, 101 `I001`, 34 `F401`) |
| Intégration continue | GitHub Actions : tests puis mise en ligne, à chaque fusion dans `main` |
| Hook pre-commit | déclaré en dépendance dev, aucun `.pre-commit-config.yaml` |
| Mesure de couverture | aucune |

Les plus gros fichiers applicatifs : `scripts/deck_improver.py` (1 600 l.),
`deck_detail.html` (1 500 l.), `admin.html` (1 400 l.),
`src/manamind/collection_store.py` (1 350 l.), `collection_import.html`
(1 250 l.), `src/manamind/recommandations.py` (1 150 l.),
`src/manamind/routers/decks_v2.py` (1 150 l.), `src/manamind/combos.py` (1 100 l.).

---

## 3. Stack

- Python 3.12 (`requires-python = ">=3.12,<3.13"`).
- FastAPI + Uvicorn, point d'entrée `server.py` à la racine (pas un package).
- `uv` comme gestionnaire de dépendances, `uv.lock` commité. `pip` proscrit.
- PostgreSQL, SQLAlchemy 2.0, Alembic.
- Les modèles ORM vivent dans un package externe `mtgdb`, installé depuis un
  dépôt GitHub (`mtgdb @ git+https://github.com/Middel7/MTG-DB.git`), partagé
  avec un autre projet. `src/manamind/db/` n'est qu'un ré-export, qui recrée
  toutefois l'engine avec un pool explicite (`pool_size=5`, `max_overflow=10`,
  `pool_recycle=1800`, `pool_pre_ping=True`).
- Auth : `python-jose` (JWT) + `bcrypt`, `slowapi` pour le rate limiting,
  `sentry-sdk` optionnel.
- Groupes de dépendances : le serveur n'embarque que FastAPI + DB + auth ;
  `analyze` (numpy/pandas/scikit-learn/xgboost) est installé en production car
  le moteur IA en dépend ; `ml` (torch, sentence-transformers, gensim,
  shap, umap, hdbscan) et `scrape` (Playwright) restent sur le poste de travail.
- Front : aucun framework, aucun bundler, aucun `package.json`. HTML statiques +
  un socle maison `MM.boot()` dans `mm.js`. Node.js et Prisma ont été refusés
  explicitement.
- Lint : `ruff` configuré (line-length 100, règles `E,W,F,I,B,UP,ANN`), mais
  jamais appliqué de bout en bout, ni vérifié par l'intégration continue.

---

## 4. Architecture serveur

`server.py` (≈380 lignes) assemble : logging, Sentry conditionnel, CORS,
middleware d'en-têtes de sécurité, 17 routers, la route racine, `/health`,
les montages statiques, et une route attrape-tout `GET /{filename:path}`
déclarée en dernier.

Routers : `admin_catalogue`, `admin_users`, `auth`, `collection`,
`collection_v2`, `commander_swap`, `dashboard`, `decks`, `decks_v2`, `engine`,
`feedback`, `import_deck`, `pages`, `precons`, `recommendations`, `scrape`,
`theme_collections`.

Points d'architecture assumés par l'équipe :

- **Deux générations d'API cohabitent.** `collection.py` (19 endpoints,
  API historique) et `collection_v2.py` (18) ; `decks.py` (12) et `decks_v2.py`
  (28). Les pages appellent surtout la v2 ; plusieurs routes de la v1 n'ont plus
  d'appelant dans le front, et aucune date de retrait n'est fixée. L'endpoint
  `/api/v2/commander-build/{commander}` vit d'ailleurs dans le fichier v1.
- **Le cycle de vie applique les migrations au démarrage** : `alembic upgrade
  head` en sous-processus, timeout 120 s, échec = refus de démarrer. `env.py`
  refuse de migrer une base où il reconnaît les tables de l'autre projet.
- **Deux calculs de recommandation.** `recommandations.py` sert tous les comptes :
  quatre composantes pondérées (popularité, synergie, spécificité, besoin), lues
  en base. Le moteur IA, `scripts/deck_improver.py`, est réservé aux
  administrateurs.
- **Le moteur IA est un singleton chargé dynamiquement** :
  `importlib.util.spec_from_file_location`, soit un script de recherche importé
  comme module de production, protégé par un verrou global, préchargé en tâche de
  fond au démarrage.
- **Un seul worker Uvicorn**, justifié par l'empreinte mémoire de ce moteur (plus
  d'un gigaoctet). Les endpoints sont majoritairement synchrones, donc exécutés
  dans le pool de threads de Starlette.
- **Des tâches longues partent du processus du serveur**, en threads ou en
  sous-processus, avec un suivi en mémoire. La collecte Moxfield et le
  réentraînement ne tournent que sur le poste de travail : en ligne, leurs routes
  répondent 503. La copie du catalogue, les préconstruits et les combos se
  lancent, eux, depuis l'administration en ligne, une tâche à la fois.
- **Des référentiels vivent en mémoire** (cartes, commandants, extensions), lus au
  démarrage ou à la première demande, puis relus après une heure ou un jour selon le cas.
- **SQL : environ 300 appels à `text()`** contre une poignée de requêtes via
  l'ORM. Une quarantaine sont des f-strings, qui assemblent des fragments
  statiques et lient les valeurs par paramètres nommés.
- Les pages HTML sont servies à tous, sans données : c'est l'API qui contrôle le
  compte et le rôle, et le JavaScript qui renvoie vers `/login` sur une réponse 401.

---

## 5. Front-end

Pas de build. Chaque page est un HTML qui charge `tokens.css`, `app.css`,
`mm.js`, déclare un `<div id="page">` et appelle `MM.boot({...})`. `mm.js`
expose un client API, la session, la navigation, les composants (modale, toast,
autocomplétion, vignette de carte, filtres, sélecteur de deck) et le formatage.

Le reste de la logique de chaque écran vit dans un `<script>` inline en fin de
page : quelques dizaines de lignes pour les plus simples, 1 050 pour
`admin.html`, 1 300 pour `deck_detail.html`.

Les statiques sont servies avec `Cache-Control: no-cache` (revalidation forcée)
pour éviter qu'un `mm.js` périmé casse une page à jour. Un service worker permet
l'installation sur téléphone ; il interroge toujours le réseau d'abord.

Des tests relisent les fichiers du front (contraste des jetons, liens morts,
routes appelées, textes anglais). Aucun n'exécute le JavaScript.

---

## 6. Données et base

- Le **catalogue** (cartes, éditions, cotes) vient d'une base partagée avec un
  autre projet, hébergée sur Render. ManaMind en copie les tables dans sa propre
  base, sur son serveur : chaque copie les supprime puis les recrée, et les écrans
  qui les lisent restent vides quelques minutes. **Aucun index ajouté par ce
  projet n'y survivrait.**
- Les jointures de noms passent par une fonction SQL maison
  `mm_normalize_name()` (NFD, suppression des accents) qui reproduit
  `scryfall_cards.normalized_name`, avec repli sur la face avant des cartes
  recto-verso. Appeler cette fonction des deux côtés d'une jointure produit une
  boucle imbriquée quadratique ; le contournement retenu est de pré-agréger les
  noms dans une CTE pour retrouver un hash join.
- Tables propres au projet, par famille : comptes (`users`, `invitations`,
  `password_resets`, `user_profiles`), collection et decks (`user_collection`,
  `user_moxfield_decks`, `user_deck_cards`, `user_deck_*`, `user_buylist_*`),
  collections à thème (`theme_collection*`), préconstruits (`precon_*`), combos
  (`two_card_combos`), statistiques (`deck_stat_global`, `deck_stat_commander`,
  `deck_stat_commander_curve`) et regroupements de cartes. Ces tables n'ont pas de
  modèle ORM : leurs migrations s'écrivent à la main.
- Les statistiques sont calculées sur le poste de travail puis publiées en ligne,
  où elles remplacent les précédentes dans une seule transaction. Les decks
  publics dont elles sont tirées (`deck_cards`) restent sur le poste.
- Volumes : ~40 000 cartes Scryfall, 35 000 lignes de statistiques globales,
  près de 6 millions de couples (commandant, carte).

---

## 7. Chaîne data / ML

Hors ligne, sur le poste de travail :
1. collecte Moxfield (Playwright) → decks en base ;
2. `mox_to_stats.py` → statistiques par commandant et courbes de mana ;
3. `compute_commander_tfidf.py` → profils TF-IDF par commandant ;
4. `retrain_models.py` → Card2Vec (Word2Vec, un deck = une phrase, une carte = un
   mot), voisins de chaque carte, vecteurs de commandants pondérés TF-IDF,
   familles de cartes recalées, puis XGBoost qui prédit le taux d'inclusion ;
5. `deploy/publier.sh` → envoi des statistiques, et des modèles s'ils ont changé.

L'écran d'administration du poste enchaîne les étapes 2 à 5.

En production, `recommandations.py` lit les statistiques et les voisins de cartes
en base. Ses poids ont été réglés en cachant dix cartes à 1 200 decks publics :
les 42 premières propositions en retrouvent 44 %, contre 43 % pour la popularité
seule. Le moteur IA recharge, lui, les embeddings, les familles et le modèle
appris.

Les modèles sont déposés sur le serveur par `deploy/push_models.sh` et montés en
volume, hors du dépôt et de l'image. Le réentraînement travaille à part, refuse un
modèle trop gros ou moins bon, et sauvegarde les fichiers qu'il remplace dans un
dossier daté. Il n'y a ni registre de modèles, ni procédure écrite de retour à une
version précédente ; la trace en ligne se limite aux fichiers présents.

---

## 8. Sécurité

Ce qui est en place :
- JWT signé HS256 dans un cookie `httponly`, `samesite=lax`, `secure`
  conditionné par `HTTPS_ENABLED`, durée 7 jours ;
- mots de passe hachés bcrypt ;
- inscription par invitation à usage unique, consommée atomiquement
  (`UPDATE ... WHERE used_at IS NULL RETURNING id`), ou libre avec un plafond de
  comptes ;
- mot de passe oublié par un lien valable une heure et une seule fois, dont la base
  ne garde que l'empreinte ;
- rôle `admin` exigé dans chaque route d'administration, avec garde-fou « ne
  jamais supprimer le dernier administrateur actif » ;
- middleware d'en-têtes : `X-Content-Type-Options`, `X-Frame-Options: DENY`,
  `Referrer-Policy`, `X-XSS-Protection`, HSTS si HTTPS ;
- CORS restreint par variable d'environnement, `allow_credentials=True` ;
- limite de débit sur la connexion, l'inscription, le mot de passe oublié, le moteur
  IA et deux autres routes ;
- route attrape-tout avec liste blanche d'extensions, blocage des noms
  sensibles et vérification anti-traversée de chemin ;
- erreurs en français, sans détail technique pour une panne non prévue ;
- des tests sur l'authentification, l'étanchéité de l'administration et ces
  protections.

Cette section ne prétend pas être complète : cherche ce qui y manque.

---

## 9. Déploiement et exploitation

- Dockerfile multi-étages : build `uv sync --frozen --no-default-groups --group
  analyze`, runtime `python:3.12-slim` avec `libpq5` et le client PostgreSQL 18,
  utilisateur non-root, healthcheck sur `/health`, `CMD python server.py`.
- `docker-compose.prod.yml` : PostgreSQL 18-alpine, l'application liée à
  `127.0.0.1:8080`, Caddy en frontal (TLS automatique, HTTP/3, HSTS, logs
  tournants). Volumes `uploads`, `outputs` et `data` (les modèles).
- **La mise en ligne est automatique** : une fusion dans `main` joue les tests, puis
  le serveur tire le code, reconstruit l'image sur place, redémarre l'application,
  migrations comprises, et le workflow attend que `/health` réponde.
- Scripts : `publier.sh`, `push_manamind_data.sh`, `push_models.sh`,
  `pull_catalogue.sh`, `backup.sh` (sauvegarde quotidienne gardée sept jours sur
  le serveur), et un README Hetzner.
- `/health` teste la connexion base et indique si le moteur est chargé ; il répond
  503 quand la base est injoignable.
- Supervision : Sentry, facultatif (`SENTRY_DSN`), échantillonnage des traces à
  10 %. Aucune métrique applicative, aucun tableau de bord.
- Retour arrière : redéployer une image précédente, à la main. Le workflow n'en
  étiquette aucune.

---

## 10. État réel de la qualité

**Tests.** Plus de 1 300 tests, moins de 10 s, tous verts, joués avant chaque mise
en ligne. `conftest.py` neutralise le cycle de vie (ni Alembic ni moteur IA). Ils
couvrent l'import, les recommandations, la disponibilité, la buylist, les combos,
les commandants, l'authentification et le front relu comme du texte. Une douzaine
de fichiers jouent de vraies requêtes, sur **SQLite en mémoire** ; les migrations
sont vérifiées hors ligne, sur le SQL qu'elles écrivent. **Seul l'enregistrement du
scraper est testé sur PostgreSQL**, dans un schéma jetable, et ces tests sont sautés
avant une mise en ligne, faute de base : ailleurs, les requêtes qui en emploient la
syntaxe propre ne sont pas jouées telles quelles. `deck_improver.py` et `retrain_models.py` n'ont pas de test
direct.

**Documentation.** `docs/PROJECT_DOCUMENTATION.md` est la référence détaillée,
relue contre le code à la date de ce document. `CLAUDE.md` et `AGENTS.md` portent
les règles de travail, en deux copies identiques tenues à la main.

**Dette identifiée mais non planifiée.** Une dizaine de marqueurs `TODO`, presque
tous « supprimer » un repli sur des fichiers locaux (CSV, `data/My decks/*.txt`)
qui coexiste avec la base. Deux générations d'API en parallèle. Un script de
recherche importé comme module de production. Deux moteurs de recommandation.

**Conventions.** Ruff est configuré avec des règles exigeantes (type hints
obligatoires, imports triés) et n'est manifestement pas exécuté : près de 3 000
violations, dont des imports inutilisés et des variables mortes. L'intégration
continue joue les tests, pas le lint, et il n'y a pas de hook : rien n'empêche un
commit de dégrader l'état sur ce point.

---

## 11. Contraintes et arbitrages à ne pas remettre en cause

Ces choix sont tranchés ; ne perds pas de temps à les contester, attaque plutôt
leurs conséquences.

1. Python + FastAPI + PostgreSQL. Node.js et Prisma ont été refusés
   explicitement.
2. `uv` uniquement, jamais `pip`.
3. Pas de framework front, pas de bundler, pas de `package.json`.
4. Les modèles ORM restent dans le package externe partagé `mtgdb`.
5. Le catalogue vient d'une base partagée avec un autre projet : ManaMind le copie
   et n'y écrit jamais.
6. Le projet est à usage privé, quelques utilisateurs, hébergé sur un VPS
   unique. Une réponse du type « il faut du Kubernetes » est hors sujet.

---

## 12. Ce que j'attends de toi

Produis, dans cet ordre :

1. **Les dix questions les plus dérangeantes** que tu poserais à l'auteur, celles
   dont la réponse révélerait un problème réel. Pas de généralités : chaque
   question doit viser un élément précis de la description ci-dessus.
2. **Les hypothèses de défaillance**, classées par gravité × probabilité. Pour
   chacune : le scénario concret (quelles données, quelle séquence, quel effet
   observable), et le test qui la confirme ou l'infirme. Traite en particulier,
   sans t'y limiter :
   - l'interaction entre un seul worker, les endpoints synchrones, le pool de
     threads de Starlette et un pool de connexions de 5 (+10) ;
   - la copie du catalogue lancée depuis le processus qui sert les requêtes, et
     l'état des écrans pendant qu'elle recrée les tables ;
   - les migrations appliquées au démarrage, par une mise en ligne automatique,
     sans image précédente étiquetée ;
   - les référentiels gardés en mémoire quand les statistiques ou le catalogue
     changent sous eux ;
   - la cohabitation durable des API v1 et v2, et celle des deux moteurs de
     recommandation ;
   - la valeur réelle d'une suite de 1 300 tests dont le SQL tourne presque toujours
     sur SQLite, et non sur PostgreSQL.
3. **Le plan de remédiation minimal** : ce que tu ferais dans les deux premiers
   jours, en visant le meilleur rapport risque évité / effort, pour un
   développeur seul. Dis explicitement ce que tu ne ferais **pas**, et pourquoi.
4. **Le point aveugle** : une chose que cette description ne mentionne pas et
   dont l'absence même t'inquiète.

Sois direct et spécifique. Si un point de la description te paraît suspect ou
trop beau, dis-le et explique ce que tu vérifierais.
