"""Format canonique du ou des commandants d'un deck.

Un deck Commander peut en avoir deux : Partner, Background, Doctor's
companion. Les deux tiennent dans une seule chaine, « A & B », les noms
ranges par ordre alphabetique pour que la meme paire s'ecrive toujours de la
meme facon quel que soit le deckbuilder d'origine. C'est sous cette forme que
les tables de reference (deck_stat_commander, commander_clusters, deck_cards)
indexent les decks publics : une paire mal ordonnee, ou reduite a un seul de
ses deux noms, n'y trouve aucune statistique et rend toute analyse muette.

« // » ne separe pas deux commandants : ce sont les deux faces d'une meme
carte recto-verso, qui ne compte que pour un.
"""

from __future__ import annotations

import re
from collections.abc import Container, Iterable

SEPARATOR = " & "

# Les regles du format n'autorisent pas un troisieme commandant.
MAX_COMMANDERS = 2

# « + » a longtemps servi de separateur cote import Moxfield : il est encore
# accepte en lecture, mais plus jamais ecrit. Aucun nom de carte ne le porte —
# les cartes coupees s'ecrivent « Fire // Ice ».
_SPLIT = re.compile(r"\s*[&+]\s*")


def split_commanders(raw: str | None) -> list[str]:
    """Les commandants portes par une chaine, dans leur ordre d'ecriture."""
    if not raw:
        return []
    return [part.strip() for part in _SPLIT.split(raw) if part.strip()]


def commander_names(raw: str | None, known: Container[str]) -> list[str]:
    """Les commandants d'une chaîne, une fois recollés les noms qui portent un « & ».

    `known` contient les noms que le catalogue connaît. « Minsc & Boo, Timeless
    Heroes » n'est qu'une carte ; « Bebop, Skull & Crossbones & Rocksteady, Mutant
    Marauder » en est deux.
    """
    parts, names = split_commanders(raw), []
    while parts:
        size = next(n for n in range(len(parts), 0, -1)
                    if n == 1 or SEPARATOR.join(parts[:n]) in known)
        names.append(SEPARATOR.join(parts[:size]))
        del parts[:size]
    return names


def join_commanders(names: Iterable[str]) -> str:
    """Ecrit des commandants sous leur forme canonique.

    Les doublons sont ecartes, la casse d'origine conservee. Un nom qui porte
    lui-meme un « & » (« Leo, Chaos & Order ») rendrait la chaine ambigue au
    redecoupage : la paire garde alors l'ordre donne plutot que d'etre triee,
    faute de mieux — mieux vaut un ordre imprevisible qu'un commandant perdu.
    """
    unique: list[str] = []
    seen: set[str] = set()
    for name in names:
        cleaned = (name or "").strip()
        key = cleaned.lower()
        if cleaned and key not in seen:
            seen.add(key)
            unique.append(cleaned)

    if len(unique) > 1 and any("&" in name for name in unique):
        return SEPARATOR.join(unique)
    return SEPARATOR.join(sorted(unique, key=str.lower))


def commander_spellings(raw: str | None) -> list[str]:
    """Les noms sous lesquels les statistiques peuvent ranger ce commandant.

    Le sien d'abord. Puis la paire remise dans l'ordre : « Minsc & Boo, Timeless
    Heroes », une seule carte, y est écrite « Boo, Timeless Heroes & Minsc ». Puis
    chacun des deux, faute de decks qui les réunissent.
    """
    parts = split_commanders(raw)
    return list(dict.fromkeys([raw.strip(), join_commanders(parts), *parts])) if parts else []


def can_lead(type_line: str | None, oracle_text: str | None = "") -> bool:
    """Une carte peut-elle occuper la zone de commandement ?

    Une créature, un véhicule ou un vaisseau légendaire ; un arrière-plan, au
    côté de son commandant ; et toute carte dont le texte le dit.
    """
    face = (type_line or "").split("//")[0]
    return (("Legendary" in face
             and any(kind in face for kind in ("Creature", "Vehicle", "Spacecraft")))
            or "Background" in face
            or "can be your commander" in (oracle_text or ""))


def _front_face(name: str) -> str:
    """La face avant d'un nom, ou le nom lui-meme s'il n'en a qu'une."""
    return name.split(" // ")[0].strip()


def commander_keys(raw: str | None) -> set[str]:
    """Les ecritures sous lesquelles ce commandant peut figurer dans une liste.

    Une carte recto-verso s'ecrit tantot sous son nom complet, « A // B »,
    tantot sous sa seule face avant, selon le deckbuilder d'origine : les deux
    designent la meme carte, et n'en comparer qu'une la laisse passer.
    """
    keys: set[str] = set()
    for name in split_commanders(raw):
        cleaned = name.strip().lower()
        if not cleaned:
            continue
        keys.add(cleaned)
        keys.add(_front_face(cleaned))
    return keys


def is_commander(raw: str | None, card_name: str) -> bool:
    """Cette carte est-elle l'un des commandants du deck ?

    « Minsc & Boo, Timeless Heroes » est une seule carte : elle l'est si le deck en
    porte les deux moitiés.
    """
    parts = split_commanders((card_name or "").lower())
    keys = commander_keys(raw)
    return bool(parts) and all(part in keys or _front_face(part) in keys for part in parts)
