"""Adds playlists and songs to a rekordbox USB stick, and changes or removes playlists that were added here.

This is the only part of the project that writes to a DJ library, so it is deliberately strict:

* tracks, history and playlists that are already there are never touched, except playlists made by this tool
* both library formats on the stick are updated, for older and newer players
* the stick's databases are backed up to the computer first, and restore() puts them back
* the new files are built and checked on the computer before anything on the stick changes
* what ends up on the stick is read back and compared
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import shutil
import struct
import tempfile
import time
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path

from .export import output_dir
from .model import Library, Track
from .readers import rekordbox
from .store import playable

FILES = ("export.pdb", "exportExt.pdb", "exportLibrary.db")
MAX_TRACKS = 1000


class CannotWrite(RuntimeError):
    """The stick was left exactly as it was."""


# --- export.pdb (older players) ----------------------------------------------------------------

_TREE, _ENTRIES = 7, 8
_HEAD = 0x28


def _device_string(text: str) -> bytes:
    if text.isascii() and len(text) < 127:
        return bytes([(len(text) + 1) << 1 | 1]) + text.encode("ascii")
    if text.isascii():
        return b"\x40" + struct.pack("<H", len(text) + 4) + b"\0" + text.encode("ascii")
    raw = text.encode("utf-16-le")
    return b"\x90" + struct.pack("<H", len(raw) + 4) + b"\0" + raw


class _PdbWriter:
    def __init__(self, data: bytes):
        self.d = bytearray(data)
        self.reader = rekordbox._Pdb(data)
        self.size = self.reader.page_len
        if len(data) % self.size or self.size != 4096:
            raise CannotWrite("The stick's export.pdb has an unusual size, so it is safer not to edit it.")

    def u16(self, o: int) -> int:
        return struct.unpack_from("<H", self.d, o)[0]

    def u32(self, o: int) -> int:
        return struct.unpack_from("<I", self.d, o)[0]

    def put16(self, o: int, v: int) -> None:
        struct.pack_into("<H", self.d, o, v)

    def put32(self, o: int, v: int) -> None:
        struct.pack_into("<I", self.d, o, v)

    def _pointer(self, table: int) -> int:
        for i in range(self.u32(8)):
            if self.u32(0x1C + 16 * i) == table:
                return 0x1C + 16 * i
        raise CannotWrite("The stick's export.pdb has no playlist table.")

    def all_rows(self, table: int, words: int) -> list[tuple[int, ...]]:
        """Every row including deleted ones, so that old ids are never used again."""
        out, pointer = [], self._pointer(table)
        page, last, seen = self.u32(pointer + 8), self.u32(pointer + 12), set()
        while page not in seen and (page + 1) * self.size <= len(self.d):
            seen.add(page)
            b = page * self.size
            if not self.d[b + 0x1B] & 0x40:
                for r in range((self.d[b + 0x18] | self.d[b + 0x19] << 8) & 0x1FFF):
                    o = self.u16(b + self.size - (r // 16) * 0x24 - 6 - 2 * (r % 16))
                    out.append(struct.unpack_from(f"<{words}I", self.d, b + _HEAD + o))
            if page == last:
                break
            page = self.u32(b + 12)
        return out

    def append(self, table: int, rows: list[bytes], numbered: bool = False) -> None:
        """`numbered` rows also hold their place on the page."""
        for row in rows:
            self._append_one(table, row + b"\0" * (-len(row) % 4), numbered)

    def delete(self, table: int, gone: Callable[[int], bool]) -> int:
        """Mark rows as deleted the way rekordbox does: the bytes stay, the row is no longer listed as present."""
        pointer, total = self._pointer(table), 0
        page, last, seen = self.u32(pointer + 8), self.u32(pointer + 12), set()
        while page not in seen and (page + 1) * self.size <= len(self.d):
            seen.add(page)
            b = page * self.size
            if not self.d[b + 0x1B] & 0x40:
                packed = int.from_bytes(self.d[b + 0x18 : b + 0x1B], "little")
                count, end, hits = packed & 0x1FFF, b + self.size, []
                for r in range(count):
                    group = end - (r // 16) * 0x24
                    if self.u16(group - 4) >> r % 16 & 1 and gone(b + _HEAD + self.u16(group - 6 - 2 * (r % 16))):
                        hits.append(r)
                if hits:
                    if packed >> 13 < len(hits):
                        raise CannotWrite("The stick's playlist table does not add up, so it is safer not to edit it.")
                    for g in range((count + 15) // 16):
                        self.put16(end - g * 0x24 - 2, 0)
                    for r in hits:
                        group, bit = end - (r // 16) * 0x24, 1 << r % 16
                        self.put16(group - 4, self.u16(group - 4) & ~bit)
                        self.put16(group - 2, self.u16(group - 2) | bit)
                    self.d[b + 0x18 : b + 0x1B] = ((packed >> 13) - len(hits) << 13 | count).to_bytes(3, "little")
                    self.d[b + 0x1B] |= 0x10
                    self.put16(b + 0x20, len(hits))
                    self.put16(b + 0x22, hits[0])
                    sequence = self.u32(0x14)
                    self.put32(b + 0x10, sequence)
                    self.put32(0x14, sequence + 1)
                    total += len(hits)
            if page == last:
                break
            page = self.u32(b + 12)
        return total

    def _append_one(self, table: int, row: bytes, numbered: bool = False) -> None:
        """One row is one transaction, which is how rekordbox itself adds playlist entries."""
        pointer = self._pointer(table)
        page = self.u32(pointer + 12)
        b = page * self.size
        if self.u32(b + 4) != page or self.u32(b + 8) != table:
            raise CannotWrite("The stick's playlist table is not laid out as expected.")
        is_index = self.d[b + 0x1B] & 0x40
        count = (self.d[b + 0x18] | self.d[b + 0x19] << 8) & 0x1FFF
        need = len(row) + 2 + (4 if count % 16 == 0 else 0)
        if is_index or self.u16(b + 0x1C) < need:
            b, count = self._new_page(pointer, b), 0
            need = len(row) + 6
        packed = int.from_bytes(self.d[b + 0x18 : b + 0x1B], "little")
        used, free = self.u16(b + 0x1E), self.u16(b + 0x1C)
        end = b + self.size
        if _HEAD + used + free + 2 * count + 4 * ((count + 15) // 16) != self.size:
            raise CannotWrite("The stick's playlist table does not add up, so it is safer not to edit it.")
        self.d[b + _HEAD + used : b + _HEAD + used + len(row)] = row
        if numbered:
            self.put16(b + _HEAD + used + 2, count * 0x20)
        self.put16(end - (count // 16) * 0x24 - 6 - 2 * (count % 16), used)
        for group in range((count + 15) // 16):  # these bits mark the rows of the latest transaction only
            self.put16(end - group * 0x24 - 2, 0)
        flags, bit = end - (count // 16) * 0x24, 1 << count % 16
        self.put16(flags - 4, (self.u16(flags - 4) if count % 16 else 0) | bit)
        self.put16(flags - 2, bit)
        self.d[b + 0x18 : b + 0x1B] = (((packed >> 13) + 1) << 13 | count + 1).to_bytes(3, "little")
        self.put16(b + 0x1C, free - need)
        self.put16(b + 0x1E, used + len(row))
        self.put16(b + 0x20, 1)
        self.put16(b + 0x22, count)
        sequence = self.u32(0x14)
        self.put32(b + 0x10, sequence)
        self.put32(0x14, sequence + 1)

    def _new_page(self, pointer: int, last: int) -> int:
        """Start using the page rekordbox has already reserved for this table, and reserve the next one."""
        page, unused = self.u32(pointer + 4), self.u32(12)
        if self.u32(last + 12) != page or not 0 < page < unused:
            raise CannotWrite("The stick's playlist table has no reserved page, so it is safer not to edit it.")
        b = page * self.size
        if len(self.d) < b + self.size:
            self.d.extend(b"\0" * (b + self.size - len(self.d)))
        if any(self.d[b : b + self.size]):
            raise CannotWrite("The page reserved for new playlists is not empty, so it is safer not to edit it.")
        self.put32(b + 4, page)
        self.put32(b + 8, self.u32(pointer))
        self.put32(b + 12, unused)
        self.d[b + 0x1B] = 0x24
        self.put16(b + 0x1C, self.size - _HEAD)
        if self.d[last + 0x1B] & 0x40:  # the table was empty until now
            self.put32(last + 0x2C, page)
        self.put32(pointer + 4, unused)
        self.put32(pointer + 12, page)
        self.put32(12, unused + 1)
        return b


def edit_pdb(data: bytes, name: str, track_ids: list[int] | None, old: str = "") -> bytes:
    """Add playlist `name`, or put it in the place of playlist `old`, or with no track_ids only remove `old`."""
    w = _PdbWriter(data)
    tree = w.all_rows(_TREE, 5)  # parent, ?, sort order, id, is folder
    ids = [r[3] for r in tree] + [r[2] for r in w.all_rows(_ENTRIES, 3)]
    live = [w.reader.u32(o + 8) for o in w.reader.rows(_TREE) if w.reader.u32(o) == 0]
    new_id = max(ids, default=0) + 1
    order = max(live, default=-1) + 1
    if old:
        found = [o for o in w.reader.rows(_TREE) if not w.reader.u32(o) and not w.reader.u32(o + 16)
                 and w.reader.text(o + 20) == old]
        if len(found) != 1:
            raise CannotWrite(f"The stick has {len(found)} playlists called '{old}', so nothing was changed.")
        old_id, order = w.reader.u32(found[0] + 12), w.reader.u32(found[0] + 8)
        w.delete(_TREE, lambda o: o == found[0])
        w.delete(_ENTRIES, lambda o: w.u32(o + 8) == old_id)
    if track_ids is None:
        return bytes(w.d)
    w.append(_TREE, [struct.pack("<5I", 0, 0, order, new_id, 0) + _device_string(name)])
    w.append(_ENTRIES, [struct.pack("<3I", n, t, new_id) for n, t in enumerate(track_ids, 1)])
    return bytes(w.d)


def add_to_pdb(data: bytes, name: str, track_ids: list[int]) -> bytes:
    return edit_pdb(data, name, track_ids)


# --- exportLibrary.db (OneLibrary, newer players) ----------------------------------------------


def edit_onelibrary(db: Path, name: str, track_ids: list[int] | None, old: str = "") -> None:
    """Edits the file at `db`, which has to be a copy on the computer."""
    from pyrekordbox.onelibrary.database import BLOB
    from pyrekordbox.utils import deobfuscate
    from sqlcipher3 import dbapi2 as sqlcipher

    con = sqlcipher.connect(str(db))
    try:
        con.execute(f"PRAGMA key='{deobfuscate(BLOB)}'")
        columns = {t: [r[1] for r in con.execute(f"PRAGMA table_info({t})")] for t in ("playlist", "playlist_content")}
        if columns != {
            "playlist": ["playlist_id", "sequenceNo", "name", "image_id", "attribute", "playlist_id_parent"],
            "playlist_content": ["playlist_id", "content_id", "sequenceNo"],
        } or con.execute("SELECT count(*) FROM sqlite_master WHERE type='trigger'").fetchone()[0]:
            raise CannotWrite("This stick uses a newer OneLibrary version that this tool does not know yet.")
        with con:
            place = None
            if old:
                found = con.execute("SELECT playlist_id, sequenceNo, name FROM playlist WHERE playlist_id_parent=0 AND "
                                    "attribute=0").fetchall()
                found = [r for r in found if (r[2] or "").strip() == old]
                if len(found) != 1:
                    raise CannotWrite(f"The stick has {len(found)} playlists called '{old}', so nothing was changed.")
                place = found[0]
                con.execute("DELETE FROM playlist WHERE playlist_id=?", place[:1])
                con.execute("DELETE FROM playlist_content WHERE playlist_id=?", place[:1])
            new_id = con.execute("SELECT max(COALESCE((SELECT max(playlist_id) FROM playlist),0),"
                                 "COALESCE((SELECT max(playlist_id) FROM playlist_content),0))+1").fetchone()[0]
            order = con.execute(
                "SELECT COALESCE(max(sequenceNo),-1)+1 FROM playlist WHERE playlist_id_parent=0").fetchone()[0]
            if place:
                new_id, order = place[:2]
            if track_ids is not None:
                con.execute("INSERT INTO playlist VALUES (?,?,?,NULL,0,0)", (new_id, order, name))
                con.executemany("INSERT INTO playlist_content VALUES (?,?,?)",
                                [(new_id, t, n) for n, t in enumerate(track_ids, 1)])
        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise CannotWrite("The updated OneLibrary did not pass its integrity check.")
    finally:
        con.close()
    if any(db.with_name(db.name + s).exists() for s in ("-wal", "-journal")):
        raise CannotWrite("The updated OneLibrary was not completely saved.")


def add_to_onelibrary(db: Path, name: str, track_ids: list[int]) -> None:
    edit_onelibrary(db, name, track_ids)


# --- putting it together -----------------------------------------------------------------------


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _hashes(folder: Path) -> dict[str, str]:
    return {n: _sha(folder / n) for n in FILES if (folder / n).exists()}


def _check_ready(folder: Path) -> None:
    from pyrekordbox.utils import get_rekordbox_pid

    if get_rekordbox_pid():
        raise CannotWrite("rekordbox is open. Close it first, so that both do not write to the stick at once.")
    if any(folder.glob("*-wal")) or any(folder.glob("*-journal")):
        raise CannotWrite("The stick has unfinished changes. Open it in rekordbox, eject it there, then try again.")


def _put(source: Path, target: Path) -> None:
    """Copy next to the target, check the copy, then swap it in."""
    fresh = target.with_name(target.name + ".new")
    try:
        with open(source, "rb") as src, open(fresh, "wb") as dst:
            shutil.copyfileobj(src, dst)
            dst.flush()
            os.fsync(dst.fileno())
        if _sha(fresh) != _sha(source):
            raise OSError("the stick did not store the file correctly")
        os.replace(fresh, target)
    finally:
        fresh.unlink(missing_ok=True)


def _view(lib: Library) -> tuple:
    return ({i: vars(t) for i, t in lib.tracks.items()}, [(p.path, p.track_ids) for p in lib.playlists],
            [(p.path, p.track_ids) for p in lib.history])


def _read_each(folder: Path, root: Path) -> dict[str, Library]:
    """Each format on its own, unmerged. `folder` may be a copy; `root` is the stick the paths belong to."""
    out = {}
    if (folder / "export.pdb").exists():
        out["export.pdb"] = rekordbox.read_pdb(folder / "export.pdb", root, "usb")
    if (folder / "exportLibrary.db").exists():
        out["exportLibrary.db"] = rekordbox.read_onelibrary(folder / "exportLibrary.db", root, "usb")
    return out


def _verify(before: dict[str, Library], after: dict[str, Library], name: str,
            wanted: dict[str, list[str]] | None, old_name: str = "") -> None:
    for file, old in before.items():
        tracks, playlists, history = _view(old)
        new = _view(after[file])
        ours = [(name, wanted[file])] if wanted is not None else []
        if old_name:
            at = [n for n, _ in playlists].index(old_name)
            playlists[at : at + 1] = ours
        else:
            playlists += ours
        if new[0] != tracks or new[2] != history or new[1] != playlists:
            raise CannotWrite(f"The check of the new {file} failed.")


def backups_dir() -> Path:
    return output_dir() / "USB backups"


def clean_name(name: str) -> str:
    name = " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", name).split())
    if not 1 <= len(name) <= 100:
        raise CannotWrite("Give the playlist a name of 1 to 100 characters.")
    return name


def find_ids(before: dict[str, Library], tracks: list[Track], name: str, old: str = "") -> dict[str, list[str]]:
    """The ids of these tracks in each format, or a refusal when the playlist cannot be added to all of them."""
    if not 1 <= len(tracks) <= MAX_TRACKS:
        raise CannotWrite(f"A playlist needs 1 to {MAX_TRACKS} tracks.")
    if not before:
        raise CannotWrite("This drive has no rekordbox library. Export something to it from rekordbox first.")
    wanted: dict[str, list[str]] = {}
    for file, lib in before.items():
        if any(p.path.casefold() == name.casefold() and p.path != old for p in lib.playlists):
            raise CannotWrite(f"The stick already has a playlist called '{name}'. Choose another name.")
        by_path = {t.path.casefold(): i for i, t in lib.tracks.items()}
        absent = [t.title for t in tracks if t.path.casefold() not in by_path]
        if absent:
            players = "older" if file == "export.pdb" else "newer"
            raise CannotWrite(f"{len(absent)} of these tracks are not in the stick's library for {players} players: "
                              f"{', '.join(absent[:10])}. Leave them out, or export them to the stick with rekordbox.")
        wanted[file] = [by_path[t.path.casefold()] for t in tracks]
    return wanted


def edit_copies(work: Path, root: Path, before: dict[str, Library], name: str, wanted: dict[str, list[str]] | None,
                old: str = "") -> None:
    """Adds, changes (`old` becomes `name`) or removes (no `wanted`) a playlist in the library files in `work`, which
    have to be copies, and checks the result. Only the formats in `before` are edited."""
    ids = {f: [int(i) for i in wanted[f]] if wanted is not None else None for f in before}
    if "export.pdb" in before:
        data = edit_pdb((work / "export.pdb").read_bytes(), name, ids["export.pdb"], old)
        (work / "export.pdb").write_bytes(data)
    if "exportLibrary.db" in before:
        edit_onelibrary(work / "exportLibrary.db", name, ids["exportLibrary.db"], old)
    _verify(before, _read_each(work, root), name, wanted, old)


def _made_here(name: str) -> bool:
    for f in backups_dir().glob("*/backup.json"):
        m = json.loads(f.read_text("utf-8"))
        if m["playlist"].casefold() == name.casefold() and m.get("kind") not in ("remove", "songs", "restore"):
            return True
    return False


def add_playlist(root: Path, tracks: list[Track], name: str) -> dict[str, object]:
    return _edit(root, "add", clean_name(name), tracks)


def change_playlist(root: Path, name: str, tracks: list[Track], new_name: str = "") -> dict[str, object]:
    """New songs, a new order or a new name for a playlist that was added here."""
    return _edit(root, "change", clean_name(new_name or name), tracks, name.strip())


def remove_playlist(root: Path, name: str) -> dict[str, object]:
    return _edit(root, "remove", name.strip(), None, name.strip())


def _edit(root: Path, kind: str, name: str, tracks: list[Track] | None, old: str = "") -> dict[str, object]:
    folder = root / "PIONEER" / "rekordbox"
    _check_ready(folder)
    start = _hashes(folder)
    before = _read_each(folder, root)
    if old:
        real = {p.path for lib in before.values() for p in lib.playlists if p.path.casefold() == old.casefold()}
        if not real:
            raise CannotWrite(f"There is no playlist called '{old}' on the stick.")
        if len(real) > 1 or not _made_here(old):
            raise CannotWrite(f"'{old}' was not made with this tool, so it is left alone. Change it in rekordbox.")
        old = real.pop()
        name = old if kind == "remove" or name.casefold() == old.casefold() else name
        # A playlist may be in one format only, for example after rekordbox updated just that one.
        before = {f: lib for f, lib in before.items() if any(p.path == old for p in lib.playlists)}
    wanted = find_ids(before, tracks, name, old) if tracks is not None else None
    gone = [t.title for t in tracks or [] if not playable(t)]
    if gone:
        raise CannotWrite(f"These music files are missing from the stick: {', '.join(gone[:10])}.")

    def check(at: Path) -> None:
        _verify(before, _read_each(at, root), name, wanted, old)

    backup = _commit(root, start, list(before), {"kind": kind, "playlist": name, "tracks": len(tracks or [])},
                     lambda work: edit_copies(work, root, before, name, wanted, old), check)
    return {
        "playlist": name, "tracks": len(tracks or []), "stick": str(root), "written_for": _players(before),
        "checked": "Read back from the stick: this playlist is right and everything else is unchanged.",
        "backup": str(backup),
    }


def _players(formats: Iterable[str]) -> list[str]:
    return [{"export.pdb": "older players (Device Library)", "exportLibrary.db": "newer players (OneLibrary)"}[n]
            for n in formats]


def _back_up(root: Path, start: dict[str, str]) -> Path:
    label = re.sub(r"[^A-Za-z0-9]+", "", str(root))[-20:] or "usb"
    backup = backups_dir() / f"{datetime.now():%Y-%m-%d %H%M%S-%f} {label}"
    backup.mkdir(parents=True)
    for n in start:
        shutil.copyfile(root / "PIONEER" / "rekordbox" / n, backup / n)
    if _hashes(backup) != start:
        raise CannotWrite("The backup could not be verified, so nothing was written.")
    return backup


def _commit(root: Path, start: dict[str, str], formats: list[str], about: dict[str, object],
            build: Callable[[Path], None], check: Callable[[Path], None]) -> Path:
    """Back up, let `build` edit copies on the computer, write them to the stick, and `check` what is there then."""
    folder = root / "PIONEER" / "rekordbox"
    backup = _back_up(root, start)

    with tempfile.TemporaryDirectory(prefix="dj-library-mcp-", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        for n in formats:
            shutil.copyfile(backup / n, work / n)
        build(work)
        if shutil.disk_usage(root).free < 4 * sum((work / n).stat().st_size for n in formats):
            raise CannotWrite("The stick is almost full, so it is not safe to write to it.")
        if _hashes(folder) != start:
            raise CannotWrite("Something else changed the stick just now. Try again.")

        manifest = {"stick": str(root), "disk": _disk(root), **about, "before": start,
                    "after": start | {n: _sha(work / n) for n in formats}}
        (backup / "backup.json").write_text(json.dumps(manifest, indent=2), "utf-8")
        try:
            for n in formats:
                _put(work / n, folder / n)
            if _hashes(folder) != manifest["after"]:
                raise OSError("the files on the stick are not what was written")
            check(folder)
        except Exception as e:
            _put_back(backup, folder, start)
            raise CannotWrite(f"Writing failed ({e}). The stick was put back as it was.") from e
    return backup


# --- songs --------------------------------------------------------------------------------------


def _same_song(t: Track) -> tuple[int, str] | None:
    try:
        return os.path.getsize(t.path), t.title.casefold()
    except OSError:
        return None


def on_stick(root: Path, tracks: list[Track]) -> list[Track | None]:
    """The same files on the stick, or None for each song that is not there yet for every kind of player."""
    formats = list(_read_each(root / "PIONEER" / "rekordbox", root).values())
    if not formats:
        return [None] * len(tracks)
    everywhere = set.intersection(*({t.path.casefold() for t in lib.tracks.values()} for lib in formats))
    known: dict[object, Track] = {}
    for t in formats[0].tracks.values():
        if t.path.casefold() in everywhere and (key := _same_song(t)):
            known.setdefault(key, t)
            known[t.path.casefold()] = t
    return [known.get(t.path.casefold()) or known.get(_same_song(t)) for t in tracks]


def add_songs(root: Path, tracks: list[Track], libraries: list[Library], name: str = "",
              seconds: float = 120) -> dict[str, object]:
    """Copy songs onto the stick with their analysis and covers, and add playlist `name` once all of them are there.

    Copying stops when the time is up; calling it again with the same songs carries on. Songs the stick already has
    are not copied again.
    """
    from . import usbsongs

    folder = root / "PIONEER" / "rekordbox"
    name = clean_name(name) if name else ""
    if not 1 <= len(tracks) <= MAX_TRACKS:
        raise CannotWrite(f"Give 1 to {MAX_TRACKS} songs.")
    _check_ready(folder)
    start = _hashes(folder)
    before = _read_each(folder, root)
    if not before:
        raise CannotWrite("This drive has no rekordbox library yet.")
    if name:
        for lib in before.values():
            if any(p.path.casefold() == name.casefold() for p in lib.playlists):
                raise CannotWrite(f"The stick already has a playlist called '{name}'. Choose another name.")
    gone = [t.title for t in tracks if not playable(t)]
    if gone:
        raise CannotWrite(f"These music files cannot be found: {', '.join(gone[:10])}.")
    here = on_stick(root, tracks)
    todo: dict[object, Track] = {}
    for t, found in zip(tracks, here):
        if found is None:
            todo.setdefault(_same_song(t), t)
    size = sum(os.path.getsize(t.path) for t in todo.values())
    free = shutil.disk_usage(root).free
    if size * 1.05 + 100e6 > free:
        raise CannotWrite(f"These songs need {size / 1e9:.1f} GB and the stick has {free / 1e9:.1f} GB free.")

    known = {t.path.casefold() for lib in before.values() for t in lib.tracks.values()}

    def taken(path: str) -> bool:
        return (root / path.lstrip("/")).exists() or str(root / path.lstrip("/")).casefold() in known

    end, songs, written, today = time.monotonic() + seconds, [], [], f"{datetime.now():%Y-%m-%d}"
    first = None
    try:
        for key, t in todo.items():
            if songs and time.monotonic() > end:
                break
            song = usbsongs.prepare([dataclasses.replace(t)], libraries, taken)[0]
            if first is None:
                first = _next_art(folder)
            art = first + sum(1 for s in songs if s.art)
            for path, data in usbsongs.stick_files(song, art if song.art else 0):
                _put_new(data, root / path.lstrip("/"), written)
            songs.append(song)
            todo[key] = song.track
        complete = len(songs) == len(todo)
        if not songs and not name:
            return {"copied_now": 0, "still_to_copy": 0, "already_on_stick": len(tracks), "stick": str(root)}

        full: dict[str, Library] = {}
        wanted: dict[str, list[str]] | None = None
        order = [found or Track("", "", t.title, path=str(root / next(
            (s.path for s in songs if s.track is todo[_same_song(t)]), "").lstrip("/")))
            for t, found in zip(tracks, here)] if name and complete else []

        def build(work: Path) -> None:
            nonlocal full, wanted
            if songs:
                usbsongs.add_records(work, songs, today)
            full = _read_each(work, root)
            _verify_songs(before, full, songs, root)
            if order:
                wanted = find_ids(full, order, name)
                edit_copies(work, root, full, name, wanted)

        def check(at: Path) -> None:
            after = _read_each(at, root)
            if order:
                _verify(full, after, name, wanted)
            else:
                _verify_songs(before, after, songs, root)

        about = {"kind": "add" if order else "songs", "playlist": name, "tracks": len(order), "songs": len(songs),
                 "files": {str(p.relative_to(root)): p.stat().st_size for p in written}}
        backup = _commit(root, start, list(before), about, build, check)
    except BaseException:
        _remove_files(root, {str(p.relative_to(root)): None for p in written})
        raise
    unsure = [s.track.title for s in songs if s.made_here == "unsure"]
    ours = [s.track.title for s in songs if s.made_here]
    out: dict[str, object] = {
        "stick": str(root), "copied_now": len(songs), "still_to_copy": len(todo) - len(songs),
        "already_on_stick": sum(f is not None for f in here), "written_for": _players(before),
        "checked": "Read back from the stick: the new songs are right and everything else is unchanged.",
        "backup": str(backup)}
    if order:
        out |= {"playlist": name, "tracks": len(order)}
    if ours:
        out["beats_not_from_rekordbox"] = {
            "songs": len(ours), "probably_wrong_beats": unsure,
            "meaning": "rekordbox never analysed these. They play, but Sync and Quantize can be off, above all for "
                       "the songs listed. Analysing them in rekordbox and exporting them once fixes that."}
    return out


def _next_art(folder: Path) -> int:
    from . import usbsongs

    with tempfile.TemporaryDirectory(prefix="dj-library-mcp-", ignore_cleanup_errors=True) as tmp:
        for n in FILES[::2]:
            if (folder / n).exists():
                shutil.copyfile(folder / n, Path(tmp) / n)
        return usbsongs.next_art(Path(tmp))


def _put_new(data: bytes | Path, target: Path, written: list[Path]) -> None:
    """Write a file that is not on the stick yet, and compare what arrived."""
    if target.exists():
        raise CannotWrite(f"{target} is already on the stick, so it was not replaced.")
    target.parent.mkdir(parents=True, exist_ok=True)
    fresh = target.with_name(target.name + ".new")
    written.append(target)
    want = hashlib.sha256()
    try:
        with open(fresh, "wb") as out:
            if isinstance(data, bytes):
                want.update(data)
                out.write(data)
            else:
                with open(data, "rb") as src:
                    while block := src.read(1 << 20):
                        want.update(block)
                        out.write(block)
            out.flush()
            os.fsync(out.fileno())
        if _sha(fresh) != want.hexdigest():
            raise CannotWrite("The stick did not store a file correctly. It may be worn out: try another one.")
        os.replace(fresh, target)
    finally:
        fresh.unlink(missing_ok=True)


def _remove_files(root: Path, files: dict[str, int | None]) -> None:
    """Remove files that were added here, but not one that has changed since."""
    base = root.resolve()
    for name, size in files.items():
        f = root / name
        if base not in f.resolve().parents or f.relative_to(root).parts[0] not in ("Contents", "PIONEER"):
            continue
        try:
            if f.is_file() and size in (None, f.stat().st_size):
                f.unlink()
            for parent in list(f.relative_to(root).parents)[:-2]:
                (root / parent).rmdir()  # only works on an empty folder
        except OSError:
            pass


def _verify_songs(before: dict[str, Library], after: dict[str, Library], songs: list, root: Path) -> None:
    for file, old in before.items():
        tracks, playlists, history = _view(old)
        new = _view(after[file])
        fresh = [t for i, t in new[0].items() if i not in tracks]
        same = {i: t for i, t in new[0].items() if i in tracks}
        want = [(str(root / s.path.lstrip("/")), s.track.title, s.track.artist, s.track.album, s.track.genre,
                 s.track.key, round(s.track.bpm * 100), s.track.seconds,
                 str(root / s.analysis_path.lstrip("/"))) for s in songs]
        got = [(t["path"], t["title"], t["artist"], t["album"], t["genre"], t["key"], round(t["bpm"] * 100),
                t["seconds"], t["analysis"]) for t in fresh]
        if same != tracks or new[1:] != (playlists, history) or sorted(got) != sorted(want):
            raise CannotWrite(f"The check of the new songs in {file} failed.")


def _put_back(backup: Path, folder: Path, hashes: dict[str, str]) -> None:
    for n, sha in hashes.items():
        if not (folder / n).exists() or _sha(folder / n) != sha:
            _put(backup / n, folder / n)
    if _hashes(folder) != hashes:
        raise OSError(f"The stick could not be put back. Copy the files from {backup} to {folder} by hand.")


def recheck(root: Path) -> dict[str, str]:
    """Are the playlists made here still on the stick, for every kind of player? rekordbox can drop them later on."""
    folder = root / "PIONEER" / "rekordbox"
    made: dict[str, int] = {}
    for f in sorted(backups_dir().glob("*/backup.json")):
        m = json.loads(f.read_text("utf-8"))
        if m["stick"] != str(root) or m.get("disk", _disk(root)) != _disk(root):
            continue
        kind = m.get("kind", "add")
        if kind == "change":  # it may have had another name before
            old = _read_each(f.parent, root)
            made = {n: c for n, c in made.items() if n in {p.path for lib in _read_each(folder, root).values()
                                                          for p in lib.playlists} or not old}
        if kind in ("add", "change"):
            made[m["playlist"]] = m["tracks"]
        elif kind == "remove":
            made.pop(m["playlist"], None)
        elif kind == "restore":
            made = {p.path: len(p.track_ids) for lib in _read_each(folder, root).values() for p in lib.playlists
                    if p.path in made}
    now = _read_each(folder, root)
    out = {}
    for name, count in made.items():
        sizes = [next((len(p.track_ids) for p in lib.playlists if p.path == name), None) for lib in now.values()]
        if all(n == count for n in sizes):
            out[name] = "complete"
        elif all(n is None for n in sizes):
            out[name] = "gone from the stick"
        else:
            out[name] = "not the same on older and newer players, or changed since"
    return out


def _disk(root: Path) -> str:
    """Tells sticks apart that get the same drive letter one after the other."""
    return str(os.stat(root).st_dev)


def _belongs(m: dict, root: Path, now: dict[str, str]) -> bool:
    return m["stick"] == str(root) and (m.get("disk") == _disk(root) if "disk" in m else m["after"] == now)


def list_backups(root: Path) -> list[dict[str, object]]:
    """Every backup of this stick, newest first."""
    out, now = [], _hashes(root / "PIONEER" / "rekordbox")
    for f in sorted(backups_dir().glob("*/backup.json"), reverse=True):
        m = json.loads(f.read_text("utf-8"))
        if _belongs(m, root, now):
            what = {"add": "adding", "change": "changing", "remove": "removing", "songs": "copying songs for",
                    "restore": "going back to before"}
            out.append({"backup": f.parent.name, "saved_before": f"{what[m.get('kind', 'add')]} '{m['playlist']}'"})
    return out


def restore(root: Path, name: str = "", force: bool = False, backup_name: str = "") -> dict[str, object]:
    """Undo the latest edit on this stick, or the latest one of playlist `name`, or go back to one backup."""
    folder = root / "PIONEER" / "rekordbox"
    _check_ready(folder)
    now = _hashes(folder)
    found = []
    for f in sorted(backups_dir().glob("*/backup.json"), reverse=True):
        m = json.loads(f.read_text("utf-8"))
        if m["stick"] != str(root) or m.get("disk", _disk(root)) != _disk(root):
            continue
        if (not name or m["playlist"].casefold() == name.casefold()) and backup_name in ("", f.parent.name):
            found.append((f.parent, m))
    # Drive letters move between sticks, so prefer the backup that belongs to exactly what is on this stick.
    match = next((x for x in found if x[1]["after"] == now), None)
    if match is None:
        if not found:
            raise CannotWrite(f"There is no backup for {root}{f' with playlist {name}' if name else ''}.")
        if not force:
            raise CannotWrite("The stick has changed since the last backup, for example a player saved its history or "
                              "it is a different stick. Going back would lose those changes. Ask the user first.")
        match = found[0]
    backup, manifest = match
    if _hashes(backup) != manifest["before"]:
        raise CannotWrite("The backup files are damaged, so nothing was restored.")
    if set(now) - set(manifest["before"]):
        raise CannotWrite("The stick has a library format that the backup does not have, so nothing was restored.")
    if now != manifest["after"]:  # something newer is on the stick, so keep that too
        saved = _back_up(root, now)
        (saved / "backup.json").write_text(json.dumps({
            "stick": str(root), "disk": _disk(root), "kind": "restore", "playlist": manifest["playlist"], "tracks": 0,
            "before": now, "after": manifest["before"]}, indent=2), "utf-8")
    _put_back(backup, folder, manifest["before"])
    _remove_files(root, manifest.get("files", {}))
    if manifest.get("songs") and any(m["after"] == manifest["before"] and m.get("kind") == "songs" and
                                     m["playlist"] == manifest["playlist"] for _, m in found):
        restore(root, manifest["playlist"])  # one long copy is saved in parts
    what = {"add": "removed_playlist", "songs": "removed_songs_for"}.get(
        manifest.get("kind", "add"), "put_back_playlist")
    return {"restored": str(root), what: manifest["playlist"], "from_backup": str(backup)}
