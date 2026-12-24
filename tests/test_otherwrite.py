"""Playlists for Serato, Traktor and Engine DJ."""

import sqlite3
from pathlib import Path

import pytest

from dj_library_mcp import otherwrite, server, usbwrite
from dj_library_mcp.readers import engine as engine_reader
from dj_library_mcp.readers import serato as serato_reader
from dj_library_mcp.readers import traktor as traktor_reader
from dj_library_mcp.store import Store
from dj_library_mcp.usbwrite import CannotWrite


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(otherwrite, "_check_closed", lambda app: None)
    monkeypatch.setattr(otherwrite, "playable", lambda t: True)
    monkeypatch.setattr("pyrekordbox.utils.get_rekordbox_pid", lambda *a, **k: 0)


REAL_TRIGGERS = """
DROP TABLE Playlist; DROP TABLE PlaylistEntity;
CREATE TABLE Information(id INTEGER PRIMARY KEY, uuid TEXT);
INSERT INTO Information VALUES(1,'abc');
CREATE TABLE Playlist(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, parentListId INTEGER, isPersisted BOOLEAN,
 nextListId INTEGER, lastEditTime DATETIME, isExplicitlyExported BOOLEAN, UNIQUE(title, parentListId),
 UNIQUE(parentListId, nextListId));
CREATE TABLE PlaylistEntity(id INTEGER PRIMARY KEY AUTOINCREMENT, listId INTEGER, trackId INTEGER, databaseUuid TEXT,
 nextEntityId INTEGER, membershipReference INTEGER);
CREATE TRIGGER a BEFORE INSERT ON Playlist BEGIN UPDATE Playlist SET nextListId=-(1+nextListId)
 WHERE nextListId=NEW.nextListId AND parentListId=NEW.parentListId; END;
CREATE TRIGGER b AFTER INSERT ON Playlist BEGIN UPDATE Playlist SET nextListId=NEW.id
 WHERE nextListId=-(1+NEW.nextListId) AND parentListId=NEW.parentListId; END;
INSERT INTO Playlist VALUES(1,'Gigs',0,1,0,'',1);
INSERT INTO PlaylistEntity VALUES(1,1,2,'abc',0,0);"""


@pytest.fixture(params=["serato", "traktor", "engine", "engine with triggers"])
def library(request):
    where = request.getfixturevalue(request.param.split()[0])
    if "triggers" in request.param:
        con = sqlite3.connect(where / "Database2" / "m.db")
        con.executescript(REAL_TRIGGERS)
        con.close()
    read = {"serato": serato_reader, "traktor": traktor_reader, "engine": engine_reader}[request.param.split()[0]].read
    return where, lambda: read(where, "x")


def content(where):
    return {p: p.read_bytes() for p in (where.rglob("*") if where.is_dir() else [where]) if p.is_file()}


def test_add_twice_and_undo(library):
    where, read = library
    start, before = content(where), read()
    songs = list(before.tracks.values())[:2]
    otherwrite.add_playlist(before, songs[::-1], "Friday & Co")
    otherwrite.add_playlist(read(), songs, "Second one")
    after = read()
    mine = {p.path: [t.title for t in after.tracks_of(p)] for p in after.playlists}
    assert mine["Friday & Co"] == [t.title for t in songs[::-1]] and mine["Second one"] == [t.title for t in songs]
    assert len(after.playlists) == len(before.playlists) + 2 and after.tracks == before.tracks
    with pytest.raises(CannotWrite, match="already"):
        otherwrite.add_playlist(after, songs, "second ONE")
    otherwrite.undo(after)
    otherwrite.undo(after)
    assert content(where) == start
    with pytest.raises(CannotWrite, match="nothing to undo"):
        otherwrite.undo(after)


def test_unknown_engine_version(engine):
    con = sqlite3.connect(engine / "Database2" / "m.db")
    con.execute("ALTER TABLE Playlist ADD COLUMN somethingNew")
    con.commit()
    con.close()
    start, lib = content(engine), engine_reader.read(engine, "x")
    with pytest.raises(CannotWrite, match="does not know yet"):
        otherwrite.add_playlist(lib, list(lib.tracks.values())[:1], "New")
    assert content(engine) == start


def test_changed_in_the_app_since(traktor):
    lib = traktor_reader.read(traktor, "x")
    otherwrite.add_playlist(lib, list(lib.tracks.values())[:1], "New")
    traktor.write_bytes(traktor.read_bytes() + b"<!-- -->")
    with pytest.raises(CannotWrite, match="has changed since"):
        otherwrite.undo(lib)


def test_same_tool_for_every_app(serato, monkeypatch):
    monkeypatch.setenv("DJ_LIBRARY_PATHS", str(serato.parent))
    monkeypatch.setattr(server, "store", Store())
    source = server.store.libraries()[0].source
    ref = next(iter(server.store.libraries()[0].tracks.values())).ref
    out = server.TOOLS["add_playlist_to_usb"][0](source, [ref], "Tonight")
    assert out["tracks"] == 1 and (Path(serato) / "Subcrates" / "Tonight.crate").exists()
    server.TOOLS["undo_usb_playlist"][0](source)
    assert not (Path(serato) / "Subcrates" / "Tonight.crate").exists()


def test_recheck_after_a_rekordbox_export(both_formats):
    folder = both_formats / "PIONEER" / "rekordbox"
    songs = list(usbwrite._read_each(folder, both_formats)["export.pdb"].tracks.values())[:3]
    usbwrite.add_playlist(both_formats, songs, "One")
    usbwrite.add_playlist(both_formats, songs, "Two")
    usbwrite.change_playlist(both_formats, "Two", songs[:2], "Better")
    assert usbwrite.recheck(both_formats) == {"One": "complete", "Better": "complete"}
    data = (folder / "export.pdb").read_bytes()
    (folder / "export.pdb").write_bytes(usbwrite.edit_pdb(data, "", None, "One"))
    assert usbwrite.recheck(both_formats) == {
        "One": "not the same on older and newer players, or changed since", "Better": "complete"}
