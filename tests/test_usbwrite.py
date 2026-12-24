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


def names(root):
    return {f: [(p.path, [t.title for t in lib.tracks_of(p)]) for p in lib.playlists]
            for f, lib in usbwrite._read_each(root / "PIONEER" / "rekordbox", root).items()}


def test_change_and_remove(both_formats):
    start = names(both_formats)
    for name in ("One", "Two", "Three"):
        usbwrite.add_playlist(both_formats, songs(both_formats, "1", "2"), name)
    usbwrite.change_playlist(both_formats, "two", songs(both_formats, "5", "1", "4"), "Better")
    for f, lists in names(both_formats).items():  # keeps its place between the others
        assert [n for n, _ in lists] == ["Festivals / Garba Night", "One", "Better", "Three"]
        assert lists[2][1] == ["Nagada Sang Dhol", "Khalasi", "Laal Ghaghra"]
        assert lists[0] == start[f][0]
    for name in ("One", "Better", "Three"):
        usbwrite.remove_playlist(both_formats, name)
    assert names(both_formats) == start
    usbwrite.add_playlist(both_formats, songs(both_formats, "3"), "One")  # the name is free again
    assert rekordbox.read_usb(both_formats, "usb").warnings == []


def test_deleted_rows_look_like_rekordboxs_own(both_formats):
    data = (both_formats / "PIONEER/rekordbox/export.pdb").read_bytes()
    data = usbwrite.edit_pdb(usbwrite.add_to_pdb(data, "Long", [1, 2, 3] * 200), "", None, "Long")
    w = usbwrite._PdbWriter(data)
    for table, left in ((7, 2), (8, 7)):
        present = 0
        for b in range(4096, len(data), 4096):
            if w.u32(b + 8) != table or not w.u32(b + 4):
                continue
            packed = int.from_bytes(data[b + 0x18:b + 0x1B], "little")
            count, groups = packed & 0x1FFF, ((packed & 0x1FFF) + 15) // 16
            here = sum(bin(w.u16(b + 4096 - g * 0x24 - 4)).count("1") for g in range(groups))
            assert packed >> 13 == here and data[b + 0x1B] == (0x34 if here < count else 0x24)
            assert 0x28 + w.u16(b + 0x1E) + w.u16(b + 0x1C) + 2 * count + 4 * groups == 4096
            present += here
        assert present == left


def test_the_users_own_playlists_are_left_alone(both_formats):
    usbwrite.add_playlist(both_formats, songs(both_formats, "1"), "Mine")
    before = databases(both_formats)
    for work in (lambda: usbwrite.remove_playlist(both_formats, "Festivals / Garba Night"),
                 lambda: usbwrite.change_playlist(both_formats, "Festivals / Garba Night", songs(both_formats, "1"))):
        with pytest.raises(CannotWrite, match="was not made with this tool"):
            work()
    with pytest.raises(CannotWrite, match="no playlist called"):
        usbwrite.remove_playlist(both_formats, "Nope")
    with pytest.raises(CannotWrite, match="already has a playlist"):
        usbwrite.add_playlist(both_formats, songs(both_formats, "2"), "mine")
    assert databases(both_formats) == before
