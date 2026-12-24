"""Writes new playlist files for the user to import. Never touches a DJ app's own files."""

from __future__ import annotations

import csv
import io
import os
import re
import struct
from pathlib import Path, PureWindowsPath
from urllib.parse import quote, quote_plus
from xml.sax.saxutils import quoteattr

from .model import Track

_APP_FOLDERS = {"pioneer", "_serato_", "engine library", "virtualdj", "native instruments", "contents"}


def output_dir() -> Path:
    d = Path(os.environ.get("DJ_LIBRARY_OUTPUT") or Path.home() / "DJ Library MCP").expanduser().resolve()
    if _APP_FOLDERS & {p.lower() for p in d.parts}:
        raise PermissionError(f"{d} is inside a DJ app's folder. Set DJ_LIBRARY_OUTPUT to somewhere else.")
    return d


def free_songs() -> Path:
    """Where songs that were downloaded for free are kept."""
    return Path(os.environ.get("DJ_LIBRARY_OUTPUT") or Path.home() / "DJ Library MCP").expanduser().resolve() / (
        "Free songs")


def save(name: str, suffix: str, data: str | bytes) -> Path:
    """Create a new file. An existing file is never replaced: '(2)', '(3)'... is added instead."""
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name)
    clean = " ".join(clean.split()).strip(". ")[:100] or "playlist"
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", clean):
        clean = f"{clean} playlist"
    folder = output_dir()
    folder.mkdir(parents=True, exist_ok=True)
    raw = data if isinstance(data, bytes) else data.encode("utf-8")
    for n in range(1, 1000):
        path = folder / f"{clean}{f' ({n})' if n > 1 else ''}{suffix}"
        try:
            with open(path, "xb") as f:
                f.write(raw)
            return path
        except FileExistsError:
            continue
    raise FileExistsError(f"Too many files called {clean} in {folder}.")


def m3u8(tracks: list[Track], name: str) -> str:
    lines = ["#EXTM3U", f"#PLAYLIST:{_line(name)}"]
    for t in tracks:
        lines += [f"#EXTINF:{t.seconds or -1},{_line(f'{t.artist} - {t.title}' if t.artist else t.title)}", t.path]
    return "\n".join(lines) + "\n"


def _line(text: str) -> str:
    return " ".join(text.split())


def rekordbox_xml(tracks: list[Track], name: str) -> str:
    unique = {t.path: t for t in tracks}
    ids = {path: n for n, path in enumerate(unique, 1)}
    rows = []
    for path, t in unique.items():
        location = "file://localhost/" + quote(path.replace("\\", "/").lstrip("/"), safe="/:")
        attrs = {
            "TrackID": ids[path], "Name": t.title, "Artist": t.artist, "Album": t.album, "Genre": t.genre,
            "TotalTime": t.seconds, "Year": t.year, "AverageBpm": f"{t.bpm:.2f}", "Tonality": t.key,
            "Comments": t.comment, "Location": location,
        }
        rows.append("    <TRACK " + " ".join(f"{k}={quoteattr(_xml(v))}" for k, v in attrs.items()) + "/>")
    entries = [f'        <TRACK Key="{ids[t.path]}"/>' for t in tracks]
    return "\n".join([
        '<?xml version="1.0" encoding="UTF-8"?>', '<DJ_PLAYLISTS Version="1.0.0">',
        '  <PRODUCT Name="dj-library-mcp" Version="1" Company=""/>',
        f'  <COLLECTION Entries="{len(rows)}">', *rows, "  </COLLECTION>", "  <PLAYLISTS>",
        '    <NODE Type="0" Name="ROOT" Count="1">',
        f'      <NODE Name={quoteattr(_xml(name))} Type="1" KeyType="0" Entries="{len(entries)}">', *entries,
        "      </NODE>", "    </NODE>", "  </PLAYLISTS>", "</DJ_PLAYLISTS>", ""])


def _xml(value: object) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", str(value))


def serato_crate(tracks: list[Track], root: Path | None = None) -> bytes:
    """Paths are relative to the disk. Without its root, the disk is guessed from each path."""
    def chunk(tag: str, body: bytes) -> bytes:
        return tag.encode("latin1") + struct.pack(">I", len(body)) + body

    out = chunk("vrsn", "1.0/Serato ScratchLive Crate".encode("utf-16-be"))
    for t in tracks:
        p = PureWindowsPath(t.path)
        if root:
            path = Path(t.path).relative_to(root).as_posix()
        elif p.drive:
            path = p.relative_to(p.anchor).as_posix()
        else:
            path = re.sub(r"^/Volumes/[^/]+", "", t.path).lstrip("/")
        out += chunk("otrk", chunk("ptrk", path.encode("utf-16-be")))
    return out


def track_csv(tracks: list[Track]) -> str:
    return _csv(["#", "Title", "Artist", "BPM", "Key", "Length", "Genre", "File"],
                [[n, t.title, t.artist, t.bpm or "", t.camelot, f"{t.seconds // 60}:{t.seconds % 60:02d}", t.genre,
                  t.path] for n, t in enumerate(tracks, 1)])


def buy_list_csv(songs: list[dict[str, str]]) -> str:
    rows = []
    for s in songs:
        q = quote_plus(f"{s['artist']} {s['title']}".strip())
        rows.append([s["title"], s["artist"], s.get("note", ""), f"https://www.beatport.com/search?q={q}",
                     f"https://bandcamp.com/search?q={q}", f"https://music.apple.com/search?term={q}"])
    return _csv(["Title", "Artist", "Note", "Beatport", "Bandcamp", "Apple Music / iTunes"], rows)


def _csv(header: list[str], rows: list[list]) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(header)
    # A leading = + - @ would run as a formula in Excel, and titles come from downloaded files.
    w.writerows([[f"'{c}" if isinstance(c, str) and c[:1] in ("=", "+", "-", "@") else c for c in r] for r in rows])
    return "\ufeff" + out.getvalue()
