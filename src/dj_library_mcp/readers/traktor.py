"""Traktor Pro: collection.nml."""

from __future__ import annotations

from pathlib import Path

from defusedxml import ElementTree

from ..keys import NOTES
from ..model import Library, Playlist, Track, to_float, to_int


def _file_path(volume: str, directory: str, name: str) -> str:
    folder = directory.replace("/:", "/")
    if volume.endswith(":"):  # Windows drive letter
        return f"{volume}{folder}{name}"
    # On a Mac the start-up disk is "/" and other disks are under /Volumes.
    if folder.startswith(("/Users/", "/Applications/", "/Library/", "/Volumes/")):
        return f"{folder}{name}"
    return f"/Volumes/{volume}{folder}{name}"


def _attributes(entry, tag: str) -> dict[str, str]:
    node = entry.find(tag)
    return dict(node.attrib) if node is not None else {}


def read(nml: Path, source: str) -> Library:
    root = ElementTree.parse(nml).getroot()
    lib = Library(source, "Traktor", str(nml))
    ids = {}
    for e in root.iterfind("./COLLECTION/ENTRY"):
        loc, info = _attributes(e, "LOCATION"), _attributes(e, "INFO")
        if not loc:
            continue
        where = (loc.get("VOLUME", ""), loc.get("DIR", ""), loc.get("FILE", ""))
        key, number = info.get("KEY", ""), _attributes(e, "MUSICAL_KEY").get("VALUE", "")
        if number.isdigit() and int(number) < 24:  # 0-11 major from C, 12-23 minor from C
            key = NOTES[int(number) % 12] + ("m" if int(number) >= 12 else "")
        i = str(len(ids) + 1)
        ids["".join(where)] = i
        added = [to_int(x) for x in info.get("IMPORT_DATE", "").split("/")]
        lib.tracks[i] = Track(
            source, i, e.get("TITLE") or Path(where[2]).stem, e.get("ARTIST", ""),
            _attributes(e, "ALBUM").get("TITLE", ""), info.get("GENRE", ""),
            round(to_float(_attributes(e, "TEMPO").get("BPM")), 2), key, to_int(info.get("PLAYTIME")),
            to_int(info.get("RELEASE_DATE", "").split("/")[0]), to_int(info.get("PLAYCOUNT")),
            info.get("COMMENT", ""), _file_path(*where),
            "{:04d}-{:02d}-{:02d}".format(*added) if len(added) == 3 else "")

    def walk(node, trail: tuple[str, ...]) -> None:
        for n in node.iterfind("./SUBNODES/NODE"):
            here = (*trail, n.get("NAME", ""))
            if n.get("TYPE") == "FOLDER":
                walk(n, here)
            elif n.get("TYPE") == "PLAYLIST":
                keys = [k.get("KEY", "") for k in n.iterfind("./PLAYLIST/ENTRY/PRIMARYKEY")]
                lib.playlists.append(Playlist(" / ".join(here), [ids[k] for k in keys if k in ids]))
            elif n.get("TYPE") == "SMARTLIST":
                lib.warnings.append(f"'{here[-1]}' is a smart playlist; its tracks are not listed.")

    top = root.find("./PLAYLISTS/NODE")
    if top is not None:
        walk(top, ())
    return lib
