"""Songs that may be downloaded for free and played at a paid gig.

They come from two collections of the Internet Archive: netlabels, where small labels publish their own releases, and
the albums that artists gave away on Jamendo. Only releases under CC0, CC BY or CC BY-SA are offered, and the licence is
read again before a song is downloaded.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from itertools import zip_longest
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen

SITE = "https://archive.org"
PLACES = {"netlabels", "jamendo-albums"}
ALLOWED = 'licenseurl:(*licenses\\/by\\/* OR *licenses\\/by-sa\\/* OR *publicdomain\\/zero*)'
BIGGEST = 60e6
AT_ONCE = 3
_one_at_a_time = threading.Lock()


def _open(url: str, start: int = 0):
    more = {"Range": f"bytes={start}-"} if start else {}
    r = urlopen(Request(url, headers={"User-Agent": "dj-library-mcp", **more}), timeout=15)
    end = urlsplit(r.url)
    if end.scheme != "https" or not (end.hostname == "archive.org" or str(end.hostname).endswith(".archive.org")):
        r.close()
        raise ValueError("The free music site sent the download somewhere else, so it was stopped.")
    return r


def _ask(url: str) -> dict[str, Any]:
    try:
        with _open(url) as r:
            return json.loads(r.read(30_000_000))
    except HTTPError as e:
        raise RuntimeError(f"The free music site answered with error {e.code}. Try again later.") from None
    except (OSError, HTTPException, json.JSONDecodeError):
        raise RuntimeError("The free music site did not answer. Try again later.") from None


def _text(value: object) -> str:
    return ", ".join(map(str, value)) if isinstance(value, list) else str(value or "")


def license_name(url: object) -> str:
    """The licence in short, or nothing when it does not allow playing at a paid gig."""
    m = re.match(r"https?://(?:www\.)?creativecommons\.org/(?:licenses/(by|by-sa)/(\d\.\d)|publicdomain/(zero)/1\.0)(?:/|$)",
                 _text(url).strip().lower())
    return "" if not m else "CC0" if m[3] else f"CC {m[1].upper()} {m[2]}"


def _seconds(value: object) -> float:
    try:
        total = 0.0
        for part in str(value).split(":"):
            total = total * 60 + float(part)
        return total
    except ValueError:
        return 0.0


def _songs(album: str) -> dict[str, dict[str, Any]]:
    """The songs of one release that can be used, by id."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,150}", album):
        raise LookupError(f"'{album}' is not a release on the free music site.")
    found = _ask(f"{SITE}/metadata/{album}")
    about = found.get("metadata") or {}
    licence, kinds = license_name(about.get("licenseurl")), about.get("collection") or []
    if not licence or not PLACES.intersection([kinds] if isinstance(kinds, str) else kinds):
        return {}
    out = {}
    for f in found.get("files") or []:
        name, seconds, size = str(f.get("name", "")), _seconds(f.get("length")), int(f.get("size") or 0)
        if (not name.lower().endswith(".mp3") or "64kb" in f"{name}{f.get('format')}".lower() or f.get("private")
                or not f.get("sha1") or not 90 <= seconds <= 900 or not 0 < size <= BIGGEST):
            continue
        title = _text(f.get("title")) or name.rpartition("/")[2][:-4].replace("_", " ")
        artist = _text(f.get("artist") or f.get("creator") or about.get("creator"))
        page = f"{SITE}/details/{album}"
        out[f"{album}/{name}"] = {
            "title": title, "artist": artist, "album": _text(about.get("title")), "seconds": seconds, "size": size,
            "sha1": f["sha1"], "license": licence, "page": page,
            "credit": f"{title} by {artist or 'unknown artist'}, {licence}, {page}"}
    return out


def search(words: str, count: int) -> list[dict[str, Any]]:
    """Songs from the most downloaded matching releases, a few from each."""
    terms = [w for w in re.findall(r"\w+", words) if w.upper() not in ("AND", "OR", "NOT", "TO")][:8]
    if not terms:
        raise ValueError("Say what kind of music to look for, such as 'house'.")
    albums: list[str] = []
    for wanted in dict.fromkeys((f'"{" ".join(terms)}"', " AND ".join(terms))):  # as a phrase, else all the words
        query = (f"collection:({' OR '.join(sorted(PLACES))}) AND mediatype:audio AND {ALLOWED} AND "
                 f"(subject:({wanted}) OR title:({wanted}) OR creator:({wanted}))")
        reply = _ask(f"{SITE}/advancedsearch.php?" + urlencode(
            [("q", query), ("fl[]", "identifier"), ("sort[]", "downloads desc"), ("rows", 15), ("output", "json")]))
        if "response" not in reply:
            raise RuntimeError("The free music site did not understand the search. Try fewer or simpler words.")
        if albums := [str(d["identifier"]) for d in reply["response"].get("docs", [])]:
            break

    def look(album: str) -> list[dict[str, Any]]:
        try:
            return [{"id": i, **s} for i, s in _songs(album).items()]
        except (RuntimeError, LookupError, ValueError):
            return []

    with ThreadPoolExecutor(5) as pool:
        lists = list(pool.map(look, albums))
    found = [s for row in zip_longest(*lists) for s in row if s]
    found.sort(key=lambda s: not all(t.lower() in s["title"].lower() for t in terms))  # a carol before its album
    return found[:count]


def fetch(ids: list[str], place: Path, take: Callable[[str, dict[str, Any], Path], Any],
          seconds: float = 45) -> tuple[dict[str, Any], dict[str, str], list[str]]:
    """Download songs and hand each complete one to `take`. Returns what it gave back, what failed, and what is left.

    When the time is up, calling it again with what is left carries on in the middle of a song."""
    with _one_at_a_time:
        return _fetch(ids, place, take, time.monotonic() + seconds)


def _fetch(ids: list[str], place: Path, take: Callable[[str, dict[str, Any], Path], Any],
           until: float) -> tuple[dict[str, Any], dict[str, str], list[str]]:
    albums: dict[str, dict[str, dict[str, Any]]] = {}
    for old in place.glob("*.part"):  # given up long ago
        if time.time() - old.stat().st_mtime > 86400:
            old.unlink(missing_ok=True)
    done: dict[str, Any] = {}
    failed: dict[str, str] = {}
    left: list[str] = []
    for i in dict.fromkeys(ids):
        album = i.partition("/")[0]
        try:
            albums[album] = albums[album] if album in albums else _songs(album)
            if i not in albums[album]:
                failed[i] = "This is not a song that may be downloaded and played at a gig."
        except (RuntimeError, LookupError) as e:
            albums[album], failed[i] = {}, str(e)

    def one(i: str) -> None:
        if time.monotonic() > until:
            left.append(i)
            return
        s = albums[i.partition("/")[0]][i]
        part = place / f"{hashlib.sha256(i.encode()).hexdigest()[:16]}.part"
        try:
            got = part.stat().st_size if part.exists() else 0
            if got < s["size"]:
                with _open(f"{SITE}/download/{quote(i)}", got) as r, open(part, "ab") as out:
                    if r.status != 206:  # the whole song comes again
                        got = out.truncate(0)
                    while got <= s["size"] and (block := r.read(1 << 16)):
                        got += len(block)
                        out.write(block)
                        if time.monotonic() > until and got < s["size"]:
                            left.append(i)
                            return
            with open(part, "rb") as f:
                if hashlib.file_digest(f, "sha1").hexdigest() != s["sha1"]:
                    raise RuntimeError("The song did not arrive complete. Try again.")
            done[i] = take(i, s, part)
        except (OSError, HTTPException, RuntimeError, ValueError, LookupError) as e:
            failed[i] = str(e)
        part.unlink(missing_ok=True)

    with ThreadPoolExecutor(AT_ONCE) as pool:
        list(pool.map(one, [i for i in dict.fromkeys(ids) if i not in failed]))
    return done, failed, left


def file_name(s: dict[str, Any]) -> str:
    name = f"{s['artist']} - {s['title']}" if s["artist"] else s["title"]
    return (" ".join(re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name).split()).strip(". ")[:100] or "song") + ".mp3"
