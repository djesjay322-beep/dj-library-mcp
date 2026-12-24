"""Talks to the server the way an assistant does."""

import hashlib
import json

import anyio
import pytest
from mcp import Client

from dj_library_mcp import export, server
from dj_library_mcp.store import Store


@pytest.fixture
def call(monkeypatch, usb):
    monkeypatch.setenv("DJ_LIBRARY_PATHS", str(usb))
    monkeypatch.setattr(server, "store", Store())

    def run(name, /, **args):
        async def go():
            async with Client(server.mcp) as client:
                return await client.call_tool(name, args)

        result = anyio.run(go)
        content = "".join(getattr(c, "text", "") for c in result.content)
        if result.is_error:
            raise RuntimeError(content)
        out = result.structured_content
        return out["result"] if out and set(out) == {"result"} else out or json.loads(content)

    return run


def fingerprint(root):
    return {str(p): (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
            for p in root.rglob("*") if p.is_file()}


def test_tools_are_safe():
    async def go():
        async with Client(server.mcp) as client:
            return (await client.list_tools()).tools

    tools = anyio.run(go)
    assert len(tools) >= 16
    for t in tools:
        assert t.description
        assert t.annotations.destructive_hint is (t.name.endswith("_usb_playlist") or t.name == "restore_usb_backup")
        writes = t.name.startswith("export_") or "usb" in t.name or t.name == "get_free_songs"
        assert t.annotations.read_only_hint is (not writes)


def test_everyday_use_changes_nothing(call, usb, tmp_path):
    before = fingerprint(usb)
    assert call("list_libraries")["libraries"][0]["tracks"] == 7
    assert call("list_playlists")[0]["playlist"] == "Festivals / Garba Night"
    assert call("get_playlist", playlist="garba night")["total"] == 7
    assert call("search_tracks", query="kesaria rang")["tracks"][0]["title"] == "Kesariyo Rang"
    assert call("search_tracks", key="8A", bpm_min=125)["total"] == 2
    checked = call("check_songs", songs=[{"title": "Khalaasi"}, {"title": "Gotilo", "artist": "Aditya Gadhvi"}])
    assert checked["counts"] == {"owned": 1, "check": 0, "missing": 1}
    ready = call("gig_readiness", gig="garba", hours=1)
    assert (ready["different_songs"], ready["files_missing"], ready["songs_short"]) == (7, 1, 18)
    assert call("pregig_check", source="usb-1")["checks"]["missing_files"]["count"] == 1
    assert call("find_duplicates")["duplicate_groups"] == 0
    assert call("library_stats")["tracks"] == 7

    plan = call("build_set", minutes=15, gig="garba", shape="build")
    assert (plan["songs"], plan["energy_not_measured"], plan["files_missing"]) == (6, 0, 1)
    refs = [t["ref"] for t in plan["set"]]
    assert call("find_mix_partners", ref=refs[0])["next"]
    assert "note" in call("mix_points", refs=refs[:1])[0]

    for fmt in ("m3u8", "rekordbox_xml", "serato_crate", "csv"):
        assert call("export_playlist", refs=refs, name="My set", format=fmt)["tracks"] == 6
    again = call("export_playlist", refs=refs, name="My set")["saved"]
    assert again.endswith("My set (2).m3u8")
    assert len(list((tmp_path / "out").iterdir())) == 5
    assert fingerprint(usb) == before


def test_playlist_on_a_stick(call, both_formats, monkeypatch):
    monkeypatch.setattr("pyrekordbox.utils.get_rekordbox_pid", lambda *a, **k: 0)
    before = fingerprint(both_formats / "Contents")
    refs = [t["ref"] for t in call("build_set", minutes=10, gig="garba", minutes_per_song=2.5)["set"]]
    assert call("add_playlist_to_usb", source="usb-1", refs=refs, name="Tonight")["tracks"] == 4
    assert [t["ref"] for t in call("get_playlist", playlist="Tonight")["tracks"]] == refs
    call("change_usb_playlist", source="usb-1", name="tonight", refs=refs[:2], new_name="Later")
    assert [t["ref"] for t in call("get_playlist", playlist="Later")["tracks"]] == refs[:2]
    call("remove_usb_playlist", source="usb-1", name="Later")
    assert len(call("list_playlists")) == 1
    for what in ("put_back_playlist", "put_back_playlist", "removed_playlist"):
        assert what in call("undo_usb_playlist", source="usb-1")
    assert len(call("list_playlists")) == 1
    assert fingerprint(both_formats / "Contents") == before


def test_sets_only_use_songs_every_player_shows(call, both_formats, monkeypatch):
    from pyrekordbox.onelibrary.database import BLOB
    from pyrekordbox.utils import deobfuscate
    from sqlcipher3 import dbapi2 as sqlcipher

    monkeypatch.setattr("pyrekordbox.utils.get_rekordbox_pid", lambda *a, **k: 0)
    con = sqlcipher.connect(str(both_formats / "PIONEER/rekordbox/exportLibrary.db"))
    con.execute(f"PRAGMA key='{deobfuscate(BLOB)}'")
    con.execute("DELETE FROM content WHERE content_id=103")
    con.commit()
    con.close()
    assert call("search_tracks", query="Dholida")["tracks"][0]["only_on"] == "older players"
    plan = call("build_set", minutes=15, gig="garba")
    assert (plan["songs"], plan["left_out_because_only_some_players_show_them"]) == (5, 1)
    refs = [t["ref"] for t in plan["set"]]
    assert call("add_playlist_to_usb", source="usb-1", refs=refs, name="All players")["tracks"] == 5


def test_buy_list(call, tmp_path):
    out = call("export_buy_list", songs=[{"title": "Khalasi"}, {"title": "=cmd()", "artist": "X"}])
    assert (out["songs"], out["left_out_already_owned"]) == (1, ["Khalasi"])
    assert "'=cmd()" in next((tmp_path / "out").iterdir()).read_text("utf-8-sig")


def test_new_downloads(call, tmp_path, song):
    song(tmp_path / "dl" / "Aditya Gadhvi - Khalasi.wav", 118, 60)
    song(tmp_path / "dl" / "Someone - Brand New Tune.wav", 126, 60)
    rows = {r["title"]: r for r in call("check_new_files", folder=str(tmp_path / "dl"))["files"]}
    assert rows["Khalasi"]["status"] != "new"
    assert rows["Brand New Tune"]["status"] == "new"
    assert rows["Brand New Tune"]["bpm"] == pytest.approx(126, abs=1)


@pytest.mark.parametrize("name,args,message", [
    ("get_playlist", {"playlist": "nope"}, "No playlist called"),
    ("list_playlists", {"sources": ["nope"]}, "Available: usb-1"),
    ("mix_points", {"refs": ["usb-1:999"]}, "No track with ref"),
    ("search_tracks", {"key": "Z"}, "not a key"),
    ("add_library", {"path": "/does/not/exist"}, "Nothing readable"),
    ("add_library", {"path": "\\\\server\\share"}, "Network paths"),
    ("check_new_files", {"folder": "//server/share"}, "Network paths"),
    ("export_playlist", {"refs": [], "name": "x"}, "at least one"),
])
def test_clear_errors(call, name, args, message):
    with pytest.raises(RuntimeError, match=message):
        call(name, **args)


def test_never_writes_into_a_dj_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("DJ_LIBRARY_OUTPUT", str(tmp_path / "PIONEER" / "x"))
    with pytest.raises(PermissionError):
        export.save("a", ".csv", "x")


@pytest.mark.parametrize("name", ["../../evil", "C:\\Windows\\x", "con", "...", "a/b"])
def test_file_names_stay_in_the_output_folder(tmp_path, name):
    assert export.save(name, ".csv", "x").parent == (tmp_path / "out").resolve()


def test_broken_library_does_not_hide_others(call, usb, tmp_path, monkeypatch):
    bad = tmp_path / "bad" / "PIONEER" / "rekordbox"
    bad.mkdir(parents=True)
    (bad / "export.pdb").write_bytes(b"\0" * 100)
    import os
    monkeypatch.setenv("DJ_LIBRARY_PATHS", f"{tmp_path / 'bad'}{os.pathsep}{usb}")
    out = call("list_libraries")
    assert [lib["source"] for lib in out["libraries"]] == ["usb-2"]
    assert "usb-1" in out["could_not_read"]
