"""Un import confirmé deux fois n'est écrit qu'une fois.

La page tire une clé par liste vérifiée et la garde pour tous ses essais. La
première confirmation dépose un reçu dans la même transaction que les cartes :
après une coupure, le nouvel essai retrouve ce reçu et rend le même résultat, au
lieu de créer un second deck ou de doubler la collection.

La même liste peut aussi revenir sous une autre clé — second onglet, fichier
redéposé. Son empreinte la trahit : on demande alors confirmation, sans
interdire. Posséder deux fois le même préconstruit n'a rien d'anormal.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from manamind.db.engine import SessionLocal

_KEEP = timedelta(days=30)
_RECENT = timedelta(hours=24)
# Espace de noms du verrou consultatif : sa valeur est arbitraire, mais propre à l'import.
_LOCK_SPACE = 1307
_LOCK_NOT_AVAILABLE = "55P03"


class ImportBusy(Exception):
    """Un autre import du même compte n'a pas rendu la main à temps."""


def import_once(user_id: int, key: str | None, fingerprint: str, destinations: Iterable[str],
                zones: Iterable[str], work: Callable[[Session], dict], *,
                allow_duplicate: bool = False) -> dict:
    """Exécute `work` dans une seule transaction, et une seule fois par clé.

    `work` rend ce qu'il a écrit : `{"deck": {…} | None, "collection": {…} | None,
    "zones": {partie: exemplaires}, …}`. Un essai de plus rend le même résultat avec
    `already_imported`.
    Si l'une de ces parties de la même liste vient d'être importée vers l'une de ces
    destinations, rien n'est écrit et la réponse est `{"duplicate": …}`, sauf
    `allow_duplicate`.
    """
    try:
        with SessionLocal() as session, session.begin():
            if not key:
                return {**work(session), "already_imported": False}
            _wait_turn(session, user_id)
            receipt = session.execute(text("""
                SELECT result FROM user_import_receipts
                WHERE user_id = :uid AND import_key = :key
            """), {"uid": user_id, "key": key}).scalar()
            if receipt:
                return {**json.loads(receipt), "already_imported": True}
            if not allow_duplicate:
                twin = _recent_twin(session, user_id, fingerprint, set(destinations), set(zones))
                if twin:
                    return {"duplicate": twin}

            result = work(session)
            now = datetime.now(timezone.utc)
            session.execute(text("""
                DELETE FROM user_import_receipts WHERE user_id = :uid AND created_at < :limit
            """), {"uid": user_id, "limit": (now - _KEEP).isoformat(" ")})
            session.execute(text("""
                INSERT INTO user_import_receipts (user_id, import_key, fingerprint, result, created_at)
                VALUES (:uid, :key, :fingerprint, :result, :now)
            """), {"uid": user_id, "key": key, "fingerprint": fingerprint,
                   "result": json.dumps(result, ensure_ascii=False), "now": now.isoformat(" ")})
            return {**result, "already_imported": False}
    except OperationalError as exc:
        if getattr(exc.orig, "pgcode", None) == _LOCK_NOT_AVAILABLE:
            raise ImportBusy from exc
        raise


def refresh_statistics(session: Session) -> None:
    """Fait recompter à PostgreSQL les lignes de chaque compte, après un import.

    Un compte absent de ses statistiques est estimé à une ligne. Après un premier
    import de 2 000 cartes, il joignait donc la collection aux decks ligne à ligne,
    et « Mes decks » mettait 25 s à s'ouvrir jusqu'à la prochaine mise à jour
    automatique. Une seule colonne suffit à l'estimation : 20 ms.
    """
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("ANALYZE user_collection (user_id), user_deck_cards (user_id)"))


def list_fingerprint(lines: Iterable[tuple]) -> str:
    """L'empreinte d'une liste, quel que soit l'ordre de ses lignes."""
    content = json.dumps(sorted([str(value or "") for value in line] for line in lines))
    return hashlib.sha256(content.encode()).hexdigest()


def deck_id_for(user_id: int, key: str) -> str:
    """Le même identifiant à chaque essai : la contrainte d'unicité des decks
    refuserait le double que le reçu aurait laissé passer."""
    return f"import-{hashlib.sha256(f'{user_id}:{key}'.encode()).hexdigest()[:12]}"


def _wait_turn(session: Session, user_id: int) -> None:
    """Fait passer les imports d'un compte l'un après l'autre.

    Deux onglets confirmés au même moment portent deux clés : sans attendre,
    aucun ne verrait le reçu de l'autre. Le verrou tombe avec la transaction.
    """
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SET LOCAL lock_timeout = '20s'"))
        session.execute(text("SELECT pg_advisory_xact_lock(:space, :uid)"),
                        {"space": _LOCK_SPACE, "uid": user_id})


def _recent_twin(session: Session, user_id: int, fingerprint: str,
                 destinations: set[str], zones: set[str]) -> dict | None:
    """Ce que cette liste a déjà écrit aujourd'hui aux mêmes endroits, ou None.

    La même liste importée comme deck, puis comme collection, n'est pas un
    doublon ; ni sa réserve après son deck principal, ni celle dont le deck a été
    supprimé depuis. Les exemplaires annoncés sont ceux qui entreraient une seconde
    fois, qu'un import les ait écrits ou plusieurs.
    """
    rows = session.execute(text("""
        SELECT result, created_at FROM user_import_receipts
        WHERE user_id = :uid AND fingerprint = :fingerprint ORDER BY created_at DESC
    """), {"uid": user_id, "fingerprint": fingerprint}).fetchall()
    latest, deck, copies = None, None, {}
    for row in rows:
        age = datetime.now(timezone.utc) - _aware(row.created_at)
        if age > _RECENT:
            break
        result = json.loads(row.result)
        again = {zone: count for zone, count in result["zones"].items() if zone in zones}
        if not again:
            continue
        made = "deck" in destinations and result["deck"]
        if made and _deck_exists(session, user_id, made["deck_id"]):
            deck = deck or made
            latest = latest or age
        if "collection" in destinations and result["collection"]:
            copies = again | copies
            latest = latest or age
    if latest is None:
        return None
    return {"minutes": max(0, int(latest.total_seconds() // 60)), "deck": deck,
            "collection": {"copies": sum(copies.values())} if copies else None}


def _deck_exists(session: Session, user_id: int, deck_id: str) -> bool:
    return session.execute(text("""
        SELECT 1 FROM user_moxfield_decks WHERE user_id = :uid AND deck_id = :did
    """), {"uid": user_id, "did": deck_id}).scalar() is not None


def _aware(value: datetime | str) -> datetime:
    """SQLite, sur lequel tournent les tests, rend les dates en texte."""
    return value if isinstance(value, datetime) else datetime.fromisoformat(value)
