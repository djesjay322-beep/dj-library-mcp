"""VirtualDJ: database.xml, Playlists/*.m3u and MyLists/*.vdjfolder."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from defusedxml import ElementTree

from ..model import Library, Playlist, Track, to_float, to_int


def _bpm(value: str | None) -> float:
    """VirtualDJ stores seconds per beat."""
    v = to_float(value)
    return round(60 / v, 2) if 0 < v < 10 else round(v, 2)


def _stem(path: str) -> str:
    return Path(path.replace("\\", "/")).stem


def read(folder: Path, source: str) -> Library:
    lib = Library(source, "VirtualDJ", str(folder))
    ids: dict[str, str] = {}
    for song in ElementTree.parse(folder / "database.xml").getroot().iterfind("Song"):
        path = song.get("FilePath", "")
        if not path or path.startswith(("netsearch:", "http")):
            continue
        tags, infos, scan = (dict(n.attrib) if n is not None else {} for n in map(song.find, ("Tags", "Infos", "Scan")))
        i = str(len(ids) + 1)
        ids[path.lower()] = i
        first = to_int(infos.get("FirstSeen"))
        lib.tracks[i] = Track(
            source, i, tags.get("Title") or _stem(path), tags.get("Author", ""), tags.get("Album", ""),
            tags.get("Genre", ""), _bpm(scan.get("Bpm") or tags.get("Bpm")), scan.get("Key") or tags.get("Key", ""),
            to_int(infos.get("SongLength")), to_int(tags.get("Year")), to_int(infos.get("PlayCount")),
            song.findtext("Comment") or "", path,
            datetime.fromtimestamp(first, timezone.utc).strftime("%Y-%m-%d") if first else "")

    def add(name: str, paths: list[str]) -> None:
        for p in paths:
            if p.lower() not in ids:
                ids[p.lower()] = i = f"p{len(ids) + 1}"
                lib.tracks[i] = Track(source, i, _stem(p), path=p)
        lib.playlists.append(Playlist(name, [ids[p.lower()] for p in paths]))

    lists = folder / "Playlists"
    for f in sorted(lists.rglob("*.m3u*")):
        lines = [line.strip() for line in f.read_text("utf-8-sig", "replace").splitlines()]
        add(" / ".join(f.relative_to(lists).with_suffix("").parts), [p for p in lines if p and p[0] != "#"])
    lists = folder / "MyLists"
    for f in sorted(lists.rglob("*.vdjfolder")):
        try:
            songs = [s.get("path", "") for s in ElementTree.parse(f).getroot().iterfind(".//song")]
        except ElementTree.ParseError:
            lib.warnings.append(f"Could not read the list {f.name}.")
            continue
        add(" / ".join(f.relative_to(lists).with_suffix("").parts), [p for p in songs if p])
    return lib
