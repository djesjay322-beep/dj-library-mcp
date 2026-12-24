"""Any folder or USB drive of audio files, read from the files' own tags."""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path

import mutagen

from ..model import Library, Playlist, Track, to_float, to_int

AUDIO = (".mp3", ".wav", ".flac", ".m4a", ".aac", ".aif", ".aiff", ".ogg", ".opus")
_SKIP = {"PIONEER", "_Serato_", "Engine Library", "System Volume Information", "$RECYCLE.BIN"}
_FIELDS = {  # ID3 (mp3, wav, aiff), MP4, then FLAC/Ogg names
    "title": ("TIT2", "\xa9nam", "title"),
    "artist": ("TPE1", "\xa9ART", "artist"),
    "album": ("TALB", "\xa9alb", "album"),
    "genre": ("TCON", "\xa9gen", "genre"),
    "bpm": ("TBPM", "tmpo", "bpm"),
    "key": ("TKEY", "----:com.apple.iTunes:initialkey", "initialkey", "key"),
    "year": ("TDRC", "\xa9day", "date"),
    "comment": ("COMM", "\xa9cmt", "comment", "description"),
}


def audio_files(folder: Path) -> list[Path]:
    found = []
    for base, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP and not d.startswith("."))
        found += [Path(base) / f for f in sorted(files) if f.lower().endswith(AUDIO) and not f.startswith("._")]
    return found


def _tag(tags, names: tuple[str, ...]) -> str:
    for name in names:
        try:
            value = tags.getall(name) if hasattr(tags, "getall") else tags.get(name)
        except (KeyError, ValueError):
            continue
        if not value:
            continue
        value = value[0] if isinstance(value, (list, tuple)) else value
        value = getattr(value, "text", value)
        value = value[0] if isinstance(value, list) and value else value
        return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)
    return ""


def read_file(path: Path, source: str, track_id: str) -> Track:
    values = dict.fromkeys(_FIELDS, "")
    seconds = 0
    try:
        f = mutagen.File(path)
        if f is not None:
            seconds = to_int(getattr(f.info, "length", 0))
            if f.tags:
                values = {k: _tag(f.tags, names) for k, names in _FIELDS.items()}
    except (mutagen.MutagenError, OSError):
        pass  # unreadable tags: the file name still tells us something
    title, artist = values["title"], values["artist"]
    if not title:
        title = path.stem
        parts = re.split(r"\s+-\s+", re.sub(r"^\d{1,3}[\s._-]+", "", title), maxsplit=1)
        if len(parts) == 2 and not artist:
            artist, title = parts
    return Track(
        source, track_id, title, artist, values["album"], values["genre"], to_float(values["bpm"]), values["key"],
        seconds, to_int(values["year"][:4]), 0, values["comment"], str(path),
        datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d"))


def read(folder: Path, source: str) -> Library:
    lib = Library(source, "folder", str(folder))
    groups: dict[str, list[str]] = {}
    for n, path in enumerate(audio_files(folder), 1):
        lib.tracks[str(n)] = read_file(path, source, str(n))
        name = " / ".join(path.parent.relative_to(folder).parts) or "(top folder)"
        groups.setdefault(name, []).append(str(n))
    lib.playlists = [Playlist(name, ids) for name, ids in groups.items()]
    return lib
