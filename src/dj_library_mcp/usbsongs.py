"""Puts songs on a rekordbox USB stick the way rekordbox's own export does, and starts a library on an empty one.

A song on a stick is: the music file, its analysis files (beats and waveforms), cover art, and a record in each library
format. When rekordbox has already analysed the song, on the computer or on another stick, that analysis is used as it
is. Only a file rekordbox has never seen gets the simpler analysis from waveforms.py.
"""

from __future__ import annotations

import io
import os
import re
import struct
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import mutagen

from .analysis import _MASK, _sections
from .model import Library, Track
from .readers import rekordbox
from .readers._sqlite import snapshot
from .usbwrite import CannotWrite, _device_string, _PdbWriter

FILE_TYPES = {".mp3": 1, ".m4a": 4, ".flac": 5, ".wav": 11, ".aif": 12, ".aiff": 12}
OUR_ID = 0x444A4C42  # stands in for a rekordbox collection when the song does not come from one
_LINK = 788224  # which menu fields a track has; the same on every export seen
_VOCAL_MASK = bytes.fromhex("1edd1e1902191b11192318192411fb111e2a15")
_TRACK, _GENRE, _ARTIST, _ALBUM, _KEY, _COLOR, _ART, _COUNT = 0, 1, 2, 3, 5, 6, 13, 19

MENU = [(1, 128, "GENRE"), (2, 129, "ARTIST"), (3, 130, "ALBUM"), (4, 131, "TRACK"), (5, 133, "BPM"),
        (6, 134, "RATING"), (7, 135, "YEAR"), (8, 136, "REMIXER"), (9, 137, "LABEL"), (10, 138, "ORIGINAL ARTIST"),
        (11, 139, "KEY"), (12, 141, "CUE"), (13, 142, "COLOR"), (14, 146, "TIME"), (15, 147, "BITRATE"),
        (16, 148, "FILE NAME"), (17, 132, "PLAYLIST"), (18, 152, "HOT CUE BANK"), (19, 149, "HISTORY"),
        (20, 145, "SEARCH"), (21, 150, "COMMENTS"), (22, 140, "DATE ADDED"), (23, 151, "DJ PLAY COUNT"),
        (24, 144, "FOLDER"), (25, 161, "DEFAULT"), (26, 162, "ALPHABET"), (27, 170, "MATCHING")]
COLORS = ("Pink", "Red", "Orange", "Yellow", "Green", "Aqua", "Blue", "Purple")
CATEGORIES = [(1, 1, 0, 0), (2, 2, 1, 1), (3, 3, 2, 1), (4, 4, 3, 1), (5, 17, 5, 1), (6, 5, 0, 0), (7, 6, 0, 0),
              (8, 7, 0, 0), (9, 8, 0, 0), (10, 9, 0, 0), (11, 10, 0, 0), (12, 11, 4, 1), (15, 13, 0, 0),
              (17, 24, 9, 1), (18, 20, 7, 1), (19, 14, 0, 0), (20, 15, 0, 0), (21, 16, 0, 0), (22, 19, 6, 1),
              (23, 18, 0, 0), (26, 27, 8, 1), (27, 22, 10, 1)]
SORTS = [(0, 25, 1, 1, 0), (1, 26, 2, 1, 0), (2, 2, 3, 1, 0), (3, 3, 4, 1, 0), (4, 5, 5, 1, 0), (5, 6, 6, 1, 0),
         (6, 1, 0, 0, 0), (7, 21, 0, 0, 0), (8, 14, 0, 0, 0), (9, 8, 0, 0, 0), (10, 9, 0, 0, 0), (11, 10, 0, 0, 0),
         (12, 11, 7, 1, 0), (13, 15, 0, 0, 0), (15, 13, 0, 0, 0), (16, 23, 0, 0, 0), (17, 22, 0, 0, 0)]
_MENU_ROWS = {  # what a player shows by default, in the older format
    17: [(1, 1, 355, 0), (5, 6, 261, 0), (6, 7, 355, 0), (7, 8, 355, 0), (8, 9, 355, 0), (9, 10, 355, 0),
         (10, 11, 355, 0), (13, 15, 355, 0), (14, 19, 260, 0), (15, 20, 262, 0), (16, 21, 355, 0), (18, 23, 355, 0),
         (2, 2, 2, 1), (3, 3, 3, 2), (4, 4, 1, 3), (11, 12, 99, 4), (17, 5, 99, 5), (19, 22, 99, 6), (20, 18, 99, 7),
         (27, 26, 611, 8), (24, 17, 99, 9), (22, 27, 99, 10)],
    18: [(1, 6, 1, 0), (21, 7, 1, 0), (14, 8, 1, 0), (8, 9, 1, 0), (9, 10, 1, 0), (10, 11, 1, 0), (15, 13, 1, 0),
         (13, 15, 1, 0), (23, 16, 1, 0), (22, 17, 1, 0), (25, 0, 256, 0), (26, 1, 512, 0), (2, 2, 768, 0),
         (3, 3, 1024, 0), (5, 4, 1280, 0), (6, 5, 1536, 0), (11, 12, 1792, 0)],
}

ONELIBRARY = """
CREATE TABLE content(content_id integer primary key, title varchar, titleForSearch varchar, subtitle varchar, bpmx100 \
integer, length integer, trackNo integer, discNo integer, artist_id_artist integer, artist_id_remixer integer, \
artist_id_originalArtist integer, artist_id_composer integer, artist_id_lyricist integer, album_id integer, genre_id \
integer, label_id integer, key_id integer, color_id integer, image_id integer, djComment varchar, rating integer, \
releaseYear integer, releaseDate varchar, dateCreated varchar, dateAdded varchar, path varchar, fileName varchar, \
fileSize integer, fileType integer, bitrate integer, bitDepth integer, samplingRate integer, isrc varchar, djPlayCount \
integer, isHotCueAutoLoadOn integer, isKuvoDeliverStatusOn integer, kuvoDeliveryComment varchar, masterDbId integer, \
masterContentId integer, analysisDataFilePath varchar, analysedBits integer, contentLink integer, hasModified integer, \
cueUpdateCount integer, analysisDataUpdateCount integer, informationUpdateCount integer);
CREATE TABLE genre(genre_id integer primary key, name varchar);
CREATE TABLE artist(artist_id integer primary key, name varchar, nameForSearch varchar);
CREATE TABLE album(album_id integer primary key, name varchar, artist_id integer, image_id integer, isComplation \
integer, nameForSearch varchar);
CREATE TABLE label(label_id integer primary key, name varchar);
CREATE TABLE key(key_id integer primary key, name varchar);
CREATE TABLE color(color_id integer primary key, name varchar);
CREATE TABLE playlist(playlist_id integer primary key, sequenceNo integer, name varchar, image_id integer, attribute \
integer, playlist_id_parent integer);
CREATE TABLE playlist_content(playlist_id integer, content_id integer, sequenceNo integer);
CREATE TABLE hotCueBankList(hotCueBankList_id integer primary key, sequenceNo integer, name varchar, image_id integer, \
attribute integer, hotCueBankList_id_parent integer);
CREATE TABLE hotCueBankList_cue(hotCueBankList_id integer, cue_id integer, sequenceNo integer);
CREATE TABLE history(history_id integer primary key, sequenceNo integer, name varchar, attribute integer, \
history_id_parent integer);
CREATE TABLE history_content(history_id integer, content_id integer, sequenceNo integer);
CREATE TABLE image(image_id integer primary key, path varchar);
CREATE TABLE cue(cue_id integer primary key, content_id integer, kind integer, colorTableIndex integer, cueComment \
varchar, isActiveLoop integer, beatLoopNumerator integer, beatLoopDenominator integer, inUsec integer, outUsec \
integer, in150FramePerSec integer, out150FramePerSec integer, inMpegFrameNumber integer, outMpegFrameNumber \
integer, inMpegAbs integer, outMpegAbs integer, inDecodingStartFramePosition integer, \
outDecodingStartFramePosition integer, inFileOffsetInBlock integer, OutFileOffsetInBlock integer, \
inNumberOfSampleInBlock integer, outNumberOfSampleInBlock integer);
CREATE TABLE menuItem(menuItem_id integer primary key, kind integer, name varchar);
CREATE TABLE category(category_id integer primary key, menuItem_id integer, sequenceNo integer, isVisible integer);
CREATE TABLE sort(sort_id integer primary key, menuItem_id integer, sequenceNo integer, isVisible integer, \
isSelectedAsSubColumn integer);
CREATE TABLE property(deviceName varchar, dbVersion varchar, numberOfContents integer, createdDate varchar, \
backGroundColorType integer, myTagMasterDBID integer);
CREATE TABLE recommendedLike(content_id_1 integer, content_id_2 integer, rating integer, createdDate integer);
CREATE TABLE myTag(myTag_id integer primary key, sequenceNo integer, name varchar, attribute integer, myTag_id_parent \
integer);
CREATE TABLE myTag_content(myTag_id integer, content_id integer);
CREATE INDEX index_playlist_content_playlist_id on playlist_content(playlist_id);
CREATE INDEX index_myTag_content_myTag_id on myTag_content(myTag_id);
CREATE INDEX index_myTag_content_content_id on myTag_content(content_id);
CREATE INDEX index_hotCueBankList_cue_hotCueBankList_id on hotCueBankList_cue(hotCueBankList_id);
"""


# --- an empty library --------------------------------------------------------------------------


def _index_page(number: int, table: int) -> bytes:
    page = bytearray(4096)
    struct.pack_into("<5I", page, 0, 0, number, table, number + 1, 1)
    page[0x1B] = 0x64
    struct.pack_into("<4H", page, 0x20, 0x1FFF, 0x1FFF, 0x3EC, 0)
    struct.pack_into("<4I2H", page, 0x28, number, 0x3FFFFFF, 0x3FFFFFF, 0, 0, 0x1FFF)
    page[0x3C : 0x3C + 4 * 1004] = b"\xf8\xff\xff\x1f" * 1004
    return bytes(page)


def _count_row(tracks: int, day: str) -> bytes:
    return struct.pack("<2H2I", 0x280, 0, tracks, 0) + _device_string(day) + b"\x19\x1e" + _device_string("1000") + (
        b"\x03" + b"\0" * 9)


def empty_pdb(day: str) -> bytes:
    out = bytearray(4096)
    struct.pack_into("<6I", out, 0, 0, 4096, 20, 41, 5, 2)
    for t in range(20):
        struct.pack_into("<4I", out, 0x1C + 16 * t, t, 2 * t + 2, 2 * t + 1, 2 * t + 1)
        out += _index_page(2 * t + 1, t) + b"\0" * 4096
    w = _PdbWriter(bytes(out))
    w.append(_COLOR, [struct.pack("<I2BH", 0, n, n, 0) + _device_string(c) for n, c in enumerate(COLORS, 1)])
    w.append(16, [struct.pack("<2H", i, kind) + _device_string(f"\ufffa{name}\ufffb") for i, kind, name in MENU])
    for table, rows in _MENU_ROWS.items():
        w.append(table, [struct.pack("<4H", *row) for row in rows])
    w.append(_COUNT, [_count_row(0, day)])
    return bytes(w.d)


def _open_onelibrary(db: Path):
    from pyrekordbox.onelibrary.database import BLOB
    from pyrekordbox.utils import deobfuscate
    from sqlcipher3 import dbapi2 as sqlcipher

    con = sqlcipher.connect(str(db))
    con.execute(f"PRAGMA key='{deobfuscate(BLOB)}'")
    return con


def empty_onelibrary(db: Path, day: str) -> None:
    con = _open_onelibrary(db)
    try:
        con.executescript(ONELIBRARY)
        con.executemany("INSERT INTO menuItem VALUES (?,?,?)", [(i, k, f"\ufffa{n}\ufffb") for i, k, n in MENU])
        con.executemany("INSERT INTO category VALUES (?,?,?,?)", CATEGORIES)
        con.executemany("INSERT INTO sort VALUES (?,?,?,?,?)", SORTS)
        con.executemany("INSERT INTO color VALUES (?,?)", list(enumerate(COLORS, 1)))
        con.execute("INSERT INTO property VALUES ('','1000',0,?,0,0)", (day,))
        con.commit()
    finally:
        con.close()


def start_library(root: Path) -> None:
    """Make an empty rekordbox library on a stick that has none. Nothing on the stick is replaced."""
    folder = root / "PIONEER" / "rekordbox"
    if folder.exists() and any(folder.iterdir()):
        raise CannotWrite("This stick already has a rekordbox folder, so a new library is not started over it.")
    folder.mkdir(parents=True, exist_ok=True)
    day = f"{date.today()}"
    (folder / "export.pdb").write_bytes(empty_pdb(day))
    empty_onelibrary(folder / "exportLibrary.db", day)


# --- one song ----------------------------------------------------------------------------------


@dataclass
class Song:
    """Everything about one song that goes onto the stick."""

    track: Track
    path: str  # on the stick: /Contents/artist/album/file.mp3
    kind: int
    size: int
    bitrate: int
    depth: int
    rate: int
    number: int
    created: str
    master_db: int
    master_id: int
    analysis: dict[str, bytes]  # DAT, EXT, 2EX
    analysis_path: str  # on the stick
    made_here: str = ""  # "good" or "unsure" when the analysis is ours, not rekordbox's
    art: tuple[bytes, bytes] | None = None  # small and large jpg


def analysis_folder(path: str) -> str:
    """rekordbox names the folder with a song's analysis after the song's path on the stick."""
    h = 0
    raw = path.encode("utf-16-le")
    for unit in struct.unpack(f"<{len(raw) // 2}H", raw):
        h = (h * 0x34F5501D + unit * 0x93B6) & 0xFFFFFFFF
    q = h % 0x30D43
    a = (((((q >> 2 & 0x4000 | q & 0x2000) >> 3 | q & 0x200) >> 1 | q & 0xC0) >> 3 | q & 4) >> 1) | q & 1
    return f"/PIONEER/USBANLZ/P{a:03X}/{q:08X}"


def _clean(text: str, fallback: str) -> str:
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "_", text).strip()[:48].rstrip(" .")
    return fallback if not text or re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", text) else text


def place(track: Track, taken: Callable[[str], bool]) -> str:
    """Where the song goes on the stick, named like rekordbox does it."""
    file = Path(track.path)
    folder = f"/Contents/{_clean(track.artist, 'UnknownArtist')}/{_clean(track.album, 'UnknownAlbum')}"
    ext = file.suffix.lower()
    stem = _clean(file.stem, "song")
    for n in range(1, 1000):
        end = f" ({n})" if n > 1 else ""
        path = f"{folder}/{stem[: 48 - len(ext) - len(end)].rstrip(' .')}{end}{ext}"
        if not taken(path):
            return path
    raise CannotWrite(f"There is no free file name for '{track.title}'.")


# --- analysis files ----------------------------------------------------------------------------


def _mask(body: bytes, tag: bytes) -> bytes:
    """rekordbox scrambles two sections when it exports. Sections that already are scrambled stay as they are."""
    out = bytearray(body)
    if tag == b"PSSI" and struct.unpack_from(">H", body, 18)[0] in (1, 2, 3):
        count = struct.unpack_from(">H", body, 16)[0]
        for n in range(18, len(out)):
            out[n] ^= (_MASK[(n - 18) % 19] + count) & 0xFF
    elif tag == b"PVDI" and not body[12] & 0x80:
        out[12] |= 0x80
        for n in range(24, len(out)):
            out[n] ^= _VOCAL_MASK[(n - 24) % 19]
    return bytes(out)


@dataclass
class Cue:
    slot: int  # 0 is a memory cue, 1 to 8 are hot cues A to H
    start: int  # milliseconds
    end: int = -1  # loops only
    comment: str = ""


_SLOT_COLORS = {1: b"\0\xff\0\x17", 2: b"\0\0\xc4\xff"}


def cue_sections(cues: list[Cue], hot: bool) -> tuple[bytes, bytes]:
    """The same cues in the form for older (PCOB) and newer (PCO2) players."""
    mine = sorted((c for c in cues if (c.slot > 0) == hot), key=lambda c: -c.slot if hot else c.start)
    old, new = b"", b""
    for n, c in enumerate(mine):
        loop, end = (2, c.end) if c.end >= 0 else (1, 0xFFFFFFFF)
        around = (0xFFFF, 0xFFFF) if hot else (n - 1 & 0xFFFF, n + 1 if n + 1 < len(mine) else 0xFFFF)
        old += b"PCPT" + struct.pack(">5I2H2BH2I", 0x1C, 0x38, c.slot, 0, 0x10000, *around, loop, 0, 1000, c.start,
                                     end) + b"\0" * 16
        text = (c.comment + "\0").encode("utf-16-be") if c.comment else b""
        color = _SLOT_COLORS.get(c.slot, b"\0" * 4)
        body = struct.pack(">I2BH2I", c.slot, loop, 0, 1000, c.start, end) + b"\0\1" + b"\0" * 10 + struct.pack(
            ">I", len(text)) + text + color
        body += b"\0" * max(0, 0x68 - 12 - len(body))
        new += b"PCP2" + struct.pack(">2I", 0x10, 12 + len(body)) + body
    return (b"PCOB" + struct.pack(">3I2HI", 0x18, 0x18 + len(old), hot, 0, len(mine), 0xFFFFFFFF) + old,
            b"PCO2" + struct.pack(">3I2H", 0x14, 0x14 + len(new), hot, len(mine), 0) + new)


def pack(sections: list[bytes], path: str) -> bytes:
    name = (path + "\0").encode("utf-16-be")
    body = b"PPTH" + struct.pack(">3I", 16, 16 + len(name), len(name)) + name + b"".join(sections)
    return b"PMAI" + struct.pack(">2I", 28, 28 + len(body)) + bytes.fromhex("00000001000100000001000000000000") + body


def for_stick(files: dict[str, bytes], path: str, cues: list[Cue] | None) -> dict[str, bytes]:
    """Analysis files as rekordbox exports them: the song's new place, its cues, and the scrambled sections."""
    out = {}
    for ext, data in files.items():
        sections, seen = [], {b"PCOB": 0, b"PCO2": 0}
        for tag, body in _sections(data):
            if tag == b"PPTH":
                continue
            if tag in seen:
                hot = seen[tag] == 0
                seen[tag] += 1
                if cues is not None and ext == "DAT" and tag == b"PCOB":
                    body = cue_sections(cues, hot)[0]
                elif cues is not None and tag == b"PCO2":
                    body = cue_sections(cues, hot)[1]
            sections.append(_mask(body, tag))
        out[ext] = pack(sections, path)
    return out


def _saved_analysis(track: Track) -> dict[str, bytes]:
    files = {}
    if track.analysis:
        for ext in ("DAT", "EXT", "2EX"):
            f = Path(track.analysis).with_suffix(f".{ext}")
            if f.is_file():
                files[ext] = f.read_bytes()
    tags = {t for d in files.values() for t, _ in _sections(d)}
    return files if {b"PQTZ", b"PWAV", b"PWV3"} <= tags else {}


# --- where a song comes from -------------------------------------------------------------------


def _from_collection(lib: Library, ids: list[str]) -> tuple[dict[str, tuple[int, int]], dict[str, list[Cue]]]:
    """Identity and cues of songs in rekordbox's own database on the computer."""
    from pyrekordbox.masterdb.database import BLOB

    who, cues = {}, {i: [] for i in ids}
    with snapshot(Path(lib.location), BLOB) as con:
        row = con.execute("SELECT DBID FROM djmdProperty").fetchone()
        for i in ids:
            who[i] = (int(row[0]) if row else OUR_ID, int(i) & 0xFFFFFFFF)
            for kind, start, end, text in con.execute(
                    "SELECT Kind, InMsec, OutMsec, Comment FROM djmdCue WHERE ContentID=? AND "
                    "COALESCE(rb_local_deleted,0)=0 ORDER BY InMsec", (i,)):
                slot = kind - 1 if kind > 4 else kind  # 4 is not used for a hot cue
                if start is not None and 0 <= slot <= 8:
                    cues[i].append(Cue(slot, int(start), int(end) if end and end > 0 else -1, text or ""))
    return who, cues


def _from_stick(lib: Library, tracks: list[Track]) -> dict[str, tuple[int, int]]:
    who = {}
    pdb = Path(lib.location) / "PIONEER" / "rekordbox" / "export.pdb"
    if pdb.exists():
        p = rekordbox._Pdb(pdb.read_bytes())
        at = {str(p.u32(o + 0x48)): (p.u32(o + 0x18), p.u32(o + 0x14)) for o in p.rows(_TRACK)}
        who = {t.id: at[t.id] for t in tracks if t.id in at}
    return who


def _art(tags) -> tuple[bytes, bytes] | None:
    """Cover art from the music file, in the two sizes that players use."""
    from PIL import Image

    raw = None
    if hasattr(tags, "getall"):
        raw = next((p.data for p in tags.getall("APIC")), None)
    elif tags and tags.get("covr"):
        raw = bytes(tags["covr"][0])
    if not raw:
        return None
    try:
        with Image.open(io.BytesIO(raw)) as im:
            im.draft("RGB", (480, 480))
            picture = im.convert("RGB")
    except Exception:  # noqa: BLE001 - a damaged picture must not stop the song
        return None
    out = []
    for side in (80, 240):
        copy = picture.copy()
        copy.thumbnail((side, side))
        f = io.BytesIO()
        copy.save(f, "JPEG", quality=85)
        out.append(f.getvalue())
    return out[0], out[1]


def _file_facts(file: Path) -> tuple[dict[str, int], object]:
    facts = {"bitrate": 0, "depth": 16, "rate": 44100, "number": 0, "seconds": 0}
    try:
        f = mutagen.File(file)
    except (mutagen.MutagenError, OSError):
        f = None
    if f is None:
        return facts, None
    info = f.info
    facts["bitrate"] = round(getattr(info, "bitrate", 0) / 1000)
    facts["depth"] = getattr(info, "bits_per_sample", 0) or 16
    facts["rate"] = getattr(info, "sample_rate", 0) or 44100
    facts["seconds"] = int(getattr(info, "length", 0))
    raw = f.tags.get("TRCK") or f.tags.get("tracknumber") if f.tags else None
    m = re.match(r"\d+", str(raw[0] if isinstance(raw, list) else raw or ""))
    facts["number"] = min(int(m.group()), 65535) if m else 0
    pictures = getattr(f, "pictures", None)
    if pictures:  # flac
        return facts, {"covr": [pictures[0].data]}
    return facts, f.tags


def prepare(tracks: list[Track], libraries: list[Library], taken: Callable[[str], bool]) -> list[Song]:
    """Collect everything these songs need. Reads only; nothing is written anywhere."""
    by_source = {lib.source: lib for lib in libraries}
    who: dict[str, tuple[int, int]] = {}
    cues: dict[str, list[Cue]] = {}
    for source in {t.source for t in tracks}:
        lib, mine = by_source.get(source), [t for t in tracks if t.source == source]
        if lib and lib.app == "rekordbox":
            ids, marks = _from_collection(lib, [t.id for t in mine])
            cues |= {f"{source}:{i}": c for i, c in marks.items()}
        elif lib and lib.app == "rekordbox USB":
            ids = _from_stick(lib, mine)
        else:
            ids = {}
        who |= {f"{source}:{i}": x for i, x in ids.items()}
    songs, used = [], set()
    for t in tracks:
        file = Path(t.path)
        kind = FILE_TYPES.get(file.suffix.lower())
        if not kind:
            raise CannotWrite(f"'{t.title}' is a {file.suffix or 'file without a type'}. Players on a USB stick need "
                              "mp3, m4a, wav, aiff or flac.")
        path = place(t, lambda p: p.casefold() in used or taken(p))
        used.add(path.casefold())
        facts, tags = _file_facts(file)
        t.seconds = t.seconds or facts["seconds"]
        files, made = _saved_analysis(t), ""
        if not files:
            from . import waveforms

            try:
                files, t.bpm, sure = waveforms.analyse(t.path, t.bpm)
            except ValueError as e:
                raise CannotWrite(str(e)) from e
            made = "good" if sure >= 0.35 else "unsure"
        master = who.get(t.ref, (OUR_ID, zlib.crc32(f"{path}|{file.stat().st_size}".encode()) & 0xFFFFFFF or 1))
        folder = analysis_folder(path)
        n = next(n for n in range(10000) if not taken(f"{folder}/ANLZ{n:04d}.DAT") and
                 f"{folder}/{n}" not in used)
        used.add(f"{folder}/{n}")
        songs.append(Song(
            t, path, kind, file.stat().st_size, facts["bitrate"], facts["depth"], facts["rate"], facts["number"],
            f"{datetime.fromtimestamp(file.stat().st_mtime):%Y-%m-%d}", *master,
            for_stick(files, path, cues.get(t.ref)), f"{folder}/ANLZ{n:04d}.DAT", made, _art(tags)))
    return songs


# --- library records ---------------------------------------------------------------------------


def _isrc(text: str) -> bytes:
    return b"\x90" + struct.pack("<HBB", len(text) + 6, 0, 3) + text.encode("ascii") + b"\0" if text else b"\x03"


def track_row(s: Song, i: int, ids: dict[str, int], today: str) -> bytes:
    """One song in export.pdb."""
    t = s.track
    head = struct.pack(
        "<2H8I", 0x24, 0, _LINK, s.rate, 0, s.size, s.master_id, s.master_db, ids["art"], ids["key"])
    head += struct.pack("<10I", 0, 0, 0, s.bitrate, s.number, round(t.bpm * 100), ids["genre"], ids["album"],
                        ids["artist"], i)
    head += struct.pack("<6H", 0, 0, min(t.year, 65535), s.depth, min(t.seconds, 65535), 0x29)
    head = head[:0x58] + struct.pack("<2B2H", 0, 0, s.kind, 3)
    strings = [""] * 21
    strings[2:5], strings[6], strings[7] = ("2", "2", "1"), "ON", "ON"
    strings[10], strings[14], strings[15] = today, s.analysis_path, today
    strings[16], strings[17], strings[19], strings[20] = t.comment[:200], t.title, s.path.rsplit("/", 1)[1], s.path
    offsets, body = [], b""
    for text in strings:
        offsets.append(0x5E + 42 + len(body))
        body += _device_string(text)
    return head + struct.pack("<21H", *offsets) + body + b"\0" * 44


def add_songs_to_pdb(data: bytes, songs: list[Song], art: dict[str, int], today: str) -> bytes:
    w = _PdbWriter(data)
    r = w.reader
    used = {t: max((row[-1] for row in w.all_rows(t, words)), default=0)
            for t, words in ((_TRACK, 19), (_GENRE, 1), (_ARTIST, 2), (_ALBUM, 4), (_KEY, 1), (_ART, 1))}
    known = {
        _GENRE: {r.text(o + 4): r.u32(o) for o in r.rows(_GENRE)},
        _KEY: {r.text(o + 8): r.u32(o) for o in r.rows(_KEY)},
        _ARTIST: {r.text(o + (r.u16(o + 10) if r.u16(o) & 4 else r.d[o + 9])): r.u32(o + 4) for o in r.rows(_ARTIST)},
        _ALBUM: {(r.text(o + (r.u16(o + 22) if r.u16(o) & 4 else r.d[o + 21])), r.u32(o + 8)): r.u32(o + 12)
                 for o in r.rows(_ALBUM)},
    }

    def number(table: int, key, head: Callable[[int], bytes], text: str) -> int:
        if not text:
            return 0
        if key not in known[table]:
            i = known[table][key] = used[table] = used[table] + 1
            named = table in (_ARTIST, _ALBUM)
            w.append(table, [head(i) + _device_string(text) + b"\0" * (6 if named else 0)], numbered=named)
        return known[table][key]

    def album_head(artist: int) -> Callable[[int], bytes]:
        return lambda i: struct.pack("<2H4I2B", 0x80, 0, 0, artist, i, 0, 3, 22)

    for s in songs:
        t = s.track
        artist = number(_ARTIST, t.artist, lambda i: struct.pack("<2HI2B", 0x60, 0, i, 3, 10), t.artist)
        ids = {
            "artist": artist, "album": number(_ALBUM, (t.album, artist), album_head(artist), t.album),
            "genre": number(_GENRE, t.genre, lambda i: struct.pack("<I", i), t.genre),
            "key": number(_KEY, t.key, lambda i: struct.pack("<2I", i, i), t.key), "art": art.get(s.path, 0)}
        if ids["art"]:
            w.append(_ART, [struct.pack("<I", ids["art"]) + _device_string(art_path("a", ids["art"]))])
        used[_TRACK] += 1
        w.append(_TRACK, [track_row(s, used[_TRACK], ids, today)], numbered=True)
    counts = list(rekordbox._Pdb(bytes(w.d)).rows(_COUNT))
    if counts:
        w.put32(counts[-1] + 4, sum(1 for _ in rekordbox._Pdb(bytes(w.d)).rows(_TRACK)))
    return bytes(w.d)


def _check_version(con) -> None:
    want = {line.split("(")[0].split()[-1]: [c.split()[0] for c in line.split("(", 1)[1].rstrip(");").split(", ")]
            for line in ONELIBRARY.splitlines() if line.startswith("CREATE TABLE")}
    for table in ("content", "artist", "album", "genre", "key", "image", "property"):
        if [r[1] for r in con.execute(f"PRAGMA table_info({table})")] != want[table]:
            raise CannotWrite("This stick uses a newer OneLibrary version that this tool does not know yet.")


def add_songs_to_onelibrary(db: Path, songs: list[Song], art: dict[str, int], today: str) -> None:
    con = _open_onelibrary(db)
    try:
        _check_version(con)

        def number(table: str, name: str, **more: object) -> int | None:
            if not name:
                return None
            where = "".join(f" AND {k} IS ?" for k in more)
            row = con.execute(f"SELECT {table}_id FROM {table} WHERE name=?{where}", (name, *more.values())).fetchone()
            if row:
                return row[0]
            columns = ", ".join(("name", *more))
            marks = ",".join("?" * (1 + len(more)))
            return con.execute(f"INSERT INTO {table}({columns}) VALUES ({marks})", (name, *more.values())).lastrowid

        with con:
            for s in songs:
                t = s.track
                artist = number("artist", t.artist)
                album = number("album", t.album, artist_id=artist)
                if album:
                    con.execute("UPDATE album SET isComplation=0 WHERE album_id=? AND isComplation IS NULL", (album,))
                image = art.get(s.path)
                if image:
                    con.execute("INSERT INTO image VALUES (?,?)", (image, art_path("b", image)))
                row = {
                    "title": t.title, "subtitle": "", "bpmx100": round(t.bpm * 100), "length": t.seconds,
                    "trackNo": s.number, "discNo": 0, "artist_id_artist": artist, "artist_id_lyricist": 0,
                    "album_id": album, "genre_id": number("genre", t.genre), "key_id": number("key", t.key),
                    "color_id": 0, "image_id": image, "djComment": t.comment[:200], "rating": 0, "releaseYear": t.year,
                    "releaseDate": "", "dateCreated": s.created, "dateAdded": today, "path": s.path,
                    "fileName": s.path.rsplit("/", 1)[1], "fileSize": s.size, "fileType": s.kind,
                    "bitrate": s.bitrate, "bitDepth": s.depth, "samplingRate": s.rate, "isrc": "", "djPlayCount": 0,
                    "isHotCueAutoLoadOn": 1, "isKuvoDeliverStatusOn": 1, "kuvoDeliveryComment": "",
                    "masterDbId": s.master_db, "masterContentId": s.master_id,
                    "analysisDataFilePath": s.analysis_path, "analysedBits": 41, "contentLink": _LINK,
                    "hasModified": 0}
                con.execute(f"INSERT INTO content({', '.join(row)}) VALUES ({','.join('?' * len(row))})",
                            tuple(row.values()))
            con.execute("UPDATE property SET numberOfContents=(SELECT count(*) FROM content)")
        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise CannotWrite("The updated OneLibrary did not pass its integrity check.")
    finally:
        con.close()


def art_path(letter: str, n: int, large: bool = False) -> str:
    """Older players use the a files, newer ones the b files. rekordbox puts 20 pictures in a folder."""
    return f"/PIONEER/Artwork/{(n - 1) // 20 + 1:05d}/{letter}{n}{'_m' if large else ''}.jpg"


def next_art(work: Path) -> int:
    """The first picture number that neither library uses."""
    top = 0
    if (work / "export.pdb").exists():
        w = _PdbWriter((work / "export.pdb").read_bytes())
        if any(w.u32(0x1C + 16 * i) == _ART for i in range(w.u32(8))):
            top = max((r[0] for r in w.all_rows(_ART, 1)), default=0)
    if (work / "exportLibrary.db").exists():
        con = _open_onelibrary(work / "exportLibrary.db")
        try:
            _check_version(con)
            top = max(top, con.execute("SELECT COALESCE(max(image_id),0) FROM image").fetchone()[0])
        finally:
            con.close()
    return top + 1


def stick_files(s: Song, art: int) -> list[tuple[str, bytes | Path]]:
    """Every file of this song and where it goes. The music file is copied, the rest is written."""
    out: list[tuple[str, bytes | Path]] = [(s.path, Path(s.track.path))]
    out += [(s.analysis_path[:-3] + ext, data) for ext, data in s.analysis.items()]
    if art and s.art:
        out += [(art_path(letter, art, large), s.art[large]) for letter in "ab" for large in (False, True)]
    return [(p, d) for p, d in out if isinstance(d, bytes) or os.path.isfile(d)]


def add_records(work: Path, songs: list[Song], today: str) -> dict[str, int]:
    """Add the songs to the library files in `work`, which have to be copies. Returns the picture numbers used."""
    first = next_art(work)
    art = {s.path: first + n for n, s in enumerate(s for s in songs if s.art)}
    pdb, new = work / "export.pdb", work / "exportLibrary.db"
    if pdb.exists():
        pdb.write_bytes(add_songs_to_pdb(pdb.read_bytes(), songs, art, today))
    if new.exists():
        add_songs_to_onelibrary(new, songs, art, today)
    return art
