#!/usr/bin/env python3
"""Projette les données brutes mox_* vers deck_stat_commander + deck_stat_global.

Remplace import_decklists_to_postgres.py : même logique, source SQL au lieu de CSV.

Usage :
    # Un seul commandant (appelé automatiquement après chaque scrape)
    .venv\\Scripts\\python.exe scripts/mox_to_stats.py --commander "Doctor Doom, King of Latveria"

    # Recalcul complet (tous les commandants en base)
    .venv\\Scripts\\python.exe scripts/mox_to_stats.py

    # Recalcul des stats globales seulement (IDF)
    .venv\\Scripts\\python.exe scripts/mox_to_stats.py --global-only
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

import os  # noqa: E402

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import sessionmaker, Session  # noqa: E402

from manamind import commander_curve  # noqa: E402
from manamind.commanders import commander_keys  # noqa: E402
from manamind.precons import card_key, commander_precons, deck_weights  # noqa: E402


def _make_session(db_url: str) -> Session:
    engine = create_engine(db_url)
    return sessionmaker(bind=engine)()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger(__name__)

BATCH_SIZE = 500


# ── Projection par commandant ─────────────────────────────────────────────────

def project_commander(commander: str, session: object) -> dict:
    """Projette deck_cards → deck_stat_commander pour un commandant.

    Retourne {"decks": int, "cards": int} ou {"decks": 0} si rien en base.
    """
    deck_ids = session.execute(
        text("SELECT DISTINCT deck_id FROM deck_cards WHERE commander = :cmd"),
        {"cmd": commander},
    ).scalars().all()
    total_decks = len(deck_ids)

    # Purge systématique : les stats de ce commandant sont réécrites ci-dessous,
    # ou bien il n'a plus de decks / plus de cartes et elles doivent disparaître.
    session.execute(
        text("DELETE FROM deck_stat_commander WHERE commander = :cmd"),
        {"cmd": commander},
    )

    # La courbe de reference suit le meme sort que les taux d'inclusion : elle
    # est reecrite depuis les decks du moment, ou effacee s'il n'en reste aucun.
    commander_curve.refresh(session, commander)

    if total_decks == 0:
        session.commit()
        return {"decks": 0, "cards": 0}

    # Pour chaque carte (hors commandant), les decks qui la jouent.
    decks_by_card: dict[str, set[str]] = {}
    deck_cards: dict[str, set[str]] = {deck_id: set() for deck_id in deck_ids}
    for deck_id, card_name in session.execute(
        text("""
            SELECT DISTINCT deck_id, card_name
            FROM deck_cards
            WHERE commander = :cmd
              AND is_commander = false
        """),
        {"cmd": commander},
    ):
        decks_by_card.setdefault(card_name, set()).add(deck_id)
        deck_cards[deck_id].add(card_key(card_name))

    # Le taux d'inclusion pondère chaque deck par son écart au précon : une
    # liste sortie de la boîte sans retouche ne compte presque pas. Le nombre
    # de decks, lui, reste le compte brut.
    weights = deck_weights(deck_cards, commander_precons(session, commander))
    total_weight = sum(weights.values())

    rows = [
        SimpleNamespace(card_name=name, decks_with_card=len(decks),
                        weight=sum(weights[d] for d in decks))
        for name, decks in decks_by_card.items()
    ]

    # Quelques decks publics listent leur commandant avec les autres cartes au
    # lieu de la zone de commandement : `is_commander` y est faux et il devient
    # une carte du deck, jouee par une poignee de listes. Le taux d'inclusion
    # derisoire qui en resultait le faisait passer pour la premiere carte a
    # retirer. Un commandant n'est pas une carte que l'on choisit : il n'a rien
    # a faire dans ses propres statistiques.
    cmd_keys = commander_keys(commander)
    rows = [r for r in rows if r.card_name.strip().lower() not in cmd_keys]

    if not rows:
        session.commit()
        return {"decks": total_decks, "cards": 0}

    # Insérer par batch
    stat_rows = [
        {
            "commander": commander,
            "card_name": r.card_name,
            "decks_with_card": r.decks_with_card,
            "total_decks": total_decks,
            "inclusion_rate": round(r.weight / total_weight * 100, 4),
        }
        for r in rows
    ]

    for i in range(0, len(stat_rows), BATCH_SIZE):
        session.execute(
            text("""
                INSERT INTO deck_stat_commander
                    (commander, card_name, decks_with_card, total_decks, inclusion_rate)
                VALUES
                    (:commander, :card_name, :decks_with_card, :total_decks, :inclusion_rate)
                ON CONFLICT ON CONSTRAINT uq_deck_stat_commander_card DO UPDATE SET
                    decks_with_card = EXCLUDED.decks_with_card,
                    total_decks     = EXCLUDED.total_decks,
                    inclusion_rate  = EXCLUDED.inclusion_rate,
                    computed_at     = now()
            """),
            stat_rows[i : i + BATCH_SIZE],
        )

    session.commit()
    return {"decks": total_decks, "cards": len(stat_rows)}


# ── Stats globales (IDF) ──────────────────────────────────────────────────────

def recompute_global_stats(session: object) -> int:
    """Recalcule deck_stat_global depuis deck_stat_commander. Retourne le nb de cartes."""
    log.info("Recalcul des statistiques globales (IDF)…")

    session.execute(text("TRUNCATE TABLE deck_stat_global"))

    session.execute(text("""
        INSERT INTO deck_stat_global
            (card_name, decks_count, total_decks, global_frequency, commanders_count, idf)
        SELECT
            card_name,
            SUM(decks_with_card)                                                    AS decks_count,
            SUM(total_decks)                                                        AS total_decks,
            ROUND(
                (SUM(decks_with_card)::float / NULLIF(SUM(total_decks), 0) * 100)::numeric, 4
            )                                                                       AS global_frequency,
            COUNT(DISTINCT commander)                                               AS commanders_count,
            0.0                                                                     AS idf
        FROM deck_stat_commander
        GROUP BY card_name
        ON CONFLICT ON CONSTRAINT uq_deck_stat_global_card_name DO UPDATE SET
            decks_count      = EXCLUDED.decks_count,
            total_decks      = EXCLUDED.total_decks,
            global_frequency = EXCLUDED.global_frequency,
            commanders_count = EXCLUDED.commanders_count,
            computed_at      = now()
    """))
    session.commit()

    n_cmd = session.execute(
        text("SELECT COUNT(DISTINCT commander) FROM deck_stat_commander")
    ).scalar() or 1

    session.execute(text(f"""
        UPDATE deck_stat_global
        SET idf = LN({n_cmd}.0 / GREATEST(commanders_count, 1))
    """))
    session.commit()

    return session.execute(text("SELECT COUNT(*) FROM deck_stat_global")).scalar() or 0


# ── Point d'entrée ────────────────────────────────────────────────────────────

def _commanders(session, table: str) -> list[str]:
    """Les commandants qu'une table connaît à cet instant."""
    return [row[0] for row in session.execute(text(
        f"SELECT DISTINCT commander FROM {table} WHERE commander IS NOT NULL ORDER BY commander"
    )).fetchall()]


def main() -> None:
    parser = argparse.ArgumentParser(description="mox_* → deck_stat_commander + deck_stat_global")
    parser.add_argument("--db", default=os.environ.get("DATABASE_URL"),
                        help="URL SQLAlchemy (défaut : DATABASE_URL du .env)")
    parser.add_argument("--commander", default=None,
                        help="Projeter un seul commandant (omis = tous)")
    parser.add_argument("--global-only", action="store_true",
                        help="Recalculer uniquement deck_stat_global (IDF), sans toucher aux stats par commandant")
    args = parser.parse_args()

    if not args.db:
        sys.exit("aucune base : passez --db ou définissez DATABASE_URL")

    session = _make_session(args.db)
    try:
        if args.global_only:
            n = recompute_global_stats(session)
            log.info("deck_stat_global : %d cartes distinctes.", n)
            return

        commanders = [args.commander] if args.commander else _commanders(session, "deck_cards")
        if not commanders:
            sys.exit("deck_cards est vide : rien à calculer, les statistiques restent en place.")

        log.info("%d commandant(s) à projeter.", len(commanders))

        t0 = time.time()
        total_decks = 0
        total_cards = 0

        for i, cmd in enumerate(commanders, 1):
            stats = project_commander(cmd, session)
            total_decks += stats["decks"]
            total_cards += stats["cards"]

            if i % 50 == 0 or i == len(commanders):
                elapsed = time.time() - t0
                log.info(
                    "  [%d/%d] %d decks | %d entrées stat | %.0fs",
                    i, len(commanders), total_decks, total_cards, elapsed,
                )

        if not args.commander:
            # Un commandant disparu de deck_cards (decks supprimés, nom normalisé
            # autrement) n'est plus dans la liste ci-dessus : rien n'a réécrit ses
            # statistiques, qui survivraient indéfiniment. Elles partent ici, et
            # non avec un TRUNCATE avant de commencer : le site lit ces tables
            # pendant les vingt minutes du calcul, et gardait en mémoire un
            # référentiel à moitié rempli.
            tables = ("deck_stat_commander", "deck_stat_commander_curve")
            counted = {name for table in tables for name in _commanders(session, table)}
            # Les decks se relisent après les statistiques : un commandant collecté
            # pendant le calcul a ses decks en base avant elles, et ne passe pas
            # pour disparu.
            gone = sorted(counted.difference(_commanders(session, "deck_cards")))
            for table in tables:
                session.execute(
                    text(f"DELETE FROM {table} WHERE commander = ANY(CAST(:noms AS text[]))"),
                    {"noms": gone})
            session.commit()
            n = recompute_global_stats(session)
            log.info("deck_stat_global : %d cartes distinctes.", n)

        log.info("Terminé en %.1fs.", time.time() - t0)
    finally:
        session.close()


if __name__ == "__main__":
    main()
