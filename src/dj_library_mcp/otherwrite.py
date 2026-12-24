"""Adds a playlist to a Serato, Traktor or Engine DJ library, on a stick or on the computer, and takes it off again.

The same rules as for rekordbox sticks: back up first, change a copy, check it, swap it in, read it back. A layout that
is not known is refused. These writers follow the documented formats but were not tried with real hardware yet.
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import tempfile
import time
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import quoteattr

from . import export
from .model import Library, Track
from .readers import engine, serato, traktor
from .store import playable
from .usbwrite import MAX_TRACKS, CannotWrite, _put, _sha, _view, clean_name

APPS = {"Serato DJ": ("serato",), "Traktor": ("traktor",), "Engine DJ": ("engine dj", "enginedj")}
READ: dict[str, Callable[[Path, str], Library]] = {
    "Serato DJ": serato.read, "Traktor": traktor.read, "Engine DJ": engine.read}


def _check_closed(app: str) -> None:
    import psutil

    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower().startswith(APPS[app]):
            raise CannotWrite(f"{app} is open. Close it first.")


def _backups() -> Path:
    return export.output_dir() / "Other backups"


def _view_of(lib: Library) -> tuple:
    return _view(lib)[:2]


# --- the three formats --------------------------------------------------------------------------


def _traktor(nml: Path, tracks: list[Track], name: str) -> None:
    from defusedxml import ElementTree

    raw = nml.read_bytes()
    text = raw.decode("utf-8")
    keys = {}
    for e in ElementTree.fromstring(raw).iterfind("./COLLECTION/ENTRY"):
        loc = e.find("LOCATION")
        if loc is not None:
            where = (loc.get("VOLUME", ""), loc.get("DIR", ""), loc.get("FILE", ""))
            keys[traktor._file_path(*where)] = "".join(where)
    entries = "".join(f'<ENTRY><PRIMARYKEY TYPE="TRACK" KEY={quoteattr(keys[t.path])}></PRIMARYKEY></ENTRY>\n'
                      for t in tracks)
    node = (f'<NODE TYPE="PLAYLIST" NAME={quoteattr(name)}><PLAYLIST ENTRIES="{len(tracks)}" TYPE="LIST" '
            f'UUID="{uuid.uuid4().hex}">{entries}</PLAYLIST>\n</NODE>\n')
    top = list(re.finditer(r'<NODE TYPE="FOLDER" NAME="\$ROOT">\s*<SUBNODES COUNT="(\d+)">', text))
    if len(top) != 1:
        raise CannotWrite("This Traktor collection is not laid out as expected, so it was not changed.")
    m = top[0]
    head = text[m.start() : m.end()].replace(f'COUNT="{m.group(1)}"', f'COUNT="{int(m.group(1)) + 1}"')
    nml.write_bytes((text[: m.start()] + head + "\n" + node + text[m.end() :]).encode("utf-8"))


def _engine(db: Path, tracks: list[Track], name: str) -> None:
    con = sqlite3.connect(db)
    try:
        def columns(table: str) -> set[str]:
            return {r[1] for r in con.execute(f"PRAGMA table_info({table})")}

        lists, entries = columns("Playlist"), columns("PlaylistEntity")
        if not {"id", "title", "parentListId", "nextListId"} <= lists or lists - {
                "id", "title", "parentListId", "nextListId", "isPersisted", "lastEditTime", "isExplicitlyExported"} or (
                not {"id", "listId", "trackId", "nextEntityId"} <= entries or entries - {
                    "id", "listId", "trackId", "nextEntityId", "databaseUuid", "membershipReference"}):
            raise CannotWrite("This Engine DJ library has a version that this tool does not know yet.")
        with con:
            last = con.execute("SELECT id FROM Playlist WHERE parentListId=0 AND nextListId=0").fetchall()
            if len(last) > 1:
                raise CannotWrite("The playlists in this Engine DJ library are not in order, so it was not changed.")
            row: dict[str, object] = {"title": name, "parentListId": 0, "nextListId": 0}
            extra = {"isPersisted": 1, "lastEditTime": f"{datetime.now():%Y-%m-%d %H:%M:%S}", "isExplicitlyExported": 1}
            row |= {k: v for k, v in extra.items() if k in lists}
            new = con.execute(f"INSERT INTO Playlist({','.join(row)}) VALUES ({','.join('?' * len(row))})",
                              tuple(row.values())).lastrowid
            new = con.execute("SELECT max(id) FROM Playlist WHERE title=? AND parentListId=0", (name,)
                              ).fetchone()[0] or new
            if last:  # the library's own triggers may have done this already
                con.execute("UPDATE Playlist SET nextListId=? WHERE id=? AND nextListId=0", (new, last[0][0]))
            shared: dict[str, object] = {}
            if "databaseUuid" in entries:
                shared["databaseUuid"] = con.execute("SELECT uuid FROM Information").fetchone()[0]
            if "membershipReference" in entries:
                shared["membershipReference"] = 0
            before = None
            for t in tracks:
                row = {"listId": new, "trackId": int(t.id), "nextEntityId": 0} | shared
                con.execute(f"INSERT INTO PlaylistEntity({','.join(row)}) VALUES ({','.join('?' * len(row))})",
                            tuple(row.values()))
                here = con.execute("SELECT max(id) FROM PlaylistEntity WHERE listId=?", (new,)).fetchone()[0]
                if before:
                    con.execute("UPDATE PlaylistEntity SET nextEntityId=? WHERE id=? AND nextEntityId=0",
                                (here, before))
                before = here
        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise CannotWrite("The updated Engine DJ library did not pass its integrity check.")
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()


# --- putting it together ------------------------------------------------------------------------


def _verify(before: Library, after: Library, name: str, tracks: list[Track]) -> None:
    old, new = _view_of(before), _view_of(after)
    rest = [p for p in new[1] if p[0] != name]
    mine = [p for p in after.playlists if p.path == name]
    if new[0] != old[0] or rest != old[1] or len(mine) != 1 or [
            t.path for t in after.tracks_of(mine[0])] != [t.path for t in tracks]:
        raise CannotWrite("The check of the new playlist failed.")


def add_playlist(lib: Library, tracks: list[Track], name: str) -> dict[str, object]:
    name, place = clean_name(name), Path(lib.location)
    if not 1 <= len(tracks) <= MAX_TRACKS:
        raise CannotWrite(f"A playlist needs 1 to {MAX_TRACKS} tracks.")
    if any(t.source != lib.source for t in tracks):
        raise CannotWrite(f"All songs have to come from {lib.source}.")
    if len({t.id for t in tracks}) != len(tracks):
        raise CannotWrite("A song is in the list twice.")
    gone = [t.title for t in tracks if not playable(t)]
    if gone:
        raise CannotWrite(f"These music files are missing: {', '.join(gone[:10])}.")
    _check_closed(lib.app)
    read = READ[lib.app]
    before = read(place, lib.source)
    if any(p.path.casefold() == name.casefold() for p in before.playlists):
        raise CannotWrite(f"There already is a playlist called '{name}'. Choose another name.")

    backup = _backups() / f"{datetime.now():%Y-%m-%d %H%M%S-%f} {re.sub(r'[^A-Za-z0-9]+', '', lib.source)}"
    if lib.app == "Serato DJ":
        if re.search(r'[<>:"/\\|?*%]', name) or name[-1] in ". ":
            raise CannotWrite('A Serato crate name cannot contain < > : " / \\ | ? * or %.')
        target = place / "Subcrates" / f"{name}.crate"
        if target.exists():
            raise CannotWrite(f"There already is a crate called '{name}'.")
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / target.name
            work.write_bytes(export.serato_crate(tracks, serato.drive_root(place)))
            target.parent.mkdir(exist_ok=True)
            _put(work, target)
        old_sha = None
    else:
        target = place if lib.app == "Traktor" else place / "Database2" / "m.db"
        for end in ("-wal", "-journal"):
            f = target.with_name(target.name + end)
            if f.exists() and f.stat().st_size:
                raise CannotWrite(f"The library has unfinished changes. Open and close {lib.app}, then try again.")
        old_sha = _sha(target)
        backup.mkdir(parents=True)
        shutil.copyfile(target, backup / target.name)
        if _sha(backup / target.name) != old_sha:
            raise CannotWrite("The backup could not be verified, so nothing was written.")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            work = Path(tmp) / target.name
            shutil.copyfile(target, work)
            (_traktor if lib.app == "Traktor" else _engine)(work, tracks, name)
            if _sha(target) != old_sha:
                raise CannotWrite("Something else changed the library just now. Try again.")
            _put(work, target)
    try:
        _verify(before, read(place, lib.source), name, tracks)
    except Exception as e:
        if old_sha:
            _put(backup / target.name, target)
        else:
            target.unlink()
        raise CannotWrite(f"The new playlist was not right ({e}), so the library was put back as it was.") from e
    backup.mkdir(parents=True, exist_ok=True)
    (backup / "backup.json").write_text(json.dumps({
        "library": str(place), "playlist": name, "file": str(target), "before": old_sha, "after": _sha(target),
        "when": time.time()}, indent=2), "utf-8")
    return {"playlist": name, "tracks": len(tracks), "library": f"{lib.app}, {place}", "backup": str(backup),
            "checked": "Read back: this playlist is right and everything else is unchanged.",
            "new_feature": f"Playlists for {lib.app} were not tried on real equipment yet. Open it in {lib.app} once "
                           "before a gig."}


def undo(lib: Library, name: str = "") -> dict[str, object]:
    """Take back the latest playlist added here. Refused when the library was changed after that."""
    _check_closed(lib.app)
    for f in sorted(_backups().glob("*/backup.json"), reverse=True):
        m = json.loads(f.read_text("utf-8"))
        if m.get("undone") or m["library"] != str(Path(lib.location)) or (
                name and m["playlist"].casefold() != name.casefold()):
            continue
        target = Path(m["file"])
        if not target.exists() or _sha(target) == m["before"]:
            continue  # was undone already
        if _sha(target) != m["after"]:
            raise CannotWrite(f"{lib.app} has changed since then. Delete the playlist there instead.")
        if m["before"] is None:
            target.unlink()
        else:
            _put(f.parent / target.name, target)
        f.write_text(json.dumps(m | {"undone": True}, indent=2), "utf-8")
        return {"removed_playlist": m["playlist"], "library": m["library"]}
    raise CannotWrite("There is nothing to undo for this library.")
