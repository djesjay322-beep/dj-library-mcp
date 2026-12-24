import os
from pathlib import Path

from dj_library_mcp import export
from dj_library_mcp.model import Track
from dj_library_mcp.readers import engine as engine_reader
from dj_library_mcp.readers import folder, rekordbox
from dj_library_mcp.readers import serato as serato_reader
from dj_library_mcp.readers import traktor as traktor_reader
from dj_library_mcp.readers import virtualdj as virtualdj_reader


def test_rekordbox_usb(usb):
    lib = rekordbox.read_usb(usb, "usb")
    assert len(lib.tracks) == 7
    t = lib.tracks["1"]
    assert (t.title, t.artist, t.bpm, t.camelot, t.seconds) == ("Khalasi", "Falguni Pathak", 118.0, "8A", 200)
    assert Path(t.path) == usb / "Contents" / "1.wav"
    assert lib.tracks["7"].title == "Lost file \u0a97\u0ab0\u0aac\u0acb"
    assert [(p.path, p.track_ids) for p in lib.playlists] == [
        ("Festivals / Garba Night", ["7", "6", "5", "4", "3", "2", "1"])]
    assert [(h.path, h.track_ids) for h in lib.history] == [("HISTORY 001", ["1"])]


def test_serato(serato):
    lib = serato_reader.read(serato, "serato")
    assert [t.title for t in lib.tracks.values()] == ["Kesariya", "Losing It", "not in database"]
    t = lib.tracks["1"]
    assert (t.artist, t.bpm, t.camelot, t.seconds, t.added) == ("Arijit Singh", 94.0, "9A", 268, "2023-11-14")
    assert lib.playlists[0].path == "Weddings / Sangeet"
    assert lib.playlists[0].track_ids == ["2", "1", "c3"]
    root = Path(serato.anchor) if os.name == "nt" else serato.parent
    assert Path(t.path) == root / "Music" / "one.mp3"


def test_traktor(traktor):
    lib = traktor_reader.read(traktor, "traktor")
    cola, opus = lib.tracks.values()
    assert (cola.title, cola.bpm, cola.camelot, cola.year, cola.added) == ("Cola", 122.0, "8A", 2017, "2024-03-09")
    assert cola.path == "C:/Users/me/Music/cola.mp3"
    assert (opus.camelot, opus.path) == ("7B", "/Users/me/opus.mp3")
    assert (lib.playlists[0].path, lib.playlists[0].track_ids) == ("Club / Peak", ["2", "1"])
    assert "Recent" in lib.warnings[0]


def test_engine(engine):
    before = (engine / "Database2" / "m.db").read_bytes()
    lib = engine_reader.read(engine, "engine")
    assert [(t.title, t.bpm, t.camelot) for t in lib.tracks.values()] == [
        ("Alpha", 120.02, "8A"), ("b", 128.0, "8B"), ("Gamma", 124.0, "9B")]
    assert Path(lib.tracks["1"].path) == engine.parent / "Music" / "a.mp3"
    assert [p.path for p in lib.playlists] == ["Gigs", "Gigs / First", "Gigs / Second"]
    assert lib.playlists[1].track_ids == ["1", "3", "2"]
    assert (engine / "Database2" / "m.db").read_bytes() == before
    assert [p.name for p in (engine / "Database2").iterdir()] == ["m.db"]


def test_virtualdj(virtualdj):
    lib = virtualdj_reader.read(virtualdj, "vdj")
    t = lib.tracks["1"]
    assert (t.title, t.artist, t.bpm, t.camelot, t.seconds, t.plays) == ("Nadaaniyan", "Akshath", 128.0, "11A", 182, 3)
    assert {p.path: len(p.track_ids) for p in lib.playlists} == {"Friday": 2, "Chill": 1}
    assert len(lib.tracks) == 2


def test_folder(tmp_path, song):
    song(tmp_path / "m" / "Garba" / "01 Falguni Pathak - Indhana Winva.wav", seconds=3)
    (tmp_path / "m" / "broken.mp3").write_bytes(b"not audio")
    lib = folder.read(tmp_path / "m", "folder")
    found = {t.title: t for t in lib.tracks.values()}
    assert found["Indhana Winva"].artist == "Falguni Pathak"
    assert found["Indhana Winva"].seconds == 3
    assert "broken" in found
    assert {p.path for p in lib.playlists} == {"(top folder)", "Garba"}


TRACKS = [
    Track("s", "1", 'Tum & "Hi" <3', "A.R. Rahman", bpm=94.5, key="Am", seconds=200, path="E:/Contents/a b #1.mp3"),
    Track("s", "2", "\u0ca8\u0ca8\u0ccd\u0ca8", "Raghu Dixit", bpm=120, seconds=180, path="E:/Contents/\u0ca8.mp3"),
]


def test_rekordbox_xml_round_trip(tmp_path):
    f = tmp_path / "x.xml"
    f.write_text(export.rekordbox_xml([*TRACKS, TRACKS[0]], "Set <1>"), "utf-8")
    lib = rekordbox.read_xml(f, "xml")
    assert [(t.title, t.artist, t.bpm, t.path) for t in lib.tracks.values()] == [
        (t.title, t.artist, t.bpm, t.path) for t in TRACKS]
    assert [(p.path, p.track_ids) for p in lib.playlists] == [("Set <1>", ["1", "2", "1"])]


def test_serato_crate_round_trip(tmp_path):
    root = tmp_path / "_Serato_" / "Subcrates"
    root.mkdir(parents=True)
    (root / "Set.crate").write_bytes(export.serato_crate(TRACKS))
    lib = serato_reader.read(root.parent, "serato")
    assert [Path(t.path).name for t in lib.tracks_of(lib.playlists[0])] == ["a b #1.mp3", "\u0ca8.mp3"]
    assert all("E:" not in Path(t.path).parts[1:] for t in lib.tracks.values())
