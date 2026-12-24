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

    def send(self, files, what="update", **fields):
        return self.http("POST", what, data=fields, files={n: (n, b) for n, b in files.items()})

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


def refs(online, *titles):
    found = {t["title"]: t["ref"] for t in online.call("search_tracks", bpm_min=100)["tracks"]}
    return [found[t] for t in titles]


def make_playlist(online, name="Tonight", *titles):
    chosen = refs(online, *(titles or ("Dholida", "Khalasi", "Chogada")))
    return online.call("add_playlist_to_usb", source="usb-my-stick", refs=chosen, name=name)


def save_all(root, online):
    """What the page does when it can write to the stick itself."""
    out = online.send(on_stick(root)).json()
    assert not out["problems"]
    write(root, online, out["job"])
    online.http("POST", f"done/{out['job']['id']}")
    return out


def waiting(online):
    return [(i["change"], i["playlist"]) for i in online.call("list_libraries")["waiting_to_be_saved"]]


def test_whole_trip(online, both_formats):
    before, old = on_stick(both_formats), playlists(both_formats)
    empty = online.call("list_libraries")
    assert empty["libraries"] == [] and "Load my songs" in empty["tell_the_user"]
    first = online.send(before, label="My Stick!").json()
    assert (first["label"], first["songs"], first["job"]) == ("My Stick", 7, None)
    assert online.call("list_libraries")["libraries"][0]["songs_loaded"] == "just now"

    made = make_playlist(online)
    assert made["open_this"] == f"https://dj.example/{KEY}/" and made["on_the_pendrive"] is False
    assert waiting(online) == [("add", "Tonight")]
    out = online.send(before).json()
    assert {f["name"] for f in out["job"]["files"]} == {"export.pdb", "exportLibrary.db"}
    assert on_stick(both_formats) == before
    write(both_formats, online, out["job"])
    assert playlists(both_formats) == {f: [*old[f], ("Tonight", made["songs"])] for f in old}

    assert online.http("POST", f"done/{out['job']['id']}").json()["waiting"] == []
    assert online.call("list_libraries")["libraries"][0]["made_here"] == ["Tonight"]
    back = online.send(on_stick(both_formats), "undo").json()
    write(both_formats, online, back["job"])
    assert on_stick(both_formats) == before
    online.http("POST", f"done/{back['job']['id']}")
    assert online.call("list_libraries")["libraries"][0]["made_here"] == []


def test_saved_changes_and_removals(online, both_formats):
    old = playlists(both_formats)
    online.send(on_stick(both_formats), label="my stick")
    for name in ("One", "Two", "Three"):
        make_playlist(online, name)
    save_all(both_formats, online)
    online.call("change_usb_playlist", source="usb-my-stick", name="two", refs=refs(online, "Chogada"),
                new_name="Better")
    online.call("remove_usb_playlist", source="usb-my-stick", name="One")
    assert waiting(online) == [("change", "Better"), ("remove", "One")]
    save_all(both_formats, online)
    for f, lists in playlists(both_formats).items():
        assert lists == [*old[f], ("Better", ["Chogada"]), ("Three", ["Dholida", "Khalasi", "Chogada"])]
    # a player saves its history: undo is not possible any more, removing still is
    online.call("remove_usb_playlist", source="usb-my-stick", name="Better")
    online.call("remove_usb_playlist", source="usb-my-stick", name="Three")
    save_all(both_formats, online)
    assert playlists(both_formats) == old


def test_waiting_changes_are_combined(online, both_formats):
    online.send(on_stick(both_formats), label="my stick")
    make_playlist(online, "One")
    with pytest.raises(RuntimeError, match="already waiting"):
        make_playlist(online, "one")
    out = online.call("change_usb_playlist", source="usb-my-stick", name="One", refs=refs(online, "Chogada"),
                      new_name="Uno")
    assert out["change"] == "new playlist" and waiting(online) == [("add", "Uno")]
    assert online.call("list_libraries")["waiting_to_be_saved"][0]["songs"][0]["ref"] == refs(online, "Chogada")[0]
    assert "never on the pendrive" in online.call("remove_usb_playlist", source="usb-my-stick",
                                                  name="uno")["tell_the_user"]
    assert waiting(online) == []
    make_playlist(online, "Two")
    save_all(both_formats, online)
    online.call("remove_usb_playlist", source="usb-my-stick", name="Two")
    make_playlist(online, "two", "Khalasi")  # removed and made again: one change
    assert waiting(online) == [("change", "two")]
    save_all(both_formats, online)
    assert all(p[-1] == ("two", ["Khalasi"]) for p in playlists(both_formats).values())
    make_playlist(online, "Three")
    change = online.http("GET", "state").json()["waiting"][0]["id"]
    assert online.http("POST", f"cancel/{change}").json()["waiting"] == []


def test_changed_while_saving(online, both_formats):
    """The assistant changes the playlist after the phone fetched the files and before it reported back."""
    online.send(on_stick(both_formats), label="my stick")
    make_playlist(online)
    out = online.send(on_stick(both_formats)).json()
    online.call("change_usb_playlist", source="usb-my-stick", name="Tonight", refs=refs(online, "Laal Ghaghra"))
    write(both_formats, online, out["job"])
    online.http("POST", f"done/{out['job']['id']}")
    assert waiting(online) == [("add", "Tonight")]
    save_all(both_formats, online)
    assert all(p[-1] == ("Tonight", ["Laal Ghaghra"]) for p in playlists(both_formats).values())


def test_the_users_own_playlists_are_left_alone(online, both_formats):
    online.send(on_stick(both_formats), label="my stick")
    own = {"source": "usb-my-stick", "name": "Festivals / Garba Night"}
    with pytest.raises(RuntimeError, match="made in rekordbox"):
        online.call("remove_usb_playlist", **own)
    with pytest.raises(RuntimeError, match="made in rekordbox"):
        online.call("change_usb_playlist", refs=refs(online, "Dholida"), **own)
    with pytest.raises(RuntimeError, match="no playlist called"):
        online.call("remove_usb_playlist", source="usb-my-stick", name="Nope")


def test_files_put_back_by_hand(online, both_formats):
    """Without folder access nobody reports back, so sending the files again is the check."""
    online.send(on_stick(both_formats), label="my stick")
    make_playlist(online)
    job = online.send(on_stick(both_formats)).json()["job"]
    again = online.send(on_stick(both_formats)).json()  # forgot to save them: still waiting
    assert again["saved"] == [] and again["job"]
    write(both_formats, online, job)
    out = online.send(on_stick(both_formats)).json()
    assert ([i["name"] for i in out["saved"]], out["job"]) == (["Tonight"], None)
    assert waiting(online) == []
    assert online.call("list_libraries")["libraries"][0]["made_here"] == ["Tonight"]


@pytest.mark.parametrize("change", ["add", "change", "remove"])
def test_heals_when_only_one_file_was_saved(online, both_formats, change):
    online.send(on_stick(both_formats), label="my stick")
    make_playlist(online)
    if change != "add":
        save_all(both_formats, online)
    if change == "change":
        online.call("change_usb_playlist", source="usb-my-stick", name="Tonight", refs=refs(online, "Chogada"),
                    new_name="Later")
    if change == "remove":
        online.call("remove_usb_playlist", source="usb-my-stick", name="Tonight")
    job = online.send(on_stick(both_formats)).json()["job"]
    write(both_formats, online, {**job, "files": job["files"][:1]})
    out = online.send(on_stick(both_formats)).json()
    assert out["problems"] == [] and len(out["job"]["files"]) == 1
    write(both_formats, online, out["job"])
    assert online.send(on_stick(both_formats)).json()["saved"][0]["kind"] == change
    a, b = playlists(both_formats).values()
    assert a == b


def test_changes_in_rekordbox_survive(online, both_formats):
    online.send(on_stick(both_formats), label="my stick")
    for name in ("One", "Two"):
        make_playlist(online, name)
    f = both_formats / "PIONEER" / "rekordbox"
    f.joinpath("export.pdb").write_bytes(usbwrite.add_to_pdb(f.joinpath("export.pdb").read_bytes(), "New", [1]))
    usbwrite.add_to_onelibrary(f / "exportLibrary.db", "New", [101])
    save_all(both_formats, online)
    assert all([n for n, _ in p] == ["Festivals / Garba Night", "New", "One", "Two"]
               for p in playlists(both_formats).values())


def test_several_sticks_are_recognised(online, both_formats):
    files = on_stick(both_formats)
    other = {"export.pdb": files["export.pdb"].replace(b".wav", b".mp3")}
    assert online.send(files, label="Red").json()["label"] == "Red"
    assert online.send(other).json()["label"] == "My pendrive"
    assert online.send(files, label="ignored").json()["label"] == "Red"
    assert online.send(other).json()["label"] == "My pendrive"
    assert online.send(files, new="1").json()["stick"] == "my-pendrive-2"
    chosen = [t["ref"] for t in online.call("search_tracks", sources=["usb-red"], query="Dholida")["tracks"]]
    with pytest.raises(RuntimeError, match="same pendrive"):
        online.call("add_playlist_to_usb", source="usb-my-pendrive", refs=chosen, name="x")
    online.call("add_playlist_to_usb", source="usb-red", refs=chosen, name="x")
    assert online.send(other).json()["elsewhere"] == [{"label": "Red", "name": "x"}]


def test_old_song_list_is_mentioned(online, both_formats, tmp_path):
    online.send(on_stick(both_formats), label="my stick")
    assert "note" not in online.call("list_libraries")["libraries"][0]
    f = tmp_path / "data/sticks/my-stick/about.json"
    f.write_text(json.dumps({**json.loads(f.read_text("utf-8")), "loaded": 1e9}), "utf-8")
    row = online.call("list_libraries")["libraries"][0]
    assert "days ago" in row["songs_loaded"] and "out of date" in row["note"]


def test_planning_without_the_music(online, both_formats):
    online.send(on_stick(both_formats), label="my stick")
    rows = {f"/contents/{n}.wav": [float(n), 120.0, "8A"] for n in range(1, 7)}
    r = online.http("POST", "measurements", files={"measurements": ("m.json", json.dumps(rows).encode())})
    assert r.json() == {"measurements": 6}
    plan = online.call("build_set", minutes=15, gig="garba")
    assert plan["songs"] == 6 and plan["files_missing"] == 0
    assert max(t["energy"] for t in plan["set"] if "energy" in t) >= 5
    assert "missing_files" not in online.call("pregig_check", source="usb-my-stick")["checks"]


@pytest.mark.parametrize("files,message", [
    ({"nothing": b"x"}, "No rekordbox songs"), ({"export.pdb": b"x" * 5000}, "could not be read"),
    ({"passwords.txt": b"x"}, "No rekordbox songs")])
def test_bad_uploads(online, files, message):
    r = online.send(files)
    assert r.status_code == 400 and message in r.json()["error"]
    assert online.http("GET", "state").json()["sticks"] == []


def test_missing_file_and_impossible_undo(online, both_formats):
    files = on_stick(both_formats)
    online.send(files)
    assert "One file is missing" in online.send({"export.pdb": files["export.pdb"]}).json()["error"]
    r = online.send(files, "undo")
    assert r.status_code == 400 and "has changed" in r.json()["error"]


@pytest.mark.parametrize("method,path", [
    ("GET", ""), ("GET", "state"), ("POST", "update"), ("POST", "undo"), ("POST", "done/x"), ("GET", "file/x/y"),
    ("POST", "mcp"), ("POST", "measurements"), ("POST", "cancel/x")])
def test_nothing_without_the_key(online, method, path):
    assert online.http(method, path, key="wrong").status_code == 404


def test_file_paths_stay_inside(online, both_formats):
    online.send(on_stick(both_formats), label="my stick")
    make_playlist(online)
    job = online.send(on_stick(both_formats)).json()["job"]["id"]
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

    assert online._run(tools) == {
        *web.READ_TOOLS, "list_libraries", "get_free_songs", "add_playlist_to_usb", "change_usb_playlist",
        "remove_usb_playlist"}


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
