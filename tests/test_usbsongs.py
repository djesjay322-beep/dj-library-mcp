"""Copying songs onto a stick, starting an empty one, and the all-in-one tool."""

import os
import re
import struct
from pathlib import Path

import pytest

from dj_library_mcp import server, usbsongs, usbwrite, waveforms
from dj_library_mcp.analysis import _sections
from dj_library_mcp.model import Track
from dj_library_mcp.readers import folder, rekordbox
from dj_library_mcp.store import Store
from dj_library_mcp.usbwrite import CannotWrite

NAMES = ["Asha - Khalasi", "Falguni - Dholida", "Darshan - Chogada", "Asha - Kesariyo",
         "\u0a97\u0ab0\u0aac\u0acb - \u0ab0\u0abe\u0ab8"]


@pytest.fixture(autouse=True)
def rekordbox_closed(monkeypatch):
    monkeypatch.setattr("pyrekordbox.utils.get_rekordbox_pid", lambda *a, **k: 0)


@pytest.fixture(scope="module")
def recordings(tmp_path_factory):
    from conftest import write_song

    where = tmp_path_factory.mktemp("music")
    for n, name in enumerate(NAMES):
        write_song(where / f"{name}.wav", 118 + 2 * n, 80, minor=n % 2 == 0, loud=0.3 + 0.1 * n)
    return where


@pytest.fixture
def music(recordings):
    return list(folder.read(recordings, "folder-2").tracks.values())


@pytest.fixture
def stick(tmp_path):
    root = tmp_path / "stick"
    root.mkdir()
    usbsongs.start_library(root)
    return root


def everything(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_empty_stick_gets_songs_and_a_playlist(stick, music):
    empty = everything(stick)
    out = usbwrite.add_songs(stick, music, [], "Garba", 300)
    assert (out["copied_now"], out["tracks"], out["still_to_copy"]) == (5, 5, 0) and len(out["written_for"]) == 2
    lib = rekordbox.read_usb(stick, "usb")
    assert lib.warnings == [] and [t.title for t in lib.tracks_of(lib.playlists[0])] == [t.title for t in music]
    assert sorted(t.artist for t in lib.tracks.values()) == sorted(n.split(" - ")[0] for n in NAMES)
    for t in lib.tracks.values():
        assert os.path.isfile(t.path) and t.path.startswith(str(stick / "Contents"))
        for ext in (".DAT", ".EXT", ".2EX"):
            body = Path(t.analysis).with_suffix(ext).read_bytes()
            assert len(body) == struct.unpack_from(">I", body, 8)[0]
            place = next(b for tag, b in _sections(body) if tag == b"PPTH")[16:].decode("utf-16-be").rstrip("\0")
            assert stick / place.lstrip("/") == Path(t.path)
    usbwrite.restore(stick)
    assert everything(stick) == empty


def test_song_already_there_is_not_copied_again(stick, music):
    usbwrite.add_songs(stick, music[:2], [])
    out = usbwrite.add_songs(stick, music[:3], [], "Three")
    assert (out["copied_now"], out["already_on_stick"], out["tracks"]) == (1, 2, 3)
    assert len(rekordbox.read_usb(stick, "usb").tracks) == 3


def test_long_copy_in_parts_is_undone_as_one(stick, music):
    empty = everything(stick)
    left = [usbwrite.add_songs(stick, music[:3], [], "Parts", 0)["still_to_copy"] for _ in range(3)]
    assert left == [2, 1, 0]
    assert [len(p.track_ids) for p in rekordbox.read_usb(stick, "usb").playlists] == [3]
    usbwrite.restore(stick)
    assert everything(stick) == empty


def test_pulled_out_while_copying(stick, music, monkeypatch):
    empty, real, calls = everything(stick), usbwrite._put_new, []

    def flaky(data, target, written):
        calls.append(target)
        if len(calls) == 6:
            raise OSError("device not ready")
        real(data, target, written)

    monkeypatch.setattr(usbwrite, "_put_new", flaky)
    with pytest.raises(OSError, match="not ready"):
        usbwrite.add_songs(stick, music, [], "x")
    assert everything(stick) == empty


def test_never_over_an_existing_library(stick, usb):
    for root in (stick, usb):
        before = everything(root)
        with pytest.raises(CannotWrite, match="already has a rekordbox folder"):
            usbsongs.start_library(root)
        assert everything(root) == before


def test_unknown_library_version_is_refused(both_formats, music):
    before = everything(both_formats)
    with pytest.raises(CannotWrite, match="newer OneLibrary version"):
        usbwrite.add_songs(both_formats, music[:1], [], "x")
    assert everything(both_formats) == before


def test_many_songs_fill_pages():
    songs = [usbsongs.Song(Track("x", str(n), f"Song {n}", f"Artist {n % 40}", f"Album {n}", "Garba", 120, "Am",
                                 200), f"/Contents/{n}.mp3", 1, 5000, 320, 16, 44100, 0, "2026-01-01", 1, n + 1, {},
                           f"/PIONEER/USBANLZ/{n}/ANLZ0000.DAT", "", (b"a", b"b")) for n in range(300)]
    data = usbsongs.add_songs_to_pdb(usbsongs.empty_pdb("2026-01-01"), songs,
                                     {s.path: n + 1 for n, s in enumerate(songs)}, "2026-01-02")
    p = rekordbox._Pdb(data)
    counts = {t: sum(1 for _ in p.rows(t)) for t in (0, 1, 2, 3, 5, 13, 16, 17, 18)}
    assert counts == {0: 300, 1: 1, 2: 40, 3: 300, 5: 1, 13: 300, 16: 27, 17: 22, 18: 17}
    assert p.u32(next(p.rows(19)) + 4) == 300
    assert len({p.u32(o + 0x48) for o in p.rows(0)}) == 300


def test_folder_names_and_places():
    assert re.fullmatch(r"/PIONEER/USBANLZ/P[0-9A-F]{3}/000[0-9A-F]{5}", usbsongs.analysis_folder("/Contents/a.mp3"))
    t = Track("x", "1", "t", "AC/DC?", "CON", path="C:/x/" + "n" * 80 + ".MP3")
    assert usbsongs.place(t, lambda p: False) == f"/Contents/AC_DC_/UnknownAlbum/{'n' * 44}.mp3"
    seen = []
    assert usbsongs.place(t, lambda p: not seen.append(p) and len(seen) < 2).endswith(f"{'n' * 40} (2).mp3")


def test_cues_and_scrambling():
    cues = [usbsongs.Cue(1, 1956, comment="1.1Bars"), usbsongs.Cue(0, 5000), usbsongs.Cue(0, 9000, 11000)]
    old, new = usbsongs.cue_sections(cues, True)
    assert (len(old), len(new)) == (80, 124) and struct.unpack_from(">I", old, 24 + 32)[0] == 1956
    old, new = usbsongs.cue_sections(cues, False)
    assert struct.unpack_from(">H", old, 18)[0] == 2 and struct.unpack_from(">I", old, 24 + 56 + 36)[0] == 11000
    phrase = b"PSSI" + struct.pack(">3I2H", 32, 56, 24, 1, 2) + bytes(36)
    once = usbsongs._mask(phrase, b"PSSI")
    assert once != phrase and usbsongs._mask(once, b"PSSI") == once


def test_beats_of_a_file_rekordbox_never_saw(recordings):
    for n, name in enumerate(NAMES[:3]):
        y = waveforms._decode(str(recordings / f"{name}.wav"))
        bpm, first, _ = waveforms.beat_grid(y)
        assert bpm == 118 + 2 * n
        period = 60 / bpm
        off = (first - waveforms.STEP / waveforms.RATE + period / 2) % period - period / 2
        assert abs(off) < 0.02


# --- the tools ----------------------------------------------------------------------------------


@pytest.fixture
def tools(stick, recordings, monkeypatch):
    monkeypatch.setenv("DJ_LIBRARY_PATHS", os.pathsep.join((str(stick), str(recordings))))
    monkeypatch.setattr(server, "store", Store())
    return stick


def call(tool, **arguments):
    return server.TOOLS[tool][0](**arguments)


def refs():
    return [f"folder-2:{n}" for n in range(1, 6)]


def test_make_gig(tools):
    before = everything(tools)
    asked = {"stick": "usb-1", "name": "Navratri", "refs": refs()}
    plan = call("make_gig_usb", **asked, plan_only=True)
    assert len(plan["plan"]["to_copy"]) == 5 and everything(tools) == before
    out = call("make_gig_usb", **asked)
    assert out["songs_ready_to_play"] == 5 and out["all_there"] and "before_the_gig" in out
    again = call("make_gig_usb", stick="usb-1", name="Again", refs=refs()[:3])
    assert again["copied_now"] == 0 and again["all_there"]


def test_missing_songs_are_swapped_for_songs_on_the_stick(tools):
    call("copy_songs_to_usb", stick="usb-1", refs=refs()[:3])
    out = call("make_gig_usb", stick="usb-1", name="Swap", refs=[refs()[0], refs()[4]], missing="swap")
    assert len(out["swapped"]) == 1 and out["to_copy"] == [] and out["songs_ready_to_play"] == 2
    built = call("build_set", minutes=10, stick="usb-1", playlists=["(top folder)"], minutes_per_song=2,
                 measure_seconds=0)
    assert built["swapped_because_not_on_stick"] and all(r["ref"].startswith("usb-1:") for r in built["set"])


def test_set_from_scratch_uses_the_stick_first(tools):
    call("copy_songs_to_usb", stick="usb-1", refs=refs()[:2])
    out = call("make_gig_usb", stick="usb-1", name="Built", minutes=8, minutes_per_song=2)
    assert out["songs"] == 4 and out["already_on_stick"] == 2 and out["all_there"]


def test_test_mode_and_restore(tools):
    call("copy_songs_to_usb", stick="usb-1", refs=refs())
    before = usbwrite._hashes(tools / "PIONEER/rekordbox")
    assert "5 songs" in str(call("test_usb_stick", stick="usb-1"))
    assert server.TEST_NAME in [p.path for p in server.store.libraries(["usb-1"])[0].playlists]
    call("test_usb_stick", stick="usb-1", result="works", player="XDJ-RX3")
    assert "before_the_gig" not in call("make_gig_usb", stick="usb-1", name="Now", refs=refs())
    saved = call("restore_usb_backup", stick="usb-1")["backups"]
    assert len(saved) == 4 and saved[2]["saved_before"] == f"adding '{server.TEST_NAME}'"
    call("restore_usb_backup", stick="usb-1", backup=saved[2]["backup"])
    assert usbwrite._hashes(tools / "PIONEER/rekordbox") == before


def test_new_stick_only_when_asked(tools, tmp_path, monkeypatch):
    blank = tmp_path / "blank"
    blank.mkdir()
    monkeypatch.setattr(server, "drives", lambda: [("Q", blank)])
    with pytest.raises(Exception, match="no rekordbox library yet"):
        call("copy_songs_to_usb", stick="Q", refs=refs())
    monkeypatch.setattr(server, "stick_problem", lambda root: "This stick is formatted as NTFS.")
    with pytest.raises(Exception, match="NTFS"):
        call("copy_songs_to_usb", stick="Q", refs=refs(), start_new_library=True)
    assert everything(blank) == {}
