"""Denon / Numark Engine DJ: Engine Library/Database2/m.db."""

from __future__ import annotations

import os
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from ..model import Library, Playlist, Track, to_int
from ._sqlite import snapshot, tree_path


def _camelot(value: object) -> str:
    """Engine numbers keys round the circle of fifths: 0 = C major (8B), 1 = A minor (8A), 2 = G major..."""
    if not isinstance(value, int) or not 0 <= value < 24:
        return ""
    return f"{(value // 2 + 7) % 12 + 1}{'A' if value % 2 else 'B'}"


def _in_order(rows: list[tuple]) -> list[tuple]:
    """Engine keeps order as a linked list of (id, next id, ...), ending in 0."""
    by_next = {r[1]: r for r in rows}
    out, current, seen = [], by_next.get(0), set()
    while current and current[0] not in seen:
        seen.add(current[0])
        out.append(current)
        current = by_next.get(current[0])
    out.reverse()
    return out + [r for r in rows if r[0] not in seen]


def read(library: Path, source: str) -> Library:
    lib = Library(source, "Engine DJ", str(library))
    with snapshot(library / "Database2" / "m.db") as con:
        rows = con.execute(
            "SELECT id, path, filename, title, artist, album, genre, bpm, bpmAnalyzed, key, length, year, comment, "
            "dateAdded FROM Track")
        for i, path, name, title, artist, album, genre, bpm, analysed, key, secs, year, comment, added in rows:
            when = datetime.fromtimestamp(added, timezone.utc).strftime("%Y-%m-%d") if to_int(added) > 0 else ""
            lib.tracks[str(i)] = Track(
                source, str(i), title or Path(name or path or "").stem, artist or "", album or "", genre or "",
                round(float(analysed or bpm or 0), 2), _camelot(key), to_int(secs), to_int(year), 0, comment or "",
                os.path.normpath(library / path) if path else "", when)
        entries = defaultdict(list)
        for i, following, pid, tid in con.execute("SELECT id, nextEntityId, listId, trackId FROM PlaylistEntity"):
            entries[pid].append((i, following, str(tid)))
        nodes = con.execute("SELECT id, nextListId, title, parentListId FROM Playlist").fetchall()
    names = {str(n[0]): n[2] or "" for n in nodes}
    parents = {str(n[0]): str(n[3]) for n in nodes}
    for parent in dict.fromkeys(n[3] for n in nodes):
        for i, *_ in _in_order([n for n in nodes if n[3] == parent]):
            lib.playlists.append(
                Playlist(tree_path(str(i), names, parents), [r[2] for r in _in_order(entries[i])]))
    return lib
