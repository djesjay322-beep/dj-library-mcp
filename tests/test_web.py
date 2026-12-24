"""The online version: an assistant on one side, the phone with the stick on the other."""

import json
import os
import re

import anyio
import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from dj_library_mcp import server, usbwrite, web
from dj_library_mcp.store import Store

KEY = "k" * 43


class Online:
    def __init__(self, app):
        self.app = app

    def _run(self, work):
        async def go():
            async with self.app.router.lifespan_context(self.app):
                transport = httpx2.ASGITransport(app=self.app)
                async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http:
                    return await work(http)

        # The MCP part can only be started once per app, so every run gets a new one over the same data.
        self.app = self.remake()
        return anyio.run(go)

    def http(self, method, path, key=KEY, **kw):
        return self._run(lambda c: c.request(method, f"/{key}/{path}", **kw))

    def send(self, stick, files, what="update", **fields):
        return self.http("POST", what, data={"stick": stick, **fields}, files={n: (n, b) for n, b in files.items()})

    def call(self, name, /, **args):
        async def work(http):
            async with Client(streamable_http_client(f"http://test/{KEY}/mcp", http_client=http)) as client:
                return await client.call_tool(name, args)

        r = self._run(work)
        text = "".join(getattr(c, "text", "") for c in r.content)
        if r.is_error:
            raise RuntimeError(text)
        out = r.structured_content
        return out["result"] if out and set(out) == {"result"} else out or json.loads(text)


@pytest.fixture
def online(tmp_path, monkeypatch):
    for name in ("DJ_LIBRARY_KEY", "DJ_LIBRARY_STICKS", "DJ_LIBRARY_NO_MUSIC"):
        monkeypatch.setenv(name, "")  # so that prepare()'s changes are undone after the test
    monkeypatch.setenv("DJ_LIBRARY_PATHS", str(tmp_path))
    web.prepare(tmp_path / "data")
    monkeypatch.setattr(server, "store", Store())
    o = Online(None)
    o.remake = lambda: web.make_app(tmp_path / "data", KEY, "https://dj.example")
    return o


def on_stick(root):
    return {p.name: p.read_bytes() for p in (root / "PIONEER" / "rekordbox").iterdir()}


def write(root, online, job):
    for f in job["files"]:
        data = online.http("GET", f"file/{job['id']}/{f['name']}").content
        (root / "PIONEER" / "rekordbox" / f["name"]).write_bytes(data)


def playlists(root):
    return {f: [(p.path, [t.title for t in lib.tracks_of(p)]) for p in lib.playlists]
            for f, lib in usbwrite._read_each(root / "PIONEER" / "rekordbox", root).items()}


def make_playlist(online, name="Tonight", count=3):
    refs = [t["ref"] for t in online.call("search_tracks", bpm_min=100, sort="title")["tracks"][:count]]
    return online.call("add_playlist_to_usb", source="usb-my-stick", refs=refs, name=name)


def test_whole_trip(online, both_formats):
    before, old = on_stick(both_formats), playlists(both_formats)
    assert online.call("list_libraries")["libraries"] == []
    first = online.send("My Stick!", before).json()
    assert (first["stick"], first["songs"], first["job"]) == ("my-stick", 7, None)

    made = make_playlist(online)
    assert made["open_this"] == f"https://dj.example/{KEY}/" and made["on_the_stick"] is False
    assert online.call("stick_page")["waiting"][0]["name"] == "Tonight"
    out = online.send("my-stick", before).json()
    assert {f["name"] for f in out["job"]["files"]} == {"export.pdb", "exportLibrary.db"}
    assert on_stick(both_formats) == before
    write(both_formats, online, out["job"])
    after = playlists(both_formats)
    assert all(after[f] == [*old[f], ("Tonight", made["songs"])] for f in old)

    assert online.http("POST", f"done/{out['job']['id']}").json()["playlists"] == ["Tonight"]
    assert online.call("stick_page")["waiting"] == []
    assert online.call("get_playlist", playlist="Tonight")["total"] == 3

    back = online.send("my-stick", on_stick(both_formats), "undo").json()
    write(both_formats, online, back["job"])
    assert on_stick(both_formats) == before


def test_files_put_back_by_hand(online, both_formats):
    """Without folder access nobody reports back, so sending the files again is the check."""
    online.send("my-stick", on_stick(both_formats))
    make_playlist(online)
    job = online.send("my-stick", on_stick(both_formats)).json()["job"]
    again = online.send("my-stick", on_stick(both_formats)).json()  # forgot to save them: still waiting
    assert again["arrived"] == [] and again["job"]
    write(both_formats, online, job)
    out = online.send("my-stick", on_stick(both_formats)).json()
    assert (out["arrived"], out["job"]) == (["Tonight"], None)
    assert online.http("GET", "state").json()["waiting"] == []


def test_only_one_file_saved_by_hand(online, both_formats):
    online.send("my-stick", on_stick(both_formats))
    make_playlist(online)
    job = online.send("my-stick", on_stick(both_formats)).json()["job"]
    write(both_formats, online, {**job, "files": job["files"][:1]})
    out = online.send("my-stick", on_stick(both_formats)).json()
    assert out["arrived"] == [] and "already has a playlist" in out["problems"][0]["problem"]


def test_several_playlists_and_changes_in_between(online, both_formats):
    """rekordbox changes the stick after the assistant made its playlists: those changes have to survive."""
    online.send("my-stick", on_stick(both_formats))
    for name in ("One", "Two"):
        make_playlist(online, name)
    f = both_formats / "PIONEER" / "rekordbox"
    f.joinpath("export.pdb").write_bytes(usbwrite.add_to_pdb(f.joinpath("export.pdb").read_bytes(), "New", [1]))
    usbwrite.add_to_onelibrary(f / "exportLibrary.db", "New", [101])
    out = online.send("my-stick", on_stick(both_formats)).json()
    write(both_formats, online, out["job"])
    assert all([n for n, _ in p] == ["Festivals / Garba Night", "New", "One", "Two"]
               for p in playlists(both_formats).values())


def test_remove_waiting(online, both_formats):
    online.send("my-stick", on_stick(both_formats))
    make_playlist(online)
    with pytest.raises(RuntimeError, match="already waiting"):
        make_playlist(online, "tonight")
    assert online.call("remove_waiting_playlist", source="usb-my-stick", name="tonight")["still_waiting"] == []
    assert online.send("my-stick", on_stick(both_formats)).json()["job"] is None


def test_planning_without_the_music(online, both_formats):
    online.send("my-stick", on_stick(both_formats))
    rows = {f"/contents/{n}.wav": [float(n), 120.0, "8A"] for n in range(1, 7)}
    r = online.http("POST", "measurements", files={"measurements": ("m.json", json.dumps(rows).encode())})
    assert r.json() == {"measurements": 6}
    plan = online.call("build_set", minutes=15, gig="garba")
    assert plan["songs"] == 6 and plan["files_missing"] == 0
    assert max(t["energy"] for t in plan["set"] if "energy" in t) >= 5
    assert "missing_files" not in online.call("pregig_check", source="usb-my-stick")["checks"]


@pytest.mark.parametrize("files,fields,message", [
    ({}, {}, "No rekordbox library"), ({"export.pdb": b"x" * 5000}, {}, "could not be read"),
    ({"passwords.txt": b"x"}, {}, "No rekordbox library")])
def test_bad_uploads(online, files, fields, message):
    files = files or {"nothing": b"x"}
    r = online.send("my-stick", files, **fields)
    assert r.status_code == 400 and message in r.json()["error"]
    assert online.http("GET", "state").json()["sticks"] == []


def test_wrong_stick_or_missing_format(online, both_formats):
    files = on_stick(both_formats)
    online.send("my-stick", files)
    r = online.send("my-stick", {"export.pdb": files["export.pdb"]})
    assert "exportLibrary.db is missing" in r.json()["error"]
    other = {"export.pdb": files["export.pdb"].replace(b"/Contents/", b"/Elsewher/")}
    online.send("second", {"export.pdb": files["export.pdb"]})
    assert "does not look like" in online.send("second", other).json()["error"]
    assert online.send("second", other, replace="1").status_code == 200
    assert "name with letters" in online.send("..", files).json()["error"]


def test_undo_refuses_when_the_stick_changed(online, both_formats):
    online.send("my-stick", on_stick(both_formats))
    r = online.send("my-stick", on_stick(both_formats), "undo")
    assert r.status_code == 400 and "has changed" in r.json()["error"]


@pytest.mark.parametrize("method,path", [
    ("GET", ""), ("GET", "state"), ("POST", "update"), ("POST", "undo"), ("POST", "done/x"), ("GET", "file/x/y"),
    ("POST", "mcp"), ("POST", "measurements")])
def test_nothing_without_the_key(online, method, path):
    assert online.http(method, path, key="wrong").status_code == 404


def test_file_paths_stay_inside(online, both_formats):
    online.send("my-stick", on_stick(both_formats))
    make_playlist(online)
    job = online.send("my-stick", on_stick(both_formats)).json()["job"]["id"]
    for path in (f"file/{job}/job.json", "file/..%2F..%2Fdata/waiting.json", f"file/{job}/..%5Cjob.json", "file/../x"):
        assert online.http("GET", path).status_code in (400, 404)


def test_page_and_tools(online):
    r = online.http("GET", "")
    nonce = re.search(r"script-src 'nonce-([^']+)'", r.headers["content-security-policy"]).group(1)
    assert r.text.count(f'nonce="{nonce}"') == 2 and "__NONCE__" not in r.text
    assert r.headers["referrer-policy"] == "no-referrer" and r.headers["cache-control"] == "no-store"

    async def tools(http):
        async with Client(streamable_http_client(f"http://test/{KEY}/mcp", http_client=http)) as client:
            return {t.name for t in (await client.list_tools()).tools}

    assert online._run(tools) == {*web.READ_TOOLS, "add_playlist_to_usb", "remove_waiting_playlist", "stick_page"}


def test_key(tmp_path, monkeypatch):
    for name in ("DJ_LIBRARY_KEY", "DJ_LIBRARY_STICKS", "DJ_LIBRARY_NO_MUSIC", "DJ_LIBRARY_PATHS"):
        monkeypatch.setenv(name, "")
    key = web.prepare(tmp_path / "d")
    assert len(key) == 43 and web.prepare(tmp_path / "d") == key
    assert os.environ["DJ_LIBRARY_DISCOVER"] == "0" and "DJ_LIBRARY_PATHS" not in os.environ
    with pytest.raises(ValueError, match="32"):
        web.make_app(tmp_path / "d", "short")


def test_assistant_in_its_own_computer(both_formats, tmp_path, monkeypatch):
    """The normal server over a folder with only the stick's library files, no music."""
    import shutil
    shutil.rmtree(both_formats / "Contents")
    monkeypatch.setattr("pyrekordbox.utils.get_rekordbox_pid", lambda *a, **k: 0)
    tracks = list(usbwrite._read_each(both_formats / "PIONEER" / "rekordbox", both_formats)["export.pdb"]
                  .tracks.values())[:2]
    with pytest.raises(usbwrite.CannotWrite, match="missing from the stick"):
        usbwrite.add_playlist(both_formats, tracks, "x")
    monkeypatch.setenv("DJ_LIBRARY_NO_MUSIC", "1")
    assert usbwrite.add_playlist(both_formats, tracks, "x")["tracks"] == 2


def test_save_measurements(tmp_path, monkeypatch, usb):
    monkeypatch.setenv("DJ_LIBRARY_PATHS", str(usb))
    s = Store()
    s.measure(list(s.libraries()[0].tracks.values()), 60)
    assert s.save_measurements(tmp_path / "m.json") == 6
    assert "/contents/1.wav" in json.loads((tmp_path / "m.json").read_text("utf-8"))
