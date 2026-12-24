"""Serato DJ: the _Serato_ folder ('database V2' plus .crate files)."""

from __future__ import annotations

import struct
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

from ..model import Library, Playlist, Track, to_float, to_int


def _chunks(data: bytes) -> Iterator[tuple[str, bytes]]:
    """Four-letter tag, big-endian length, then the value."""
    pos = 0
    while pos + 8 <= len(data):
        size = struct.unpack_from(">I", data, pos + 4)[0]
        yield data[pos : pos + 4].decode("latin1"), data[pos + 8 : pos + 8 + size]
        pos += 8 + size


def _text(raw: bytes) -> str:
    return raw.decode("utf-16-be", "replace").rstrip("\0").strip()


def _seconds(text: str) -> int:
    total = 0.0
    for part in text.split(":"):  # "04:31.52"
        total = total * 60 + to_float(part)
    return int(total)


def _date(raw: bytes) -> str:
    if len(raw) != 4 or not any(raw):
        return ""
    return datetime.fromtimestamp(struct.unpack(">I", raw)[0], timezone.utc).strftime("%Y-%m-%d")


def _drive_root(folder: Path) -> Path:
    """Serato stores paths without the drive, relative to the root of the disk the folder is on."""
    if folder.drive:
        return Path(folder.anchor)
    return Path("/") if str(folder).startswith("/Users/") else folder.parent


def read(folder: Path, source: str) -> Library:
    lib = Library(source, "Serato DJ", str(folder))
    root = _drive_root(folder)
    ids: dict[str, str] = {}

    def full(p: str) -> str:
        return str(root / p.replace("\\", "/").lstrip("/"))

    db = folder / "database V2"
    for tag, body in _chunks(db.read_bytes()) if db.exists() else ():
        if tag != "otrk":
            continue
        f = dict(_chunks(body))
        path = _text(f.get("pfil", b""))
        if not path:
            continue
        i = str(len(ids) + 1)
        ids[path.lower()] = i
        s = {k: _text(f.get(k, b"")) for k in ("tsng", "tart", "talb", "tgen", "tbpm", "tkey", "tlen", "ttyr", "tcom")}
        lib.tracks[i] = Track(
            source, i, s["tsng"] or Path(path).stem, s["tart"], s["talb"], s["tgen"], to_float(s["tbpm"]), s["tkey"],
            _seconds(s["tlen"]), to_int(s["ttyr"]), 0, s["tcom"], full(path), _date(f.get("uadd", b"")))
    for crate in sorted((folder / "Subcrates").glob("*.crate")):
        entries = []
        for tag, body in _chunks(crate.read_bytes()):
            path = _text(dict(_chunks(body)).get("ptrk", b"")) if tag == "otrk" else ""
            if not path:
                continue
            if path.lower() not in ids:  # in a crate but not in the database
                ids[path.lower()] = i = f"c{len(ids) + 1}"
                lib.tracks[i] = Track(source, i, Path(path).stem, path=full(path))
            entries.append(ids[path.lower()])
        lib.playlists.append(Playlist(crate.stem.replace("%%", " / "), entries))
    return lib
