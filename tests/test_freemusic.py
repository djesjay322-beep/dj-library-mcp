"""Free songs from the internet: only the right licences, only complete files. The site is replaced by a small copy."""

import hashlib
import io
import json
import time
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from test_web import online, waiting  # noqa: F401

from dj_library_mcp import freemusic, server
from dj_library_mcp.store import Store

# ruff: noqa: F811

BY = "http://creativecommons.org/licenses/by/3.0/"


class Answer(io.BytesIO):
    def __init__(self, data, url, status=200):
        super().__init__(data)
        self.url, self.status = url, status


@pytest.fixture
def site(song, tmp_path, monkeypatch):
    """Three releases: a free one, one that forbids paid gigs, and one from outside the label collection."""
    music = {n: song(tmp_path / "site" / f"{n}.wav", bpm=bpm).read_bytes() for n, bpm in (("one", 120), ("two", 126))}

    def file(name, data, **more):
        return {"name": name, "size": str(len(data)), "length": "2:35.5", "format": "VBR MP3",
                "sha1": hashlib.sha1(data, usedforsecurity=False).hexdigest(), **more}

    files = [file("01 one.mp3", music["one"], title="One", artist="Label Artist"), file("02_two.mp3", music["two"]),
             file("03.mp3", b"x", length="12"), {"name": "cover.jpg"}]
    releases = {
        "good-01": {"title": "Good EP", "creator": "Somebody", "licenseurl": BY, "collection": ["x", "netlabels"]},
        "nc-01": {"title": "NC", "licenseurl": BY.replace("/by/", "/by-nc/"), "collection": ["netlabels"]},
        "anyone": {"title": "Upload", "licenseurl": BY, "collection": "opensource_audio"}}
    s = type("Site", (), {"asked": [], "starts": [], "phrases": True, "broken": False, "elsewhere": False,
                         "releases": releases})()

    def urlopen(request, timeout):
        url = urlsplit(request.full_url)
        s.asked.append(unquote(request.full_url))
        kind, _, rest = unquote(url.path).lstrip("/").partition("/")
        if kind == "advancedsearch.php":
            query = parse_qs(url.query)["q"][0]
            assert "by-nc" not in query
            hits = releases if s.phrases or '"' not in query else []
            data = json.dumps({"response": {"docs": [{"identifier": i} for i in hits]}}).encode()
        elif kind == "metadata":
            data = json.dumps({"metadata": releases[rest], "files": files} if rest in releases else {}).encode()
        else:
            data = music["one" if "one" in rest else "two"][: -5 if s.broken else None]
        start = int((request.get_header("Range") or "bytes=0-")[6:-1])
        s.starts.append(start)
        return Answer(data[start:], "https://evil.example/x" if s.elsewhere else request.full_url,
                      206 if start else 200)

    monkeypatch.setattr(freemusic, "urlopen", urlopen)
    return s


def use(tool, **arguments):
    return server.TOOLS[tool][0](**arguments)


@pytest.mark.parametrize(("url", "name"), [
    (BY, "CC BY 3.0"), ("https://creativecommons.org/licenses/by-sa/4.0/", "CC BY-SA 4.0"),
    ("https://creativecommons.org/publicdomain/zero/1.0/", "CC0"), (BY.replace("by", "by-nc"), ""),
    (BY.replace("by", "by-nd"), ""), (BY.replace("by", "by-nc-sa"), ""), ("", ""), (None, ""),
    ("https://evil.example/creativecommons.org/licenses/by/3.0/", "")])
def test_licences(url, name):
    assert freemusic.license_name(url) == name


def test_search_only_offers_what_may_be_played(site):
    site.phrases = False
    out = use("find_free_songs", words="house OR (techno)")
    assert [(s["title"], s["artist"], s["license"]) for s in out["songs"]] == [
        ("One", "Label Artist", "CC BY 3.0"), ("02 two", "Somebody", "CC BY 3.0")]
    assert {s["id"].partition("/")[0] for s in out["songs"]} == {"good-01"}
    asked = [a.replace("+", " ") for a in site.asked]
    assert 'subject:("house techno")' in asked[0] and "subject:(house AND techno)" in asked[1]


def test_download_on_a_computer(site, tmp_path, monkeypatch):
    monkeypatch.setattr(server, "store", Store())
    ids = [s["id"] for s in use("find_free_songs", words="house")["songs"]]
    out = use("get_free_songs", ids=ids[:1])
    first = out["songs"][0]
    assert first["title"] == "One" and first["ref"].startswith("free-songs:") and not out["not_downloaded"]
    again = use("get_free_songs", ids=ids)  # the first is not downloaded twice, and its ref stays the same
    assert again["songs"][0]["ref"] == first["ref"] and len(again["songs"]) == 2
    assert sum("/download/" in a for a in site.asked) == 2
    folder = tmp_path / "out" / "Free songs"
    assert (folder / "Credits.txt").read_text("utf-8").count("CC BY 3.0") == 2
    assert not list(folder.rglob("*.part"))


@pytest.mark.parametrize("wrong", ["nc-01/01 one.mp3", "anyone/01 one.mp3", "good-01/../../x.mp3", "../etc/passwd",
                                   "good-01/03.mp3", "nothing/x.mp3"])
def test_nothing_else_is_downloaded(site, tmp_path, monkeypatch, wrong):
    monkeypatch.setattr(server, "store", Store())
    out = use("get_free_songs", ids=[wrong])
    assert not out["songs"] and list(out["not_downloaded"]) == [wrong]
    assert not any("/download/" in a for a in site.asked)


def test_albums_from_jamendo_count_too(site):
    site.releases["good-01"]["collection"] = ["jamendo-albums", "audio"]
    assert len(use("find_free_songs", words="house")["songs"]) == 2
    assert "collection:(jamendo-albums OR netlabels)" in site.asked[0].replace("+", " ")


def test_songs_with_the_word_in_the_title_come_first(site):
    assert [s["title"] for s in use("find_free_songs", words="two")["songs"]] == ["02 two", "One"]


def test_broken_and_redirected_downloads(site, tmp_path, monkeypatch):
    monkeypatch.setattr(server, "store", Store())
    site.broken = True
    out = use("get_free_songs", ids=["good-01/01 one.mp3"])
    assert "not arrive complete" in out["not_downloaded"]["good-01/01 one.mp3"]
    assert not list((tmp_path / "out" / "Free songs").rglob("*.mp3"))
    site.elsewhere = True
    with pytest.raises(ToolError, match="somewhere else"):
        use("find_free_songs", words="house")


def test_a_slow_download_carries_on(site, tmp_path):
    one, taken = "good-01/01 one.mp3", []
    take = lambda i, s, part: taken.append(part.read_bytes()) or i  # noqa: E731
    clock = iter([0, 0, 99])  # there is time to start, and none after the first part
    real = freemusic.time.monotonic
    freemusic.time.monotonic = lambda: next(clock, 99)
    try:
        assert freemusic.fetch([one], tmp_path, take) == ({}, {}, [one])
    finally:
        freemusic.time.monotonic = real
    assert freemusic.fetch([one], tmp_path, take) == ({one: one}, {}, [])
    assert site.starts[-1] > 0 and taken[0] == (tmp_path / "site" / "one.wav").read_bytes()
    assert not list(tmp_path.glob("*.part"))


def test_online_onto_an_empty_pendrive(online, site):
    ids = [s["id"] for s in online.call("find_free_songs", words="house")["songs"]]
    out = online.call("get_free_songs", ids=ids)
    assert len(out["songs"]) == 2 and not out["not_downloaded"] and not out["still_to_download"]
    for _ in range(300):
        if online.http("GET", "state").json()["songs"]["ready"] == 2:
            break
        time.sleep(0.2)
    found = online.call("search_tracks", sources=["my-songs"], sort="title")["tracks"]
    assert [(t["title"], t["artist"]) for t in found] == [("02 two", "Somebody"), ("One", "Label Artist")]
    out = online.call("add_playlist_to_usb", source="new", refs=[t["ref"] for t in found], name="Free night")
    assert out["songs_to_copy"] == 2 and len(out["credits"]) == 2 and waiting(online) == [("add", "Free night")]
