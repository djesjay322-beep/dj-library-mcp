"""An empty pendrive filled through the online version, without a computer."""

import time

import pytest
from mutagen.id3 import TIT2, TPE1
from mutagen.wave import WAVE
from test_web import on_stick, online, playlists, waiting  # noqa: F401

from dj_library_mcp import usbsongs, usbwrite
from dj_library_mcp.readers.folder import read_file

# ruff: noqa: F811


def add(online, path, name=""):
    return online.http("POST", "songs", params={"name": name or path.name}, content=path.read_bytes())


@pytest.fixture
def three(online, song, tmp_path):
    for n, bpm in enumerate((100, 120, 128), 1):
        path = song(tmp_path / "phone" / f"song {n}.wav", bpm=bpm)
        f = WAVE(path)
        f.add_tags()
        f.tags.add(TIT2(3, [f"Song {n}"]))
        f.tags.add(TPE1(3, ["Someone"]))
        f.save()
        assert add(online, path).json()["new"] is True
    for _ in range(300):
        if online.http("GET", "state").json()["songs"]["ready"] == 3:
            break
        time.sleep(0.2)
    return [t["ref"] for t in online.call("search_tracks", sources=["my-songs"], sort="title")["tracks"]]


def save(online, root, job, skip=()):
    """What the page does: songs first, then the library files."""
    for f in job["songs"]:
        target = root / f["path"]
        assert not target.exists() or f["replace"] or usbwrite._sha(target) == f["sha"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(online.http("GET", f"song/{job['id']}/{f['n']}").content)
        assert usbwrite._sha(target) == f["sha"]
    folder = root / "PIONEER" / "rekordbox"
    folder.mkdir(parents=True, exist_ok=True)
    for f in job["files"]:
        now = folder / f["name"]
        assert (usbwrite._sha(now) if now.exists() else "") == f["before"]
        if f["name"] not in skip:
            now.write_bytes(online.http("GET", f"file/{job['id']}/{f['name']}").content)


def send_empty(online):
    return online.http("POST", "update", data={"empty": "1"}, files={"none": ("none", b"")}).json()


def test_empty_pendrive(online, three, tmp_path):
    stick = tmp_path / "empty"
    assert "Add your songs" in send_empty(online)["error"]
    out = online.call("add_playlist_to_usb", source="new", refs=three, name="First night")
    assert out["songs_to_copy"] == 3 and waiting(online) == [("add", "First night")]
    job = send_empty(online)["job"]
    assert {f["name"]: f["before"] for f in job["files"]} == {"export.pdb": "", "exportLibrary.db": ""}
    save(online, stick, job)
    for lib in usbwrite._read_each(stick / "PIONEER" / "rekordbox", stick).values():
        assert [t.title for t in lib.tracks_of(lib.playlists[0])] == ["Song 1", "Song 2", "Song 3"]
        for t in lib.tracks.values():
            assert usbwrite.os.path.isfile(t.path) and usbwrite.os.path.isfile(t.analysis) and t.bpm
    assert online.http("POST", f"done/{job['id']}").json()["waiting"] == []
    again = online.send(on_stick(stick)).json()  # known from now on, by its songs
    assert (again["stick"], again["songs"], again["job"]) == ("new-pendrive", 3, None)
    assert "nothing to go back to" in online.send(on_stick(stick), "undo").json()["error"]

    # A second playlist uses the same files and copies nothing.
    online.call("add_playlist_to_usb", source="usb-new-pendrive", refs=three[:1], name="Second")
    job = online.send(on_stick(stick)).json()["job"]
    assert job["songs"] == []
    save(online, stick, job)
    online.http("POST", f"done/{job['id']}")
    assert online.http("POST", "forget-songs").json()["songs"]["ready"] == 0
    assert len(playlists(stick)["export.pdb"]) == 2


def test_first_save_that_stopped_half_way(online, three, tmp_path):
    stick = tmp_path / "empty"
    online.call("add_playlist_to_usb", source="new", refs=three, name="First")
    save(online, stick, send_empty(online)["job"], skip=("exportLibrary.db",))
    out = online.send(on_stick(stick)).json()
    assert out["stick"] == "new-pendrive" and [f["name"] for f in out["job"]["files"]] == ["exportLibrary.db"]
    save(online, stick, out["job"])
    out = online.send(on_stick(stick)).json()  # the page never said that it was done
    assert out["job"] is None and [s["name"] for s in out["saved"]] == ["First"] and waiting(online) == []
    a, b = playlists(stick).values()
    assert a == b == [("First", ["Song 1", "Song 2", "Song 3"])]
    assert not online.http("GET", "state").json()["empty_plan"]


def test_new_songs_next_to_old_ones(online, three, song, tmp_path):
    stick = tmp_path / "stick"
    usbsongs.start_library(stick)
    known = song(tmp_path / "pc" / "Dholida.wav", bpm=110)
    usbwrite.add_songs(stick, [read_file(known, "pc", "1")], [], "Mine")
    online.send(on_stick(stick), label="my stick")
    old = playlists(stick)
    known = online.call("search_tracks", sources=["usb-my-stick"], query="Dholida")["tracks"][0]["ref"]
    online.call("add_playlist_to_usb", source="usb-my-stick", refs=[three[1], known], name="Mixed")
    ref = online.call("list_libraries")["waiting_to_be_saved"][0]["songs"][0]["ref"]
    assert ref == three[1]
    online.call("change_usb_playlist", source="usb-my-stick", name="Mixed", refs=[known, ref, three[0]])
    save(online, stick, online.send(on_stick(stick)).json()["job"])
    assert playlists(stick) == {f: [*p, ("Mixed", ["Dholida", "Song 2", "Song 1"])] for f, p in old.items()}


def test_cancelled_plan_leaves_nothing(online, three):
    online.call("add_playlist_to_usb", source="new", refs=three, name="Never")
    assert online.http("POST", "forget-songs").json()["songs"]["ready"] == 3  # still needed
    online.call("remove_usb_playlist", source="new", name="Never")
    state = online.http("GET", "state").json()
    assert state["sticks"] == [] and not state["empty_plan"]


def test_what_is_not_a_song(online, tmp_path, three):
    f = tmp_path / "x.mp3"
    f.write_bytes(b"not music at all")
    assert "not a song" in add(online, f).json()["error"]
    assert "left out" in add(online, f, "folder/evil.exe").json()["error"]
    assert add(online, tmp_path / "phone" / "song 1.wav", "copy.wav").json()["new"] is False
    assert online.http("POST", "songs", key="wrong", content=b"x").status_code == 404
