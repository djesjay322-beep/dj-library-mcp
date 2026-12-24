"""Makes small DJ libraries in each app's own format. No real user data is used."""

import sqlite3
import struct
import wave

import numpy as np
import pytest


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Tests never look at the real computer: no discovery, own cache and output folders."""
    monkeypatch.setenv("DJ_LIBRARY_DISCOVER", "0")
    monkeypatch.setenv("DJ_LIBRARY_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("DJ_LIBRARY_OUTPUT", str(tmp_path / "out"))
    monkeypatch.delenv("DJ_LIBRARY_PATHS", raising=False)


def write_song(path, bpm=120.0, seconds=30, minor=True, loud=0.5):
    """A kick on every beat with a chord on top."""
    rate = 22050
    t = np.arange(int(rate * seconds)) / rate
    beat = (t * bpm / 60) % 1 * 60 / bpm
    kick = np.sin(2 * np.pi * 55 * beat) * np.exp(-beat * 25)
    notes = (220.0, 261.63 if minor else 277.18, 329.63)  # A minor or A major
    chord = sum(np.sin(2 * np.pi * f * t) for f in notes) / 6
    y = (loud * (kick + chord) / 1.6 * 32767).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", ""))
        w.writeframes(y.tobytes())
    return path


@pytest.fixture
def song():
    return write_song


def chunk(tag, body):
    return tag.encode() + struct.pack(">I", len(body)) + body


def text(tag, value):
    return chunk(tag, value.encode("utf-16-be"))


@pytest.fixture
def serato(tmp_path):
    root = tmp_path / "stick" / "_Serato_"
    (root / "Subcrates").mkdir(parents=True)
    songs = [("Music/one.mp3", "Kesariya", "Arijit Singh", "94.00", "Em", "04:28.10"),
             ("Music/two.mp3", "Losing It", "Fisher", "125.00", "8A", "06:10.00")]
    db = text("vrsn", "2.0/Serato Scratch LIVE Database")
    for path, title, artist, bpm, key, length in songs:
        db += chunk("otrk", text("ttyp", "mp3") + text("pfil", path) + text("tsng", title) + text("tart", artist)
                    + text("tbpm", bpm) + text("tkey", key) + text("tlen", length)
                    + chunk("uadd", struct.pack(">I", 1_700_000_000)))
    (root / "database V2").write_bytes(db)
    crate = text("vrsn", "1.0/Serato ScratchLive Crate")
    for path in ("Music/two.mp3", "Music/one.mp3", "Music/not in database.mp3"):
        crate += chunk("otrk", text("ptrk", path))
    (root / "Subcrates" / "Weddings%%Sangeet.crate").write_bytes(crate)
    return root


@pytest.fixture
def traktor(tmp_path):
    nml = tmp_path / "collection.nml"
    nml.write_text("""<?xml version="1.0" encoding="UTF-8" standalone="no" ?>
<NML VERSION="19"><COLLECTION ENTRIES="2">
<ENTRY TITLE="Cola" ARTIST="CamelPhat"><LOCATION DIR="/:Users/:me/:Music/:" FILE="cola.mp3" VOLUME="C:"/>
<ALBUM TITLE="Cola EP"/><INFO GENRE="House" PLAYTIME="223" KEY="8m" IMPORT_DATE="2024/3/9" RELEASE_DATE="2017/6/16"
 PLAYCOUNT="4"/><TEMPO BPM="122.000008"/><MUSICAL_KEY VALUE="21"/></ENTRY>
<ENTRY TITLE="Opus" ARTIST="Eric Prydz"><LOCATION DIR="/:Users/:me/:" FILE="opus.mp3" VOLUME="Macintosh HD"/>
<TEMPO BPM="126"/><MUSICAL_KEY VALUE="5"/></ENTRY></COLLECTION>
<PLAYLISTS><NODE TYPE="FOLDER" NAME="$ROOT"><SUBNODES COUNT="1"><NODE TYPE="FOLDER" NAME="Club"><SUBNODES COUNT="2">
<NODE TYPE="PLAYLIST" NAME="Peak"><PLAYLIST ENTRIES="2" TYPE="LIST">
<ENTRY><PRIMARYKEY TYPE="TRACK" KEY="Macintosh HD/:Users/:me/:opus.mp3"/></ENTRY>
<ENTRY><PRIMARYKEY TYPE="TRACK" KEY="C:/:Users/:me/:Music/:cola.mp3"/></ENTRY></PLAYLIST></NODE>
<NODE TYPE="SMARTLIST" NAME="Recent"/></SUBNODES></NODE></SUBNODES></NODE></PLAYLISTS></NML>""", "utf-8")
    return nml


@pytest.fixture
def engine(tmp_path):
    lib = tmp_path / "Engine Library"
    (lib / "Database2").mkdir(parents=True)
    con = sqlite3.connect(lib / "Database2" / "m.db")
    con.executescript("""
CREATE TABLE Track(id INTEGER PRIMARY KEY, path, filename, title, artist, album, genre, bpm, bpmAnalyzed, key, length,
 year, comment, dateAdded);
CREATE TABLE Playlist(id INTEGER PRIMARY KEY, title, parentListId, nextListId);
CREATE TABLE PlaylistEntity(id INTEGER PRIMARY KEY, listId, trackId, nextEntityId);
INSERT INTO Track VALUES(1,'../Music/a.mp3','a.mp3','Alpha','DJ A','','House',120,120.02,1,200,2020,'',1700000000),
 (2,'../Music/b.mp3','b.mp3',NULL,NULL,NULL,NULL,128,NULL,0,210,NULL,NULL,NULL),
 (3,'../Music/c.mp3','c.mp3','Gamma','DJ C','','House',124,124.0,2,220,2021,'',1700000000);
INSERT INTO Playlist VALUES(1,'Gigs',0,0),(2,'Second',1,0),(3,'First',1,2);
INSERT INTO PlaylistEntity VALUES(1,3,2,0),(2,3,3,1),(3,3,1,2);""")
    con.commit()
    con.close()
    return lib


@pytest.fixture
def virtualdj(tmp_path):
    root = tmp_path / "VirtualDJ"
    (root / "Playlists").mkdir(parents=True)
    (root / "MyLists").mkdir()
    (root / "database.xml").write_text("""<?xml version="1.0" encoding="UTF-8"?>
<VirtualDJ_Database Version="2024"><Song FilePath="C:\\Music\\nadaaniyan.mp3" FileSize="1">
<Tags Author="Akshath" Title="Nadaaniyan" Genre="Indie" Year="2023" Bpm="0.5"/>
<Infos SongLength="182.4" PlayCount="3" FirstSeen="1700000000"/><Scan Bpm="0.468750" Key="F#m"/></Song>
<Song FilePath="netsearch://123"/></VirtualDJ_Database>""", "utf-8")
    (root / "Playlists" / "Friday.m3u").write_text(
        "#EXTVDJ:<time>22:00</time>\nC:\\Music\\nadaaniyan.mp3\nC:\\Music\\other.mp3\n", "utf-8")
    (root / "MyLists" / "Chill.vdjfolder").write_text(
        '<VirtualFolder><song path="C:\\Music\\other.mp3" idx="0"/></VirtualFolder>', "utf-8")
    return root


class PdbBuilder:
    """Writes a tiny export.pdb: one page per table, up to 16 rows."""

    PAGE = 4096

    def __init__(self):
        self.tables = {}

    @staticmethod
    def s(value):
        if value.isascii() and len(value) < 120:
            return bytes([(len(value) + 1) << 1 | 1]) + value.encode()
        raw = value.encode("utf-16-le")
        return b"\x90" + struct.pack("<H", len(raw) + 4) + b"\0" + raw

    def add(self, table, row):
        self.tables.setdefault(table, []).append(row)

    def track(self, i, title, artist, bpm, key, seconds, path):
        head = bytearray(0x5E)
        struct.pack_into("<I", head, 0x20, key)
        struct.pack_into("<I", head, 0x38, int(bpm * 100))
        struct.pack_into("<I", head, 0x44, artist)
        struct.pack_into("<I", head, 0x48, i)
        struct.pack_into("<H", head, 0x54, seconds)
        strings = {10: "2024-01-02", 17: title, 20: path}
        offsets, body, pos = [], b"", 0x5E + 42
        for n in range(21):
            raw = self.s(strings.get(n, ""))
            offsets.append(pos + len(body))
            body += raw
        self.add(0, bytes(head) + struct.pack("<21H", *offsets) + body)

    def data(self):
        total = len(self.tables)
        out = bytearray(self.PAGE)
        struct.pack_into("<6I", out, 0, 0, self.PAGE, total, 2 * total + 1, 5, 2)
        for n, (kind, rows) in enumerate(self.tables.items()):
            number = n + 1
            reserved = total + number  # the empty page this table will use next
            struct.pack_into("<4I", out, 0x1C + 16 * n, kind, reserved, number, number)
            page = bytearray(self.PAGE)
            struct.pack_into("<5I", page, 0, 0, number, kind, reserved, 1)
            page[0x18:0x1B] = (len(rows) << 13 | len(rows)).to_bytes(3, "little")
            page[0x1B] = 0x24
            pos, bits = 0, 0
            for r, row in enumerate(rows):
                page[0x28 + pos : 0x28 + pos + len(row)] = row
                struct.pack_into("<H", page, self.PAGE - 6 - 2 * r, pos)
                bits |= 1 << r
                pos += (len(row) + 3) // 4 * 4
            struct.pack_into("<H", page, self.PAGE - 4, bits)
            struct.pack_into("<HH", page, 0x1C, self.PAGE - 0x28 - pos - 2 * len(rows) - 4, pos)
            out += page
        return bytes(out)


@pytest.fixture
def usb(tmp_path):
    root = tmp_path / "usb"
    p = PdbBuilder()
    names = ["Khalasi", "Kesariyo Rang", "Dholida", "Laal Ghaghra", "Nagada Sang Dhol", "Chogada"]
    for n, title in enumerate(names, 1):
        path = write_song(root / "Contents" / f"{n}.wav", 116 + 2 * n, 80, loud=0.1 + 0.12 * n)
        p.track(n, title, n % 3 + 1, 116 + 2 * n, n % 2 + 1, 200, "/Contents/" + path.name)
    p.track(7, "Lost file \u0a97\u0ab0\u0aac\u0acb", 1, 120, 1, 200, "/Contents/gone.wav")
    for n, artist in enumerate(("Aditya Gadhvi", "Falguni Pathak", "Darshan Raval"), 1):
        p.add(2, struct.pack("<HHI", 0x60, 0, n) + bytes([3, 10]) + p.s(artist))
    for n, key in enumerate(("Am", "8A"), 1):
        p.add(5, struct.pack("<II", n, n) + p.s(key))
    p.add(7, struct.pack("<5I", 0, 0, 0, 1, 1) + p.s("Festivals"))
    p.add(7, struct.pack("<5I", 1, 0, 0, 2, 0) + p.s("Garba Night"))
    for n in range(1, 8):
        p.add(8, struct.pack("<3I", n, 8 - n, 2))
    p.add(11, struct.pack("<I", 1) + p.s("HISTORY 001"))
    p.add(12, struct.pack("<3I", 1, 1, 1))
    folder = root / "PIONEER" / "rekordbox"
    folder.mkdir(parents=True)
    (folder / "export.pdb").write_bytes(p.data())
    return root


@pytest.fixture
def both_formats(usb):
    """The same stick with a OneLibrary copy too, using different track ids as real sticks do."""
    from pyrekordbox.onelibrary.database import BLOB
    from pyrekordbox.utils import deobfuscate
    from sqlcipher3 import dbapi2 as sqlcipher

    from dj_library_mcp.readers.rekordbox import read_pdb

    folder = usb / "PIONEER" / "rekordbox"
    old = read_pdb(folder / "export.pdb", usb, "usb")
    con = sqlcipher.connect(str(folder / "exportLibrary.db"))
    con.execute(f"PRAGMA key='{deobfuscate(BLOB)}'")
    con.executescript("""
CREATE TABLE content(content_id integer primary key, title, artist_id_artist, album_id, genre_id, bpmx100, key_id,
 length, releaseYear, djPlayCount, djComment, path, dateAdded, analysisDataFilePath, fileName);
CREATE TABLE artist(artist_id integer primary key, name);
CREATE TABLE album(album_id integer primary key, name);
CREATE TABLE genre(genre_id integer primary key, name);
CREATE TABLE key(key_id integer primary key, name);
CREATE TABLE playlist(playlist_id integer primary key, sequenceNo integer, name varchar, image_id integer,
 attribute integer, playlist_id_parent integer);
CREATE TABLE playlist_content(playlist_id integer, content_id integer, sequenceNo integer);
CREATE TABLE history(history_id integer primary key, sequenceNo, name, attribute, history_id_parent);
CREATE TABLE history_content(history_id, content_id, sequenceNo);
INSERT INTO playlist VALUES(1,0,'Festivals',NULL,1,0),(2,0,'Garba Night',NULL,0,1);""")
    for i, t in old.tracks.items():
        path = "/Contents/" + t.path.replace("\\", "/").rsplit("/", 1)[1]
        con.execute("INSERT INTO content(content_id,title,bpmx100,length,path) VALUES(?,?,?,?,?)",
                    (int(i) + 100, t.title, int(t.bpm * 100), t.seconds, path))
    con.executemany("INSERT INTO playlist_content VALUES(2,?,?)",
                    [(int(i) + 100, n) for n, i in enumerate(old.playlists[0].track_ids, 1)])
    con.commit()
    con.close()
    (folder / "exportExt.pdb").write_bytes(b"tags")
    return usb
