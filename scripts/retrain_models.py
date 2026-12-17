#!/usr/bin/env python3
"""Réentraîne les modèles du moteur IA sur les decks de la base.

Remplace la chaîne d'origine (build_card2vec.py, build_ml_dataset.py,
evaluate_models.py), qui lisait un dossier de CSV figé sur le Bureau.

Étapes :
  1. Corpus : chaque deck de deck_cards est une phrase, chaque carte un mot.
  2. Card2Vec : Word2Vec sur ce corpus → embeddings des cartes.
  3. Voisins : les 20 cartes les plus proches de chacune.
  4. Commandants : moyenne des embeddings de leurs cartes, pondérée TF-IDF.
  5. Familles : les familles de cartes gardent leurs numéros et leurs noms
     (cluster_annotations.json, cluster_taxonomy.json), leur centre est
     recalculé dans le nouvel espace, les cartes nouvelles y sont rangées.
  6. XGBoost : prédiction du taux d'inclusion, mêmes variables que le moteur.
  7. Garde-fou : un modèle trop gros pour le serveur en ligne n'est pas posé.
  8. Pose : sauvegarde des fichiers en place, remplacement, puis mise à jour
     des tables card_clusters_global et card_neighbors.

Tout est calculé dans un dossier de travail : rien n'est remplacé avant que
toutes les étapes aient réussi.

Usage :
    .venv\\Scripts\\python.exe scripts/retrain_models.py
    .venv\\Scripts\\python.exe scripts/retrain_models.py --commanders 50 --dry-run
"""
from __future__ import annotations

import argparse
import io
import json
import logging
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from sqlalchemy import create_engine, text  # noqa: E402

from manamind import modeles  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("retrain")
# gensim journalise chaque epoque et chaque sauvegarde : ses messages noyaient
# l'avancement dans le journal de la page d'administration.
logging.getLogger("gensim").setLevel(logging.WARNING)

DATA = ROOT / "data"
EMB_DIR = DATA / "embeddings"
MODEL_DIR = DATA / "models"
CLUST_DIR = DATA / "clustering"
BACKUP_DIR = DATA / "models_backup"

# Hyperparamètres Word2Vec : ceux du modèle d'origine (build_card2vec.py).
VECTOR_SIZE = 128
# La base rend les cartes d'un deck dans un ordre sans rapport avec le jeu
# (souvent alphabetique) : une fenetre etroite apprenait l'alphabet. Les cartes
# sont melangees, et la fenetre couvre le deck entier : tout couple de cartes
# d'un meme deck compte.
WINDOW = 100
MIN_COUNT = 5
EPOCHS = 10
NEGATIVE = 10
SAMPLE = 1e-4
SEED = 42
TOP_VOISINS = 20

# Moitié des cœurs : l'entraînement dure une heure sur le poste de travail,
# qui doit rester utilisable pendant ce temps.
COEURS = max(1, (os.cpu_count() or 4) // 2)

# XGBoost : ceux du modèle d'origine (evaluate_models.py).
XGB_PARAMS = dict(
    n_estimators=500, max_depth=6, learning_rate=0.05, subsample=0.8,
    colsample_bytree=0.8, min_child_weight=5, objective="reg:squarederror",
    eval_metric="rmse", early_stopping_rounds=30, random_state=42,
    n_jobs=COEURS, tree_method="hist",
)
FEATURES = ["tfidf_norm", "global_frequency", "idf", "mana_value",
            "color_identity_compat", "cosine_similarity"]
# Au-delà, les couples commandant × carte sont échantillonnés par commandant :
# le modèle n'apprend pas mieux, il apprend plus lentement.
MAX_LIGNES_XGB = 3_000_000
# Un modèle qui explique moins de la moitié de la variance sur des commandants
# qu'il n'a pas vus serait pire que celui qu'il remplace : on le refuse.
R2_MIN = 0.5

# Fichiers posés par la pose, chemin dans le dossier de travail → destination.
FICHIERS = {
    "card_embeddings.npy": EMB_DIR / "card_embeddings.npy",
    "card_index.json": EMB_DIR / "card_index.json",
    "commander_embeddings.npy": EMB_DIR / "commander_embeddings.npy",
    "commander_embeddings.json": EMB_DIR / "commander_embeddings.json",
    "card2vec.model": EMB_DIR / "card2vec.model",
    "card_neighbors.csv": EMB_DIR / "card_neighbors.csv",
    "xgb_card2vec.json": MODEL_DIR / "xgb_card2vec.json",
    "card_cluster_full.csv": CLUST_DIR / "card_cluster_full.csv",
}
# Ceux que le serveur en ligne charge en mémoire, pour le garde-fou.
EN_LIGNE = ["card_embeddings.npy", "card_index.json", "commander_embeddings.npy",
            "commander_embeddings.json", "xgb_card2vec.json"]


# ── 1. Corpus ────────────────────────────────────────────────────────────────

def lire_corpus(engine, commandants: list[str] | None) -> list[list[str]]:
    """Les decks de deck_cards, une liste de noms de cartes par deck.

    Une carte en plusieurs exemplaires est répétée, quatre fois au plus, comme
    dans le modèle d'origine : les terrains de base ne doivent pas tout peser.
    """
    t0 = time.time()
    noms: dict[str, str] = {}   # un seul objet chaine par nom : la memoire en depend
    decks: dict[str, list[str]] = {}
    raw = engine.raw_connection()
    try:
        cur = raw.cursor(name="corpus")   # curseur serveur : rien n'est charge d'un bloc
        cur.itersize = 200_000
        if commandants:
            cur.execute("SELECT deck_id, card_name, quantity FROM deck_cards "
                        "WHERE commander = ANY(%s)", (commandants,))
        else:
            cur.execute("SELECT deck_id, card_name, quantity FROM deck_cards")
        for n, (deck_id, card, qty) in enumerate(cur, 1):
            if not card:
                continue
            card = noms.setdefault(card, card)
            decks.setdefault(deck_id, []).extend([card] * min(max(qty or 1, 1), 4))
            if n % 5_000_000 == 0:
                log.info("  %d lignes lues, %d decks", n, len(decks))
        cur.close()
    finally:
        raw.close()
    log.info("Corpus : %d decks, %d cartes distinctes (%.0f s)",
             len(decks), len(noms), time.time() - t0)
    rng = np.random.default_rng(SEED)
    phrases = list(decks.values())
    for phrase in phrases:
        rng.shuffle(phrase)
    return phrases


# ── 2. Card2Vec ──────────────────────────────────────────────────────────────

def entrainer_card2vec(phrases: list[list[str]]):
    from gensim.models import Word2Vec
    from gensim.models.callbacks import CallbackAny2Vec

    class Epoques(CallbackAny2Vec):
        """Une ligne par époque : sans elle, le journal reste muet une heure."""
        def __init__(self):
            self.n = 0
            self.t = time.time()

        def on_epoch_end(self, model):
            self.n += 1
            log.info("  Card2Vec : époque %d/%d (%.0f s)", self.n, EPOCHS, time.time() - self.t)
            self.t = time.time()

    t0 = time.time()
    model = Word2Vec(
        vector_size=VECTOR_SIZE, window=WINDOW, min_count=MIN_COUNT,
        workers=COEURS, seed=SEED,
        sg=1, hs=0, negative=NEGATIVE, sample=SAMPLE,
    )
    model.build_vocab(phrases)
    log.info("Vocabulaire : %d cartes (vues dans %d decks au moins)", len(model.wv), MIN_COUNT)
    model.train(phrases, total_examples=model.corpus_count, epochs=EPOCHS, report_delay=60,
                callbacks=[Epoques()])
    log.info("Card2Vec entraîné (%.0f s)", time.time() - t0)
    return model


# ── 4. Commandants ───────────────────────────────────────────────────────────

def embeddings_commandants(engine, pos: dict[str, int], matrice: np.ndarray):
    import pandas as pd
    with engine.connect() as c:
        df = pd.DataFrame(c.execute(text(
            "SELECT commander, card_name, tfidf_norm FROM deck_stat_commander "
            "WHERE tfidf_norm IS NOT NULL")).fetchall(),
            columns=["commander", "card_name", "tfidf_norm"])
    df["i"] = df["card_name"].map(pos)
    df = df[df["i"].notna()]
    codes, commandants = pd.factorize(df["commander"], sort=True)
    vecs = modeles.moyennes_ponderees(
        codes, matrice[df["i"].to_numpy(dtype=np.int64)],
        df["tfidf_norm"].to_numpy(dtype=np.float64), len(commandants))
    commandants = [str(c) for c in commandants]
    log.info("Commandants : %d vecteurs", len(commandants))
    return commandants, vecs


# ── 5. Familles de cartes ────────────────────────────────────────────────────

def familles(engine, cartes: list[str], matrice_norm: np.ndarray):
    with engine.connect() as c:
        rows = c.execute(text(
            "SELECT card_name, cluster_id, is_noise_fallback FROM card_clusters_global")).fetchall()
        freq = dict(c.execute(text(
            "SELECT card_name, global_frequency FROM deck_stat_global")).fetchall())
    existantes = {r[0]: (int(r[1]), bool(r[2])) for r in rows}
    out = modeles.ranger_dans_les_familles(cartes, matrice_norm, existantes)
    log.info("Familles : %d cartes rangées, dont %d nouvelles",
             len(out), len(out) - len(existantes))
    return [(c, f, float(freq.get(c) or 0.0), r) for c, (f, r) in out.items()]


# ── 6. XGBoost ───────────────────────────────────────────────────────────────

def entrainer_xgboost(engine, pos: dict[str, int], matrice_norm: np.ndarray,
                      cmd_pos: dict[str, int], cmd_norm: np.ndarray, sortie: Path) -> dict:
    """Mêmes variables, mêmes conventions que le moteur (_predict_ir)."""
    import pandas as pd
    import xgboost as xgb
    from sklearn.metrics import mean_squared_error, r2_score
    from sklearn.model_selection import GroupShuffleSplit

    with engine.connect() as c:
        df = pd.DataFrame(c.execute(text("""
            SELECT commander, card_name, inclusion_rate, idf, tfidf_norm
            FROM deck_stat_commander WHERE tfidf IS NOT NULL
        """)).fetchall(), columns=["commander", "card_name", "inclusion_rate", "idf", "tfidf_norm"])
        freq = dict(c.execute(text(
            "SELECT card_name, global_frequency FROM deck_stat_global")).fetchall())
        meta = c.execute(text(
            "SELECT name, mana_value, color_identity, legal_commander FROM scryfall_cards")).fetchall()

    df = df[df["card_name"].isin(pos) & df["commander"].isin(cmd_pos)].reset_index(drop=True)
    if len(df) > MAX_LIGNES_XGB:
        rng = np.random.default_rng(SEED)
        cmds = df["commander"].unique()
        garde = set(rng.permutation(cmds)[: int(len(cmds) * MAX_LIGNES_XGB / len(df))])
        df = df[df["commander"].isin(garde)].reset_index(drop=True)
    log.info("XGBoost : %d couples commandant × carte, %d commandants",
             len(df), df["commander"].nunique())

    ci = df["card_name"].map(pos).to_numpy(dtype=np.int64)
    cm = df["commander"].map(cmd_pos).to_numpy(dtype=np.int64)
    cos = np.empty(len(df), dtype=np.float32)
    for d in range(0, len(df), 200_000):
        cos[d:d + 200_000] = (matrice_norm[ci[d:d + 200_000]] * cmd_norm[cm[d:d + 200_000]]).sum(axis=1)
    df["cosine_similarity"] = cos

    # Conventions du moteur : frequence de deck_stat_global, cout 3 quand il est
    # inconnu, compatibilite supposee quand une identite manque.
    mana = {}
    couleurs_cartes, couleurs_cmd = {}, {}
    for name, mv, colors, legal in meta:
        if mv is not None:
            mana.setdefault(name, float(mv))
        couleurs_cartes.setdefault(name, modeles.masque_couleurs(colors))
        if legal:
            couleurs_cmd.setdefault(name, modeles.masque_couleurs(colors))
    df["global_frequency"] = df["card_name"].map(freq).fillna(0.0).astype(float)
    df["mana_value"] = df["card_name"].map(mana).fillna(3.0)
    mc = df["card_name"].map(couleurs_cartes)
    mk = df["commander"].map(couleurs_cmd)
    connu = mc.notna() & mk.notna()
    compat = np.ones(len(df), dtype=np.float32)
    compat[connu.to_numpy()] = modeles.compatibles(
        mc[connu].to_numpy(dtype=np.int64), mk[connu].to_numpy(dtype=np.int64))
    df["color_identity_compat"] = compat
    df[["idf", "tfidf_norm"]] = df[["idf", "tfidf_norm"]].fillna(0.0).astype(float)
    y = np.log1p(df["inclusion_rate"].astype(float))

    split = GroupShuffleSplit(n_splits=1, test_size=0.2, random_state=SEED)
    tr, te = next(split.split(df, groups=df["commander"]))
    model = xgb.XGBRegressor(**XGB_PARAMS)
    t0 = time.time()
    model.fit(df.loc[tr, FEATURES], y.iloc[tr],
              eval_set=[(df.loc[te, FEATURES], y.iloc[te])], verbose=False)
    pred = model.predict(df.loc[te, FEATURES])
    scores = {
        "rmse": float(np.sqrt(mean_squared_error(y.iloc[te], pred))),
        "r2": float(r2_score(y.iloc[te], pred)),
        "iterations": int(model.best_iteration),
    }
    log.info("XGBoost entraîné (%.0f s) : R² %.3f, RMSE %.4f sur %d commandants non vus",
             time.time() - t0, scores["r2"], scores["rmse"], df.loc[te, "commander"].nunique())
    model.save_model(str(sortie / "xgb_card2vec.json"))
    return scores


# ── 8. Pose ──────────────────────────────────────────────────────────────────

def _copier_table(engine, table: str, colonnes: list[str], lignes) -> None:
    """Remplace le contenu d'une table, d'un seul tenant (COPY)."""
    buf = io.StringIO()
    for ligne in lignes:
        buf.write("\t".join("\\N" if v is None else
                            str(v).replace("\\", "\\\\").replace("\t", " ").replace("\n", " ")
                            for v in ligne) + "\n")
    buf.seek(0)
    raw = engine.raw_connection()
    try:
        cur = raw.cursor()
        cur.execute(f"TRUNCATE TABLE {table}")
        cur.copy_expert(f"COPY {table} ({', '.join(colonnes)}) FROM STDIN", buf)
        raw.commit()
    finally:
        raw.close()


def sauvegarder_table(engine, table: str, colonnes: list[str], chemin: Path) -> None:
    raw = engine.raw_connection()
    try:
        with chemin.open("w", encoding="utf-8") as f:
            raw.cursor().copy_expert(
                f"COPY (SELECT {', '.join(colonnes)} FROM {table}) TO STDOUT WITH CSV HEADER", f)
    finally:
        raw.close()


def poser(engine, travail: Path, voisins_lignes, familles_lignes) -> Path:
    """Sauvegarde ce qui est en place, puis le remplace."""
    sauvegarde = BACKUP_DIR / datetime.now().strftime("%Y%m%d-%H%M%S")
    sauvegarde.mkdir(parents=True)
    for nom, dest in FICHIERS.items():
        if dest.exists():
            shutil.copy2(dest, sauvegarde / nom)
    sauvegarder_table(engine, "card_clusters_global",
                      ["card_name", "cluster_id", "global_frequency", "is_noise_fallback"],
                      sauvegarde / "card_clusters_global.csv")
    sauvegarder_table(engine, "card_neighbors", ["card_name", "rank", "neighbor", "similarity"],
                      sauvegarde / "card_neighbors_table.csv")
    log.info("Sauvegarde de l'existant : %s", sauvegarde)

    for nom, dest in FICHIERS.items():
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(travail / nom, dest)
    _copier_table(engine, "card_clusters_global",
                  ["card_name", "cluster_id", "global_frequency", "is_noise_fallback"],
                  familles_lignes)
    _copier_table(engine, "card_neighbors", ["card_name", "rank", "neighbor", "similarity"],
                  voisins_lignes)
    log.info("Modèles posés ; card_clusters_global (%d) et card_neighbors (%d) remplacées.",
             len(familles_lignes), len(voisins_lignes))
    return sauvegarde


# ── Point d'entrée ───────────────────────────────────────────────────────────

def priorite_basse() -> None:
    """Passe le processus en priorité basse : le poste garde la main."""
    try:
        if os.name == "nt":
            import ctypes
            BELOW_NORMAL = 0x4000
            ctypes.windll.kernel32.SetPriorityClass(
                ctypes.windll.kernel32.GetCurrentProcess(), BELOW_NORMAL)
        else:
            os.nice(10)
    except Exception as exc:  # la priorité est un confort, pas une condition
        log.warning("Priorité basse non appliquée : %s", exc)


def main() -> None:
    p = argparse.ArgumentParser(description="Réentraîne les modèles du moteur IA sur la base.")
    p.add_argument("--commanders", type=int, default=0,
                   help="N'utiliser que les decks des N commandants les plus fournis (essai)")
    p.add_argument("--dry-run", action="store_true",
                   help="Tout calculer sans rien remplacer")
    p.add_argument("--work-dir", default=str(DATA / "retrain_work"),
                   help="Dossier de travail (défaut : data/retrain_work)")
    args = p.parse_args()
    priorite_basse()

    t_debut = time.time()
    engine = create_engine(os.environ["DATABASE_URL"])
    travail = Path(args.work_dir)
    if travail.exists():
        shutil.rmtree(travail)
    travail.mkdir(parents=True)

    commandants = None
    if args.commanders:
        with engine.connect() as c:
            commandants = [r[0] for r in c.execute(text(
                "SELECT commander FROM deck_stat_commander_curve ORDER BY decks DESC LIMIT :n"),
                {"n": args.commanders})]
        log.info("Essai sur %d commandants", len(commandants))

    # 1-2. Corpus et Card2Vec
    phrases = lire_corpus(engine, commandants)
    model = entrainer_card2vec(phrases)
    del phrases
    model.save(str(travail / "card2vec.model"))
    cartes = sorted(model.wv.index_to_key)
    matrice = np.array([model.wv[c] for c in cartes], dtype=np.float32)
    del model
    pos = {c: i for i, c in enumerate(cartes)}
    np.save(travail / "card_embeddings.npy", matrice)
    (travail / "card_index.json").write_text(
        json.dumps(pos, ensure_ascii=False, indent=2), encoding="utf-8")
    norm = modeles.normaliser(matrice)

    # 3. Voisins
    t0 = time.time()
    v_idx, v_sim = modeles.voisins(norm, TOP_VOISINS)
    voisins_lignes = [(cartes[i], r + 1, cartes[int(v_idx[i, r])], round(float(v_sim[i, r]), 6))
                      for i in range(len(cartes)) for r in range(v_idx.shape[1])]
    with (travail / "card_neighbors.csv").open("w", encoding="utf-8", newline="") as f:
        import csv
        w = csv.writer(f)
        w.writerow(["card_name", "rank", "neighbor", "similarity"])
        w.writerows(voisins_lignes)
    log.info("Voisins : %d lignes (%.0f s)", len(voisins_lignes), time.time() - t0)

    # 4. Commandants
    noms_cmd, vecs_cmd = embeddings_commandants(engine, pos, matrice)
    np.save(travail / "commander_embeddings.npy", vecs_cmd)
    cmd_pos = {c: i for i, c in enumerate(noms_cmd)}
    (travail / "commander_embeddings.json").write_text(json.dumps({
        "commanders": noms_cmd,
        "commander_to_index": cmd_pos,
        "vector_size": VECTOR_SIZE,
        "embeddings": {c: vecs_cmd[i].tolist() for c, i in cmd_pos.items()},
    }, ensure_ascii=False), encoding="utf-8")

    # 5. Familles
    familles_lignes = familles(engine, cartes, norm)
    with (travail / "card_cluster_full.csv").open("w", encoding="utf-8", newline="") as f:
        import csv
        w = csv.writer(f)
        w.writerow(["card_name", "global_frequency", "cluster_id", "is_noise_fallback"])
        w.writerows((c, g, fam, r) for c, fam, g, r in familles_lignes)

    # 6. XGBoost
    scores = entrainer_xgboost(engine, pos, norm, cmd_pos, modeles.normaliser(vecs_cmd), travail)

    # 7. Garde-fous
    octets = sum((travail / n).stat().st_size for n in EN_LIGNE)
    motifs = modeles.verifier_taille(len(cartes), len(noms_cmd), octets)
    if scores["r2"] < R2_MIN:
        motifs.append(f"R² de {scores['r2']:.3f}, sous le minimum de {R2_MIN}")
    rapport = {
        "date": datetime.now().isoformat(timespec="seconds"),
        "cartes": len(cartes), "commandants": len(noms_cmd),
        "mo_en_ligne": round(octets / 1e6, 1), "xgboost": scores,
        "duree_s": round(time.time() - t_debut), "refus": motifs,
    }
    (travail / "rapport.json").write_text(json.dumps(rapport, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    log.info("Bilan : %d cartes, %d commandants, %.1f Mo chargés en ligne",
             len(cartes), len(noms_cmd), octets / 1e6)
    if motifs:
        log.error("Modèle refusé, l'ancien reste en place : %s", " ; ".join(motifs))
        sys.exit(2)
    if args.dry_run or args.commanders:
        log.info("Essai : rien n'est remplacé. Résultats dans %s", travail)
        return

    # 8. Pose
    sauvegarde = poser(engine, travail, voisins_lignes, familles_lignes)
    shutil.copy2(travail / "rapport.json", sauvegarde / "rapport.json")
    shutil.rmtree(travail)
    log.info("Terminé en %.0f min. Pour revenir en arrière : les fichiers de %s.",
             (time.time() - t_debut) / 60, sauvegarde)


if __name__ == "__main__":
    main()
