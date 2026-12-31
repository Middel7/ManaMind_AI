"""
Router d'import de listes de cartes : lire, vérifier, puis écrire.
Endpoints : /api/import/parse, /upload, /resolve et /confirm.

Rien n'est enregistré avant /confirm. Lire et vérifier une longue liste prend une
à deux secondes : ce travail quitte la boucle d'évènements, qui sert tout le site.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from dataclasses import fields
from typing import Any, NamedTuple

from fastapi import APIRouter, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from sqlalchemy.orm import Session

from .. import collection_store, import_store, user_decks
from ..auth import COOKIE_NAME, get_current_user
from ..commanders import MAX_COMMANDERS, join_commanders
from ..db.engine import SessionLocal
from ..deck_import.catalogue import Catalogue
from ..deck_import.detector import detect
from ..deck_import.models import (
    REJECTED,
    CanonicalDeckImport,
    CanonicalEntry,
    ImportSource,
    ImportStatistics,
    ResolutionStatus,
    Zone,
)
from ..deck_import.parsers.base import MAX_ENTRIES, MAX_NAME, MAX_QUANTITY, clean_line
from ..deck_import.parsers.registry import parse as parse_deck
from ..deck_import.resolver import resolve
from ..disponibilite import Inventaire
from ._shared import _json_response

router = APIRouter()

_MAX_PASTE_BYTES = 2 * 1024 * 1024
_MAX_UPLOAD_BYTES = 5 * 1024 * 1024
_EXTENSIONS = (".txt", ".csv", ".tsv", ".dek", ".cod", ".dck", ".xml", ".json")
_DESTINATIONS = ("deck", "collection")
_DEFAULT_ZONES = [Zone.COMMANDER.value, Zone.MAINBOARD.value]
_RE_KEY = re.compile(r"[A-Za-z0-9\-]{16,64}")
_RE_FINGERPRINT = re.compile(r"[0-9a-f]{64}")

_UNREADABLE = "Cette liste est illisible. Rechargez la page, puis déposez-la de nouveau."


def _user(request: Request) -> dict:
    return get_current_user(mm_token=request.cookies.get(COOKIE_NAME))


def _error(message: str, status_code: int = 400) -> Response:
    return _json_response({"error": message}, status_code=status_code)


async def _body(request: Request) -> dict:
    """Le corps de la requête. Illisible, il compte pour vide : chaque route sait le dire."""
    try:
        body = await request.json()
    except (ValueError, RecursionError):
        return {}
    return body if isinstance(body, dict) else {}


# ── Étape 1 : lire la liste ───────────────────────────────────────────────────

@router.post("/api/import/parse")
async def api_import_parse(request: Request) -> Response:
    """Lit une liste collée, `{"text": "…"}`, sans encore reconnaître les cartes."""
    _user(request)
    text = (await _body(request)).get("text")
    if not isinstance(text, str) or not text.strip():
        return _error("La liste est vide. Collez au moins une carte.")
    raw = text.encode("utf-8", "replace")
    if len(raw) > _MAX_PASTE_BYTES:
        return _error("Texte trop long : 2 Mo au plus. Coupez la liste en deux, "
                      "ou déposez-la sous forme de fichier.", 413)
    return _json_response(await run_in_threadpool(_read_list, raw.decode("utf-8")))


@router.post("/api/import/upload")
async def api_import_upload(request: Request, file: UploadFile) -> Response:
    """Lit un fichier déposé. Même réponse que /parse, avec `filename`."""
    _user(request)
    filename = file.filename or ""
    extension = f".{filename.rsplit('.', 1)[1].lower()}" if "." in filename else ""
    if extension and extension not in _EXTENSIONS:
        return _error(f"Les fichiers {extension} ne sont pas pris en charge. Exportez la liste "
                      "en texte ou en CSV, ou collez-la.", 415)
    content = await file.read(_MAX_UPLOAD_BYTES + 1)
    if len(content) > _MAX_UPLOAD_BYTES:
        return _error("Fichier trop lourd : 5 Mo au plus. Coupez la liste en plusieurs fichiers.", 413)
    if not content.strip():
        return _error("Ce fichier est vide. Exportez de nouveau la liste, ou collez-la.")
    return _json_response({"filename": filename, **await run_in_threadpool(_read_list, content)})


def _read_list(raw: str | bytes) -> dict:
    detection = detect(raw)
    deck = parse_deck(raw)
    return {
        "detection": {
            "source": detection.source.value,
            "source_format": detection.source_format,
            "confidence": detection.confidence,
            "alternatives": detection.alternatives,
            "reasons": detection.reasons,
        },
        "deck": {**deck.to_dict(), "resolved": False},
        # Celle de la liste telle qu'elle a été déposée : après une correction,
        # la même liste redéposée ne se reconnaissait plus et entrait deux fois.
        "fingerprint": import_store.list_fingerprint(_content(e) for e in deck.entries),
    }


# ── Étape 2 : reconnaître les cartes ──────────────────────────────────────────

@router.post("/api/import/resolve")
async def api_import_resolve(request: Request) -> Response:
    """Reconnaît les cartes d'une liste lue et en dresse le bilan (`deck.review`).

    La page y renvoie aussi, seule, une ligne que l'utilisateur vient de corriger.
    """
    user = _user(request)
    try:
        deck = _deck_from_dict((await _body(request)).get("deck"))
    except (TypeError, ValueError, OverflowError):
        return _error(_UNREADABLE)
    return _json_response({"deck": await run_in_threadpool(_verify, user["id"], deck)})


def _verify(user_id: int, deck: CanonicalDeckImport) -> dict:
    with SessionLocal() as session:
        resolve(deck, Catalogue(session))
        inventory = Inventaire.charger(session, user_id)
    answer = {**deck.to_dict(), "resolved": True}
    for entry in answer["entries"]:
        # Les exemplaires importés s'ajouteront à ceux-là : la page le dit avant.
        entry["owned"] = inventory.faits(entry["canonical_name"]).possedees
    return answer


# ── Étape 3 : écrire ──────────────────────────────────────────────────────────

@router.post("/api/import/confirm")
async def api_import_confirm(request: Request) -> Response:
    """Écrit la liste vérifiée dans la collection, dans un nouveau deck, ou les deux.

    - deck : la liste rendue par /resolve, corrections comprises
    - destinations : « collection », « deck », ou les deux
    - zones : les parties de la liste à écrire (commandant et deck principal à défaut)
    - deck_name : facultatif
    - import_key : tirée par la page pour cette liste. Un second envoi avec la même
      clé n'écrit rien et rend la première réponse, avec `already_imported`.
    - fingerprint : celle que /parse ou /upload a rendue avec la liste
    - allow_duplicate : écrire même si la même liste vient d'être importée. Sans lui,
      la réponse est `{"ok": false, "duplicate": {…}}`.
    """
    user = _user(request)
    body = await _body(request)
    try:
        deck = _deck_from_dict(body.get("deck"))
    except (TypeError, ValueError, OverflowError):
        return _error(_UNREADABLE)

    # `destination`, au singulier, reste compris.
    asked = body.get("destinations") or [body.get("destination")]
    if not isinstance(asked, list) or not asked or any(d not in _DESTINATIONS for d in asked):
        return _error("Choisissez où vont ces cartes : votre collection, un deck, ou les deux.")
    zones = body.get("zones", _DEFAULT_ZONES)
    if not isinstance(zones, list) or not zones:
        return _error("Choisissez au moins une partie de la liste à importer.")
    key = body.get("import_key")
    if key is not None and not (isinstance(key, str) and _RE_KEY.fullmatch(key)):
        return _error(_UNREADABLE)

    chosen = [entry for entry in deck.entries if entry.zone.value in zones]
    # Une ligne non reconnue entrerait sous un nom qu'aucune carte ne porte.
    kept = [entry for entry in chosen if entry.resolution_status not in REJECTED]
    lost = [entry for entry in chosen if entry.resolution_status in REJECTED]
    if not kept:
        return _error("Aucune carte reconnue dans cette sélection : il n’y a rien à importer. "
                      "Corrigez une ligne, ou choisissez une autre partie de la liste.")

    fingerprint = body.get("fingerprint")
    if not (isinstance(fingerprint, str) and _RE_FINGERPRINT.fullmatch(fingerprint)):
        fingerprint = import_store.list_fingerprint(_content(entry) for entry in kept)

    destinations = [d for d in _DESTINATIONS if d in asked]
    # Un deck Commander peut avoir deux commandants (Partner, Background,
    # Doctor's companion) : n'en retenir qu'un ferait analyser le deck sous un
    # commandant qui n'existe dans aucune statistique.
    commanders = [entry.canonical_name or entry.raw_name
                  for entry in kept if entry.zone == Zone.COMMANDER][:MAX_COMMANDERS]
    name = (_text(body.get("deck_name"), 120) or _title(commanders) or deck.deck_name
            or "Deck importé")
    deck_id = import_store.deck_id_for(user["id"], key or uuid.uuid4().hex)
    try:
        answer = await run_in_threadpool(
            import_store.import_once, user["id"], key, fingerprint, destinations,
            {entry.zone.value for entry in kept},
            lambda session: _write(session, user["id"], kept, lost, destinations,
                                   join_commanders(commanders), name, deck_id),
            allow_duplicate=body.get("allow_duplicate") is True)
    except import_store.ImportBusy:
        return _error("Un import est déjà en cours sur votre compte. "
                      "Patientez quelques secondes, puis réessayez.", 409)
    if "duplicate" in answer:
        return _json_response({"ok": False, **answer})
    collection_store.invalidate_stats(user["id"])
    return _json_response({"ok": True, **answer})


def _content(entry: CanonicalEntry) -> tuple:
    """Ce qui fait qu'une ligne est la même qu'une autre."""
    return (entry.canonical_name or entry.raw_name, entry.set_code, entry.collector_number,
            entry.finish, entry.language, entry.condition, entry.zone.value, entry.quantity)


def _title(commanders: list[str]) -> str:
    """Les commandants reliés par « / », dans l'ordre où ils sont enregistrés, face avant seule."""
    return " / ".join(sorted((name.split(" // ")[0] for name in commanders), key=str.lower))


def _write(session: Session, user_id: int, kept: list[CanonicalEntry],
           lost: list[CanonicalEntry], destinations: list[str], commander: str, name: str,
           deck_id: str) -> dict:
    """Écrit les destinations demandées. Les nombres rendus sont ceux de l'écriture."""
    deck = collection = None
    errors = [f"Ligne laissée de côté, carte non reconnue : {e.raw_name or e.raw_line}"
              for e in lost[:20]]
    if "deck" in destinations:
        written = _save_to_deck(user_id, commander or "Unknown", name, kept,
                                session=session, deck_id=deck_id)
        deck = {"deck_id": deck_id, "name": name, "commander": commander or None,
                "cards": written.lines, "copies": written.copies}
    if "collection" in destinations:
        written = _save_to_collection(user_id, kept, session=session)
        collection = {"lines": written.lines, "copies": written.copies,
                      "unknown_edition": len(written.unknown_editions)}
    import_store.refresh_statistics(session)
    zones: dict[str, int] = {}
    for entry in kept:
        zones[entry.zone.value] = zones.get(entry.zone.value, 0) + entry.quantity
    return {
        "destination": destinations[0],
        "destinations": destinations,
        "zones": zones,
        "imported": (deck["cards"] if deck else 0) + (collection["lines"] if collection else 0),
        "skipped": len(lost),
        "errors": errors,
        "deck": deck,
        "collection": collection,
    }


class Written(NamedTuple):
    """Ce qu'une destination a reçu."""

    lines: int
    copies: int
    unknown_editions: list[str]


def _save_to_collection(user_id: int, entries: list[CanonicalEntry], *,
                        session: Session | None = None) -> Written:
    """Ajoute les entrées à la collection.

    L'impression, la finition et la langue lues dans la liste sont conservées, pour
    que chaque exemplaire soit identifiable et valorisable.
    """
    result = collection_store.bulk_add(user_id, [{
        "name": entry.canonical_name or entry.raw_name,
        "quantity": entry.quantity,
        "scryfall_id": entry.scryfall_id,
        "set_code": entry.set_code,
        "collector_number": entry.collector_number,
        "finish": entry.finish,
        "language": entry.language,
        "condition": entry.condition,
    } for entry in entries], session=session)
    return Written(result["added"], result["copies"], result["unknown"])


def _save_to_deck(user_id: int, commander: str, deck_name: str, entries: list[CanonicalEntry], *,
                  session: Session | None = None, deck_id: str | None = None) -> Written:
    """Crée un deck et ses cartes, commandants compris : c'est ainsi que l'écran du
    deck les affiche, et qu'on peut désigner le second d'une paire."""
    # Une ligne par nom : user_deck_cards n'en admet qu'une, et une liste qui cite
    # deux fois la même carte (deux impressions d'un terrain de base) échouait.
    per_name: dict[str, int] = defaultdict(int)
    for entry in entries:
        per_name[entry.canonical_name or entry.raw_name] += entry.quantity
    user_decks.create_deck_with_cards(
        session, user_id, deck_id=deck_id or f"import-{uuid.uuid4().hex[:12]}",
        commander=commander, name=deck_name, cards=list(per_name.items()))
    return Written(len(per_name), sum(per_name.values()), [])


# ── Relecture de ce que la page renvoie ───────────────────────────────────────

def _deck_from_dict(data: Any) -> CanonicalDeckImport:
    """Reconstruit la liste que la page renvoie, corrections comprises.

    Rien n'y est tenu pour sûr : les textes sont nettoyés et bornés, les quantités
    ramenées dans les limites. ValueError ou TypeError si la forme ne va pas.
    """
    if not isinstance(data, dict) or not data:
        raise ValueError("liste absente")
    entries = data.get("entries") or []
    if not isinstance(entries, list) or len(entries) > MAX_ENTRIES:
        raise ValueError("lignes illisibles, ou trop nombreuses")
    counts = data.get("statistics")
    counts = counts if isinstance(counts, dict) else {}
    return CanonicalDeckImport(
        source=ImportSource(data.get("source") or "unknown"),
        source_format=_text(data.get("source_format"), 40) or "unknown",
        deck_name=_text(data.get("deck_name"), 120) or None,
        format=_text(data.get("format"), 40) or None,
        entries=[_entry_from_dict(entry) for entry in entries],
        warnings=_texts(data.get("warnings")),
        errors=_texts(data.get("errors")),
        unread=_texts(data.get("unread")),
        statistics=ImportStatistics(**{
            f.name: int(counts.get(f.name) or 0) for f in fields(ImportStatistics)}),
        detected_zones=_texts(data.get("detected_zones")),
    )


def _entry_from_dict(data: Any) -> CanonicalEntry:
    if not isinstance(data, dict):
        raise ValueError("ligne illisible")
    return CanonicalEntry(
        line_number=int(data.get("line_number") or 0),
        raw_line=_text(data.get("raw_line"), 500),
        quantity=min(max(int(data.get("quantity") or 1), 1), MAX_QUANTITY),
        raw_name=_text(data.get("raw_name"), MAX_NAME),
        canonical_name=_text(data.get("canonical_name"), MAX_NAME),
        set_code=_text(data.get("set_code"), 100) or None,
        collector_number=_text(data.get("collector_number"), 20) or None,
        language=_text(data.get("language"), 8) or None,
        condition=_text(data.get("condition"), 40) or None,
        finish=_text(data.get("finish"), 10) or None,
        zone=Zone(data.get("zone") or "mainboard"),
        tags=_texts(data.get("tags")),
        source_identifier=_text(data.get("source_identifier"), 40) or None,
        scryfall_id=_text(data.get("scryfall_id"), 36) or None,
        oracle_id=_text(data.get("oracle_id"), 36) or None,
        cardmarket_product_id=int(data.get("cardmarket_product_id") or 0) or None,
        resolution_status=ResolutionStatus(data.get("resolution_status") or "unresolved"),
        confidence=int(data.get("confidence") or 0),
        warnings=_texts(data.get("warnings")),
    )


def _text(value: Any, limit: int) -> str:
    return clean_line(value).strip()[:limit] if isinstance(value, str) else ""


def _texts(values: Any) -> list[str]:
    return [_text(value, 500) for value in values[:200]] if isinstance(values, list) else []
