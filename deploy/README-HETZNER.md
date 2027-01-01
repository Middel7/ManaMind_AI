# Déploiement sur Hetzner

## Prérequis
- VPS Hetzner avec 4 Go de mémoire au moins : le moteur d'analyse en prend plus d'un
- Ubuntu 24.04 LTS
- Domaine pointant vers l'IP du VPS (A record). `deploy/Caddyfile` nomme
  `manamind.eu` : y mettre le sien avant de démarrer

## Installation initiale (une seule fois)

```bash
# 1. Installer Docker
curl -fsSL https://get.docker.com | bash
usermod -aG docker $USER

# 2. Cloner le repo
git clone https://github.com/Middel7/ManaMind_AI.git /app
cd /app

# 3. Configurer les variables d'environnement
cp .env.example .env
nano .env
# À remplir : JWT_SECRET, CORS_ORIGINS, CATALOGUE_DATABASE_URL, et DB_PASSWORD,
# que le modèle ne cite pas. MAIL_FROM se met entre guillemets, sinon
# pull_catalogue_docker.sh ne sait pas lire le fichier. L'application ne reçoit
# que les variables citées dans docker-compose.prod.yml, qui dit leur rôle.

# 4. Construire l'image
# Elle ne contient que le serveur et le moteur d'analyse : ni Playwright,
# ni torch, ni le corpus. Compter environ 900 Mo.
docker build -t manamind:latest .

# 5. Preparer les dossiers montes
# Le conteneur tourne sous l'utilisateur manamind (999:999), pas root : sans ce
# chown, le serveur s'arrete sur « PermissionError: /app/outputs/recommendations ».
mkdir -p /app/uploads /app/outputs /app/data
chown -R 999:999 /app/uploads /app/outputs /app/data

# 6. Démarrer la base seule
docker compose --project-directory /app -f deploy/docker-compose.prod.yml up -d db

# 7. Copier le catalogue Magic — voir « Remplir la base » plus bas.
#    À faire AVANT de démarrer l'application : elle applique ses migrations au
#    démarrage, et plusieurs s'appuient sur le catalogue, notamment la vue
#    card_min_price. Sans lui, elle redémarre en boucle.

# 8. Démarrer l'application et Caddy. Les migrations créent les tables
#    ManaMind (comptes, collections, decks).
docker compose --project-directory /app -f deploy/docker-compose.prod.yml up -d

# 9. Publier les statistiques et les modèles depuis le poste de travail — voir
#    plus bas.

# 10. Configurer le backup automatique
chmod +x /app/deploy/backup.sh
(crontab -l 2>/dev/null; echo "0 3 * * * /app/deploy/backup.sh >> /var/log/manamind-backup.log 2>&1") | crontab -

# 11. Nommer le premier administrateur. Ouvrir les inscriptions dans .env
#     (INSCRIPTIONS_OUVERTES=true, à refermer ensuite), créer son compte sur le
#     site, puis :
docker compose --project-directory /app -f deploy/docker-compose.prod.yml exec db \
  psql -U manamind manamind -c "UPDATE users SET role = 'admin' WHERE email = '<adresse>'"
```

> **Note :** hormis `publier.sh`, les scripts de `deploy/` sont versionnés sans bit
> d'exécution : sur le serveur, les lancer par `bash deploy/<script>`.

> **`--project-directory /app` n'est pas optionnel.** Sans lui, Compose
> cherche le fichier `.env` dans `deploy/` et resout `./data` en
> `/app/deploy/data` : la base demarre sans mot de passe et les modeles
> ne sont pas trouves.

## Remplir la base

Le serveur ne scrape pas et ne calcule pas de statistiques : ses données lui sont
apportées par deux scripts, depuis deux sources différentes.

L'ordre compte, car chaque étape s'appuie sur la précédente :

1. `pull_catalogue_docker.sh` — le catalogue Magic
2. le démarrage de l'application, qui applique les migrations — les tables
   ManaMind, dont `card_min_price`, qui se construit à partir du catalogue
3. `publier.sh` — les statistiques et les modèles, depuis le poste de travail
4. les boutons « Mettre à jour les decks préconstruits » et « Mettre à jour les
   combos à deux cartes », onglet **Catalogue** de `/admin`

### Le catalogue Magic — depuis la base partagée

Les cartes, éditions et prix appartiennent au dépôt MTG-DB et vivent déjà sur
Render. On en prend une copie ; on n'y écrit jamais, et la copie n'ajoute rien
au stockage facturé là-bas.

La première fois, depuis `/app` sur le serveur :

```bash
bash deploy/pull_catalogue_docker.sh '<External URL Render, avec ?sslmode=require>'
```

Le serveur n'a ni `psql` ni `pg_dump` : ce script exécute `pull_catalogue.sh` dans un
conteneur PostgreSQL jetable.

Environ 1,2 Go. `cardmarket_price_guide_entries` est réduite au dernier relevé
et privée de `raw_json`, ce qui la fait passer de 3,4 Go à une trentaine de Mo.
`scryfall_card_prices` n'est pas copiée : elle est vide à la source, et les prix
affichés viennent de `card_min_price`.

À rafraîchir une fois par semaine environ. Rien ne le fait d'office : passer par
l'écran d'administration, ou poser un cron qui lance la même commande que lui :

```
0 4 * * 1 cd /app && docker compose --project-directory /app -f deploy/docker-compose.prod.yml exec -T app sh -c 'TARGET_DATABASE_URL="$DATABASE_URL" bash deploy/pull_catalogue.sh --yes' >> /var/log/manamind-catalogue.log 2>&1
```

#### Depuis l'écran d'administration

Le même tirage se lance d'un clic, onglet **Catalogue** de `/admin`, sans session
SSH : c'est la voie courante.

Il y faut `CATALOGUE_DATABASE_URL` dans le `.env` de `/app`. Sans elle, le bouton
s'affiche mais se dit indisponible, et dit pourquoi.

Le bouton exécute `pull_catalogue.sh` **depuis le conteneur**, et non
`pull_catalogue_docker.sh` : ce dernier passe par un conteneur jetable, ce qui
supposerait de monter le socket Docker dans l'application — un accès root à la
machine hôte pour un service exposé sur Internet.

Pendant l'opération, les tables du catalogue sont supprimées puis recréées : les
écrans qui les lisent restent vides quelques minutes. Le journal défile à
l'écran, et la tâche survit à la fermeture de l'onglet.

### Les statistiques ManaMind — depuis le poste de travail

**Voie courte.** Le bouton « Lancer le réentraînement » de l'écran
d'administration du poste publie de lui-même en fin de course (étape
« Publication sur le site en ligne »). À la main, depuis Git Bash :

```bash
./deploy/publier.sh --check   # compare poste et serveur, n'écrit rien
./deploy/publier.sh           # publie, après confirmation
```

La variable `PUBLISH_HOST` (`utilisateur@serveur`) désigne le serveur. Il faut une clé
SSH acceptée par lui, et `psql` et `pg_dump` sur le poste.

Le script ouvre un tunnel SSH vers la base du serveur, lit ses identifiants
dans `/app/.env` du serveur, publie les statistiques, renvoie les modèles s'ils
ont changé depuis la dernière publication (puis redémarre le site), et referme
le tunnel. Aucun mot de passe n'est conservé sur le poste.

**Voie détaillée.** `publier.sh` enchaîne `push_manamind_data.sh` (statistiques) et
`push_models.sh` (modèles), qui se lancent aussi séparément : leur en-tête dit
comment. La base du serveur n'écoute que sur sa boucle locale ; sans `publier.sh`, il
faut ouvrir le tunnel SSH soi-même.

La publication ne touche jamais aux comptes ni aux collections : le serveur en est
la seule autorité, et les écraser effacerait les données des utilisateurs.
`deck_cards` (les decks bruts) ne part pas non plus — seules les statistiques qui en
sont tirées sont publiées.

## Ce qui ne fonctionne pas en production, volontairement

Le scraping Moxfield et le réentraînement s'exécutent sur le poste de travail.
Les routes qui les lancent (`/api/admin/scrape/recent`, `stale` et `commander`,
`/api/admin/ml/retrain`) répondent 503 avec un message explicite sur le serveur :
Playwright n'est pas dans l'image.

Le moteur IA, réservé aux administrateurs, fonctionne : son script est dans
l'image, et ses modèles (une trentaine de Mo) sont lus dans `/app/data`, où
`push_models.sh` les dépose. Sans eux, le site marche, mais ce moteur se dit
indisponible.

## Déploiement d'une mise à jour

Une fusion dans `main` suffit : `.github/workflows/mise-en-ligne.yml` lance les tests,
puis exécute sur le serveur les commandes ci-dessous, et attend jusqu'à deux minutes
que `/health` réponde. Le workflow se rejoue depuis l'onglet Actions.

À la main :

```bash
cd /app
git fetch --prune
git checkout main
git pull --ff-only
docker build -t manamind:latest .
docker compose --project-directory /app -f deploy/docker-compose.prod.yml up -d --no-deps app
```

Les migrations s'appliquent au démarrage. Si l'une échoue, l'application ne démarre
pas, et son journal (`docker compose … logs --tail 40 app`) dit pourquoi.

## Rollback

Annuler la fusion (`git revert`) et fusionner l'annulation : le workflow remet le
site en ligne. En urgence, sur le serveur : `git checkout <commit>`, puis les deux
commandes `docker` ci-dessus.

Une migration déjà appliquée reste en base. Si la version remise en place n'en a plus
le fichier, l'application refuse de démarrer : garder ce fichier, ou défaire la
migration (`alembic downgrade`) avant de revenir en arrière.

## Restaurer un backup

`backup.sh` garde sept jours de sauvegardes, sur le serveur. Elles ne contiennent pas
d'ordre de suppression : elles se restaurent dans une base vide, application arrêtée.

```bash
# Lister les backups
ls -la deploy/postgres-backup/

# Restaurer
gunzip -c deploy/postgres-backup/manamind_YYYYMMDD_HHMMSS.sql.gz | \
  docker exec -i $(docker ps -qf "name=db") psql -U manamind manamind
```
