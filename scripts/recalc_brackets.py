#!/usr/bin/env python3
"""Recalcule le bracket de tous les decks récupérés (table deck_cards).

Le bracket enregistré était celui affiché par le site d'origine. Il est
remplacé par le plancher que calcule l'application (manamind.deck_bracket),
avec les règles en vigueur. Les nouveaux decks reçoivent ce calcul dès leur
enregistrement ; ce script sert après un changement de règles.

Avant toute écriture, le bracket d'origine de chaque deck est sauvegardé dans
data/brackets_backup/<date>.csv.

Usage :
    .venv\\Scripts\\python.exe scripts/recalc_brackets.py --dry-run
    .venv\\Scripts\\python.exe scripts/recalc_brackets.py
"""
from __future__ import annotations

import argparse
import csv
import io
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from sqlalchemy import create_engine, text  # noqa: E402

from manamind.deck_bracket import (  # noqa: E402
    BRACKET_NAMES, bracket_from_names, sensitive_cards,
)

# Decks écrits par transaction : assez pour avancer vite, assez peu pour
# qu'une interruption ne perde que le dernier lot.
LOT = 20_000


def main() -> None:
    import os
    p = argparse.ArgumentParser(description="Recalcule le bracket des decks récupérés.")
    p.add_argument("--dry-run", action="store_true", help="Calculer sans rien écrire")
    args = p.parse_args()

    engine = create_engine(os.environ["DATABASE_URL"], future=True)
    t0 = time.time()

    with engine.connect() as conn:
        sensitive = sensitive_cards(conn)
        # deck_cards garde les noms tels que la liste les donne : on cherche
        # chaque carte sensible sous sa casse d'origine, nom complet et face
        # avant, pour profiter de l'index sur card_name.
        rows = conn.execute(text("""
            SELECT DISTINCT name FROM scryfall_cards
            WHERE lower(name) = ANY(:noms) OR lower(split_part(name, ' // ', 1)) = ANY(:noms)
        """), {"noms": sorted(sensitive)}).scalars().all()
        variantes = sorted({n for name in rows for n in (name, name.split(" // ", 1)[0])})
        print(f"{len(sensitive)} noms de cartes sensibles, {len(variantes)} graphies cherchées")

        cartes: dict[str, list[str]] = defaultdict(list)
        for deck_id, card_name in conn.execute(text("""
            SELECT deck_id, card_name FROM deck_cards WHERE card_name = ANY(:noms)
        """), {"noms": variantes}):
            cartes[deck_id].append(card_name)
        print(f"{len(cartes)} decks contiennent au moins une carte sensible "
              f"({time.time() - t0:.0f} s)")

        anciens = dict(conn.execute(text("""
            SELECT deck_id, MIN(bracket)::int FROM deck_cards GROUP BY deck_id
        """)).fetchall())
        print(f"{len(anciens)} decks en base ({time.time() - t0:.0f} s)")

    nouveaux = {deck_id: bracket_from_names(cartes.get(deck_id, ()), sensitive)
                for deck_id in anciens}
    a_changer = {d: b for d, b in nouveaux.items() if anciens[d] != b}

    print("\nRépartition après recalcul :")
    for value, n in sorted(Counter(nouveaux.values()).items()):
        print(f"  {value} · {BRACKET_NAMES[value]:<13} {n:>8}")
    print("Répartition d'origine :")
    for value, n in sorted(Counter(anciens.values()).items(), key=lambda x: (x[0] is None, x[0])):
        print(f"  {value!s:<17} {n:>8}")
    print(f"\n{len(a_changer)} decks changent de bracket.")

    if args.dry_run:
        print("Essai : rien n'est écrit.")
        return

    dossier = ROOT / "data" / "brackets_backup"
    dossier.mkdir(parents=True, exist_ok=True)
    sauvegarde = dossier / f"{datetime.now():%Y%m%d-%H%M%S}.csv"
    with sauvegarde.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["deck_id", "bracket"])
        w.writerows(sorted(anciens.items(), key=lambda x: x[0]))
    print(f"Brackets d'origine sauvegardés : {sauvegarde}")

    ids = sorted(a_changer)
    for debut in range(0, len(ids), LOT):
        lot = ids[debut:debut + LOT]
        buf = io.StringIO()
        csv.writer(buf).writerows((d, a_changer[d]) for d in lot)
        buf.seek(0)
        with engine.begin() as conn:
            conn.execute(text(
                "CREATE TEMP TABLE _brackets (deck_id text, bracket smallint) ON COMMIT DROP"))
            curseur = conn.connection.dbapi_connection.cursor()
            curseur.copy_expert("COPY _brackets FROM STDIN WITH (FORMAT csv)", buf)
            conn.execute(text("""
                UPDATE deck_cards d SET bracket = b.bracket
                FROM _brackets b WHERE d.deck_id = b.deck_id
            """))
        print(f"  {min(debut + LOT, len(ids))}/{len(ids)} decks écrits "
              f"({time.time() - t0:.0f} s)", flush=True)

    print(f"Terminé en {(time.time() - t0) / 60:.0f} min.")


if __name__ == "__main__":
    main()
