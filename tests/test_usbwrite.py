"""Writing a playlist to a stick, and everything that has to stop it."""

import shutil

import pytest

from dj_library_mcp import usbwrite
from dj_library_mcp.readers import rekordbox
from dj_library_mcp.usbwrite import CannotWrite


@pytest.fixture(autouse=True)
def rekordbox_closed(monkeypatch):
    monkeypatch.setattr("pyrekordbox.utils.get_rekordbox_pid", lambda *a, **k: 0)


def databases(root):
    return {p.name: p.read_bytes() for p in (root / "PIONEER" / "rekordbox").iterdir()}


def songs(root, *ids):
    lib = rekordbox.read_pdb(root / "PIONEER" / "rekordbox" / "export.pdb", root, "usb")
    return [lib.tracks[i] for i in ids]


@pytest.mark.parametrize("name", ["Test set", "\u0a97\u0ab0\u0aac\u0acb \u0ca8\u0cc3\u0ca4\u0ccd\u0caf", "x" * 100])
def test_add_and_restore(both_formats, name):
    before = databases(both_formats)
    out = usbwrite.add_playlist(both_formats, songs(both_formats, "3", "1", "2"), name)
    assert len(out["written_for"]) == 2
    old, new = usbwrite._read_each(both_formats / "PIONEER" / "rekordbox", both_formats).values()
    assert (old.playlists[-1].path, old.playlists[-1].track_ids) == (name, ["3", "1", "2"])
    assert [t.title for t in new.tracks_of(new.playlists[-1])] == ["Dholida", "Khalasi", "Kesariyo Rang"]
    assert rekordbox.read_usb(both_formats, "usb").warnings == []
    assert set(databases(both_formats)) == set(before)  # nothing left lying around
    usbwrite.restore(both_formats)
    assert databases(both_formats) == before


def test_older_format_only(usb):
    assert usbwrite.add_playlist(usb, songs(usb, "1"), "One")["written_for"] == ["older players (Device Library)"]


def test_many_playlists_and_long_playlists(both_formats):
    """Fills pages, so that new ones have to be started."""
    for n in range(150):
        usbwrite_tracks = songs(both_formats, *"123456")
        data = (both_formats / "PIONEER/rekordbox/export.pdb").read_bytes()
        ids = [int(t.id) for t in usbwrite_tracks]
        (both_formats / "PIONEER/rekordbox/export.pdb").write_bytes(usbwrite.add_to_pdb(data, f"Playlist {n}", ids))
    usb_file = both_formats / "PIONEER/rekordbox/export.pdb"
    usb_file.write_bytes(usbwrite.add_to_pdb(usb_file.read_bytes(), "Long", [1, 2] * 500))
    lib = rekordbox.read_pdb(usb_file, both_formats, "usb")
    names = [f"Playlist {n}" for n in range(150)]
    assert [p.path for p in lib.playlists] == ["Festivals / Garba Night", *names, "Long"]
    assert all(p.track_ids == list("123456") for p in lib.playlists[1:-1])
    assert lib.playlists[-1].track_ids == ["1", "2"] * 500
    assert len(lib.tracks) == 7


@pytest.mark.parametrize("ids,name,message", [
    ("1", "garba new", "already has a playlist"), ("7", "Lost", "missing from the stick"), ("1", " \n ", "Give the"),
    ("", "Empty", "needs 1 to")])
def test_refusals_change_nothing(both_formats, ids, name, message):
    usbwrite.add_playlist(both_formats, songs(both_formats, "1"), "Garba new")
    before = databases(both_formats)
    with pytest.raises(CannotWrite, match=message):
        usbwrite.add_playlist(both_formats, songs(both_formats, *ids), name)
    assert databases(both_formats) == before


def test_refuses_while_rekordbox_is_open(both_formats, monkeypatch):
    monkeypatch.setattr("pyrekordbox.utils.get_rekordbox_pid", lambda *a, **k: 42)
    with pytest.raises(CannotWrite, match="rekordbox is open"):
        usbwrite.add_playlist(both_formats, songs(both_formats, "1"), "x")


def test_refuses_track_from_somewhere_else(both_formats):
    track = songs(both_formats, "1")[0]
    track.path = "C:/Music/other.mp3"
    with pytest.raises(CannotWrite, match="not in the stick's library"):
        usbwrite.add_playlist(both_formats, [track], "x")


def test_refuses_damaged_page(both_formats):
    f = both_formats / "PIONEER/rekordbox/export.pdb"
    data = bytearray(f.read_bytes())
    writer = usbwrite._PdbWriter(bytes(data))
    page = writer.u32(writer._pointer(7) + 12) * 4096
    data[page + 0x1E] ^= 4
    f.write_bytes(data)
    with pytest.raises(CannotWrite, match="does not add up"):
        usbwrite.add_playlist(both_formats, songs(both_formats, "1"), "x")
    assert f.read_bytes() == data


def test_stick_pulled_out_half_way(both_formats, monkeypatch):
    """The second file fails after the first was written: the first has to be undone."""
    before = databases(both_formats)
    real, calls = usbwrite._put, []

    def flaky(source, target):
        calls.append(target.name)
        if len(calls) == 2:
            raise OSError("device not ready")
        real(source, target)

    monkeypatch.setattr(usbwrite, "_put", flaky)
    with pytest.raises(CannotWrite, match="put back as it was"):
        usbwrite.add_playlist(both_formats, songs(both_formats, "1"), "x")
    assert calls[:2] == ["export.pdb", "exportLibrary.db"]
    assert databases(both_formats) == before


def test_restore_asks_when_the_stick_changed(both_formats, tmp_path):
    before = databases(both_formats)
    usbwrite.add_playlist(both_formats, songs(both_formats, "1"), "x")
    f = both_formats / "PIONEER/rekordbox/exportExt.pdb"
    f.write_bytes(b"a player saved something")
    with pytest.raises(CannotWrite, match="has changed since"):
        usbwrite.restore(both_formats)
    usbwrite.restore(both_formats, force=True)
    assert databases(both_formats) == before


def test_restore_refuses_damaged_backup(both_formats):
    out = usbwrite.add_playlist(both_formats, songs(both_formats, "1"), "x")
    after = databases(both_formats)
    (usbwrite.Path(out["backup"]) / "export.pdb").write_bytes(b"broken")
    with pytest.raises(CannotWrite, match="damaged"):
        usbwrite.restore(both_formats)
    assert databases(both_formats) == after


def test_restore_without_backup(both_formats):
    shutil.rmtree(usbwrite.backups_dir(), ignore_errors=True)
    with pytest.raises(CannotWrite, match="no backup"):
        usbwrite.restore(both_formats)
