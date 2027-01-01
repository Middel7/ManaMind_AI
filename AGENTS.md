# ManaMind AI — instructions de travail

Application web de collection et de decks Magic (format Commander), en français,
à usage privé. Python 3.12 + FastAPI, PostgreSQL via SQLAlchemy/Alembic, et un
front sans framework : des HTML statiques posés sur un socle maison.

Référence détaillée : [docs/PROJECT_DOCUMENTATION.md](docs/PROJECT_DOCUMENTATION.md).
Ce fichier-ci ne la résume pas — il fixe les règles à tenir en écrivant du code.

---

## Lancer et tester

```powershell
.venv\Scripts\python.exe start.py        # serveur sur 127.0.0.1:8080
.venv\Scripts\python.exe -m pytest       # plus de 1 300 tests, moins de 10 s
```

- **Jamais `uv run`** : numba 0.53.1 (via umap-learn) casse la résolution en 3.12.
- **Jamais `pip install`** : `uv add --no-sync` / `uv remove --no-sync`, puis
  `uv sync --inexact --no-group ml`. Nu, `uv sync` remplace les bibliothèques du poste.
  `pyproject.toml` et `uv.lock` se committent ensemble.
- **`127.0.0.1`, pas `localhost`** : sur cette machine, `localhost` coûte ~2 s de
  pénalité de résolution IPv6 par connexion. Toute mesure de performance faite
  sur `localhost` est fausse.

---

## Langue

Le projet distingue trois registres. Cette règle est tenue dans tout le front et
tout le Python : la rompre laisse une trace visible.

| Où | Règle |
|---|---|
| Texte vu par l'utilisateur (HTML, chaînes JS, messages d'API) | Français **pleinement accentué** |
| Commentaires CSS et JS | Français **sans accents** — « degrade », « superieure », « lateral » |
| Commentaires et docstrings Python | Français **accentué** |
| Messages de commit | Français **sans accents** |

Vérification : les fichiers CSS ne contiennent aucun caractère accentué ; ceux des
fichiers JS sont tous dans des chaînes affichées. Dans un texte affiché,
l'apostrophe est courbe (’).

**« EDHREC » ne paraît jamais dans l'interface** ni dans aucun texte lu par
l'utilisateur. Dire « popularité dans les decks », « fréquence d'inclusion », ou
un équivalent neutre.

---

## Interface

### Le socle

Trois fichiers portent tout le front. Les lire avant d'écrire une ligne d'UI.

| Fichier | Contenu |
|---|---|
| `static/css/tokens.css` | Les jetons : couleurs, typo, espacements, rayons, durées |
| `static/css/app.css` | 2 800 lignes de composants |
| `static/js/mm.js` | 4 300 lignes : client API, session, navigation, vignettes, filtres, fenêtres, icônes |

Quatre fichiers portent chacun un sujet : `analyse.js` et `moteur-ia.js` (Améliorer),
`commandants.js` (les pages de commandants, la création d'un deck), `themes.js`.
`sw.js`, le service worker, permet l'installation sur téléphone et ne met aucune page en cache.
Les pages de compte, hors de la coquille, ont `compte.js` et `compte.css`.

Une page se réduit à un `<div id="page">` et un appel à `MM.boot()`, qui
construit la coquille autour (barre latérale sur desktop, barre d'onglets en bas
sur mobile) :

```js
const user = await MM.boot({ title: 'Mes decks', nav: 'decks' });
if (!user) return;
```

`nav` désigne l'entrée active du menu, `sub` la vue d'une rubrique. Le menu
s'écrit une seule fois, dans `NAV_GROUPS` et `SECTIONS` de `mm.js`. Une adresse
remplacée garde une redirection dans `routers/pages.py`.

Les fonctions les plus employées : `MM.el` / `MM.els`, `MM.esc` (**toujours**
échapper ce qui vient de l'API avant de l'insérer en HTML), `MM.api.get/post/patch/del`,
`MM.fmt.int/eur/pct/dec/plural/of`, `MM.cardTile`, `MM.cardDetail`, `MM.resolveCards`,
`MM.availability`, `MM.filters`, `MM.urlState`, `MM.tabs`, `MM.menu`, `MM.empty`,
`MM.failure`, `MM.toast.ok/error`, `MM.announce`, `MM.keepFocus`, `MM.modal`,
`MM.confirm`, `MM.cardSkeletons`, `MM.autocomplete`, `MM.deckPicker`, `MM.toolIntro`, `MM.commanders`,
`MM.icons.*`.

### Direction artistique

Interface sombre où **l'illustration des cartes porte la couleur ; le chrome
reste neutre**. Accent or `--accent` (#E0A94A), titres en Marcellus, données en
Inter, chiffres en `font-variant-numeric: tabular-nums`. Les visuels d'ambiance
prennent le cadrage `art_crop` de Scryfall via `MM.scryfallArt(id)`.

Toute carte respecte `--card-ratio` (63 × 88 mm) et le rayon `4.6% / 3.3%` de
`.mtg-card__frame`. Une vignette de carte n'est jamais réécrite à la main :
`MM.cardTile(item, { variant, … })`, où la variante dit à quoi sert l'écran —
`collection`, `deck`, `analysis`, `buy` ou `discover`. Les boutons + et − nomment
toujours ce qu'ils règlent, **la collection ou le deck**, et chaque vignette n'a
qu'une action dominante ; les autres vont dans son menu.

### Ce que l'interface affirme

- **La disponibilité d'une carte se décide dans `src/manamind/disponibilite.py`**,
  et ses mots dans `MM.availability`. Aucun écran ne refait le calcul. Une carte
  supposée (extension ouverte) n'est jamais présentée comme possédée, et une
  collection vide se dit « non renseignée », pas « absente ».
- **Rien n'est écrit sous une carte que l'on a**, libre ou déjà utilisée :
  l'illustration ne signale que ce qui est à vérifier et, là où l'on compose un
  deck, ce que l'on ne possède pas.
- **Un Game Changer porte sa pastille « GC »** partout où sa carte se montre :
  `MM.img.frame` la pose d'après `game_changer`, que donne toute route qui rend des
  cartes à dessiner.
- **Un nombre annoncé est celui de la page qu'il ouvre.**
- **Aucune fausse précision** : pas de note sur cent, pas de statistique inventée,
  et une donnée absente se dit. La moyenne des autres decks situe, elle ne prescrit pas.
- **L'application propose, le joueur décide** : ni échange automatique, ni
  validation en lot, ni modification d'un deck sans un geste.

### Interdits

- **Pas de valeur en dur** là où un jeton existe : ni `#E0A94A`, ni `16px`, ni
  `0.22s`, ni `rgba(255,255,255,.06)`. Utiliser `--accent`, `--sp-4`, `--dur`,
  `--surface`. Une valeur nue ne se justifie que pour une dimension propre à un
  composant (`width: 26px` sur un bouton de stepper), et alors elle est commentée.
- **Pas de composant nouveau avant d'avoir cherché l'existant.** `app.css` couvre
  déjà : `.btn` (+ `--primary --ghost --outline --danger --lg --sm --icon --block`),
  `.panel`, `.stat`, `.badge`, `.chip`, `.row`, `.card-grid`, `.mtg-card`,
  `.modal`, `.toast`, `.empty`, `.skeleton`, `.spinner`, `.progress`, `.step`,
  `.curve`, `.mana-*`, `.pip`, `.toolbar`, `.intro`, `.walk`, `.checks`, `.legend`,
  `.deck-strip`, `.subnav`, `.avail`, `.qty`, `.menu`, `.filters-*`, `.filter-group`,
  `.fold`, `.cmd-*`, plus les utilitaires `.stack`, `.cluster`, `.between`, `.grow`,
  `.grid-2`, `.grid-3`, `.truncate`, `.sr-only`.
- **Pas de framework, pas de bundler, pas de `package.json`.** Node.js et Prisma
  ont été écartés explicitement.
- **Pas d'emoji** dans l'interface. Les pictogrammes viennent de `MM.icons`, en
  SVG `stroke="currentColor"` sur une grille 24.
- **Pas de `innerHTML` sans `MM.esc`** sur des données venues de l'API.
- **Pas de thème clair** : `color-scheme: dark` est assumé, il n'y a pas de
  variante à maintenir.

### CSS local à une page

Un bloc `<style>` en tête de page est légitime pour un ajustement qui ne
concerne qu'elle. Trois conditions :

1. il est préfixé par une classe propre à la page (`.hero-dash .hero__title`) ;
2. il **ne redéfinit pas** un composant partagé sans le préfixe — modifier `.btn`
   ou `.panel` depuis une page est interdit ; ce qui doit changer partout change
   dans `app.css` ;
3. chaque règle porte un commentaire disant **pourquoi**, pas ce qu'elle fait.
   C'est la voix du dépôt : « les 300 px imposes laissaient un grand vide sous
   les chiffres », pas « reduit la hauteur ».

### Accessibilité

Cible : WCAG 2.2 AA. Le socle porte l'essentiel (focus des fenêtres, annonces,
cibles de 44 px au doigt, contrastes) ; il reste à la page de :

- ne jamais faire porter un sens à la seule couleur ;
- redessiner une liste sous `MM.keepFocus`, et annoncer un résultat par
  `MM.announce` plutôt qu'en déplaçant le focus ;
- donner un nom à chaque bouton sans texte, et un seul `h1` visible.

`tests/test_accessibilite.py` et `tests/test_navigation.py` relisent les pages :
contraste, lien mort, texte anglais ou clé de menu inconnue les font échouer.

### Responsive

Points de rupture en place : 1400, 1200 (fiche d'un deck), 1080, **860** (bascule
sidebar → tiroir + barre d'onglets), 720, 680, 420. S'y tenir plutôt qu'en inventer. Vérifier
qu'aucune grille ne déborde horizontalement : les grilles portent `min-width: 0`
sur leurs enfants pour cette raison.

---

## Backend

- Point d'entrée `server.py` à la racine (pas un package) ; les routes vivent
  dans `src/manamind/routers/` (17 routers, près de 180 routes).
- Les pages HTML sont servies par `routers/pages.py`, en `FileResponse` avec
  `Cache-Control: no-cache, no-store, must-revalidate`.
- Les modèles ORM ne sont pas ici : ils viennent du paquet externe `mtgdb`
  (dépôt `Middel7/MTG-DB`), partagé avec un autre projet. `src/manamind/db/`
  n'en est qu'un ré-export, qui recrée l'engine avec son pool.
- Les réponses JSON passent par `_json_response` (UTF-8 non échappé), les erreurs
  par `routers/erreurs.py` : en français, `{ "error": … }`.
- Une fonction d'administration vérifie le rôle **dans sa route**
  (`Depends(require_admin)`) : masquer son lien ne protège rien.
- Pour afficher une page, le serveur n'appelle aucun service externe : seul le
  navigateur charge les images (Scryfall) et les polices. Les données tierces
  (combos, préconstruits) sont copiées en base depuis l'administration.
- `torch`, `pandas`, `scikit-learn` n'ont rien à faire dans un import de module
  servi en production : ces groupes restent sur le poste de travail, sauf
  `analyze` dont dépend le moteur de deck.

---

## Base de données

- Le catalogue vient de la base `relictrade` (Render), **partagée avec le projet
  RELIC**. ManaMind le copie dans sa propre base, il ne le possède pas et n'y écrit jamais.
- Les tables `scryfall_*`, `cardmarket_*` et `user_deck_cards` appartiennent au
  rôle `postgres` sur le poste : **`CREATE INDEX` y est impossible** depuis nos
  migrations. En ligne, chaque copie du catalogue recrée les siennes : une
  migration Alembic n'y touche pas (`tests/test_migrations.py`).
- Les jointures sur les noms de cartes passent par `mm_normalize_name()`, avec
  repli sur la face avant. Appeler cette fonction **des deux côtés** d'une
  jointure produit une boucle imbriquée quadratique : pré-agréger les noms
  normalisés dans un CTE, puis laisser le planificateur faire un hash join.
- `scryfall_card_prices` et `deck_cards` sont vides en production : une cote se lit
  dans `card_min_price`.
- Une table nouvelle s'ajoute à `MANAMIND_TABLES` (`alembic/env.py`) et, si elle
  porte des données de comptes, à `PROTECTED_TABLES` (`deploy/push_manamind_data.sh`).

---

## Commits

Format : `type(portee): effet observable`, en français **sans accents**, décrivant
ce que l'utilisateur constate — pas ce que le code fait.

```
feat(decks): le menu de choix d'un deck se lit de A a Z
fix(prix): les cotes du changement de commandant survivent a la mise en ligne
fix(alembic): les migrations ne touchent plus au catalogue partage
```

**Livrer chaque développement par une PR**, sans redemander : branche
`feat/*`, `fix/*` ou `design/*` depuis `main`, commit, `git push -u`, puis
`gh pr create` vers `main`. Le merge revient au propriétaire du dépôt ; il
déclenche la mise en ligne, migrations comprises.

---

## Deux vitesses

**Une petite demande se livre en PR en quelques minutes** : un texte, un filtre, une
place, un défaut d'un seul écran. Le code, un test s'il y a une règle à tenir, toute la
suite, un coup d'œil dans le navigateur sur ordinateur et au format téléphone, la PR.
Ni relecture par plusieurs agents, ni campagne d'essais : ce qui n'a pas été essayé se
dit en une ligne.

Les contrôles poussés se réservent aux données, aux comptes, aux migrations, à la mise
en ligne et aux changements qui touchent plusieurs écrans.

---

## Avant de rendre une page

1. Aucune couleur, espacement ou durée en dur qu'un jeton couvrait.
2. Aucun composant réécrit alors que `app.css` en avait un.
3. Les données de l'API passent par `MM.esc`.
4. Les états vides (`MM.empty`) et de chargement (`MM.cardSkeletons`) existent.
5. Le texte visible est accentué ; les commentaires CSS/JS ne le sont pas.
6. « EDHREC » n'apparaît nulle part dans le rendu.
7. La page tient à 860 px, à 420 px et à 360 px sans débordement horizontal.
8. Tout se fait au clavier, et le focus reste visible.
9. Les tests passent : `.venv\Scripts\python.exe -m pytest`.
