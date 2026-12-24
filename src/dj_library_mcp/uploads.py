"""Songs a DJ sends to the online version, so that they can be copied onto a pendrive from a phone.

Each song is checked, measured and given beats and waveforms once, right after it arrives.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .model import Library, Playlist, Track
from .readers import folder
from .usbwrite import CannotWrite

SOURCE = "my-songs"
LONGEST = 15 * 60  # seconds; a longer file needs too much memory
KEEP_FREE = 3e9  # bytes the server always keeps for itself


def _index(place: Path) -> dict[str, dict[str, Any]]:
    f = place / "index.json"
    return json.loads(f.read_text("utf-8")) if f.exists() else {}


def _track(place: Path, i: str, row: dict[str, Any]) -> Track:
    return Track(SOURCE, i, row["title"], row["artist"], row["album"], row["genre"], row["bpm"], row["key"],
                 row["seconds"], row["year"], 0, "", str(place / i / row["file"]), row["added"],
                 str(place / i / "ANLZ0000.DAT"))


def read(place: Path, source: str) -> Library:
    """Only the songs that are ready to be used."""
    lib = Library(source, "songs added on the page", str(place))
    lib.tracks = {i: _track(place, i, row) for i, row in _index(place).items() if row["state"] == "ready"}
    lib.playlists = [Playlist("My added songs", list(lib.tracks))] if lib.tracks else []
    return lib


class Songs:
    _all: dict[str, Songs] = {}
    _guard = threading.Lock()

    def __init__(self, place: Path):
        self.place, self.lock = place, threading.RLock()
        self.worker: threading.Thread | None = None
        place.mkdir(parents=True, exist_ok=True)
        for left in place.glob("*.part"):
            left.unlink()
        self._work()

    @classmethod
    def at(cls, place: Path) -> Songs:
        """One for each folder, so that no song is prepared twice."""
        with cls._guard:
            if str(place) not in cls._all:
                cls._all[str(place)] = cls(place)
            return cls._all[str(place)]

    def rows(self) -> dict[str, dict[str, Any]]:
        with self.lock:
            return _index(self.place)

    def _save(self, rows: dict[str, dict[str, Any]]) -> None:
        fresh = self.place / "index.new"
        fresh.write_text(json.dumps(rows, ensure_ascii=False, indent=1), "utf-8")
        os.replace(fresh, self.place / "index.json")

    def room(self, size: int) -> None:
        limit = float(os.environ.get("DJ_LIBRARY_SONGS_GB") or 5) * 1e9
        if size > 400e6:
            raise CannotWrite("That file is too big for one song.")
        if sum(r["size"] for r in self.rows().values()) + size > limit:
            raise CannotWrite(f"There is room for {limit / 1e9:g} GB of songs. Save to your pendrive, then press "
                              "'Remove my songs from the server' to make room.")
        if shutil.disk_usage(self.place).free - size < KEEP_FREE:
            raise CannotWrite("The server is almost full.")

    def add(self, name: str, part: Path, known: dict[str, str] | None = None) -> dict[str, Any]:
        """Take over a file. The same song is only kept once. `known` says what is known besides its tags."""
        from .usbsongs import FILE_TYPES, _clean

        file = Path(name.replace("\\", "/").rpartition("/")[2] or "song")
        if file.suffix.lower() not in FILE_TYPES:
            raise CannotWrite(f"{file.name} was left out. Players need mp3, m4a, wav, aiff or flac.")
        sha = hashlib.sha256()
        with open(part, "rb") as f:
            while block := f.read(1 << 20):
                sha.update(block)
        with self.lock:
            rows = self.rows()
            for i, row in rows.items():
                if row["sha"] == sha.hexdigest() and row["state"] != "bad":
                    return {"id": i, "title": row["title"], "new": False}
            i = str(max(map(int, rows), default=0) + 1)
            home = self.place / i
            shutil.rmtree(home, ignore_errors=True)  # only a leftover of a song that was never listed
            home.mkdir()
            target = home / f"{_clean(file.stem, 'song')}{file.suffix.lower()}"
            os.replace(part, target)
            t = folder.read_file(target, SOURCE, i)
            if not 5 <= t.seconds <= LONGEST:
                shutil.rmtree(home)
                raise CannotWrite(f"{file.name} was left out. " + (
                    "It is longer than 15 minutes." if t.seconds > LONGEST else "It is not a song that can be read."))
            for k, v in (known or {}).items():
                if v and hasattr(t, k):
                    setattr(t, k, v)
            rows[i] = {"file": target.name, "size": target.stat().st_size, "sha": sha.hexdigest(), "title": t.title,
                       "artist": t.artist, "album": t.album, "genre": t.genre, "bpm": t.bpm, "key": t.key,
                       "seconds": t.seconds, "year": t.year, "added": t.added, "state": "waiting", "sure": True,
                       "credit": (known or {}).get("credit", "")}
            self._save(rows)
        self._work()
        return {"id": i, "title": t.title, "new": True}

    def _work(self) -> None:
        with self.lock:
            if self.worker is None and any(r["state"] == "waiting" for r in self.rows().values()):
                self.worker = threading.Thread(target=self._prepare_all, daemon=True)
                self.worker.start()

    def _prepare_all(self) -> None:
        while True:
            with self.lock:
                i, row = next(((i, r) for i, r in self.rows().items() if r["state"] == "waiting"), ("", {}))
                if not i:
                    self.worker = None
                    return
            try:
                news = self._prepare(i, row)
            except Exception as e:  # noqa: BLE001 - one bad song must not stop the others
                news = {"state": "bad", "problem": str(e)[:200]}
            with self.lock:
                rows = self.rows()
                if i in rows:
                    rows[i] |= news
                    self._save(rows)

    def _prepare(self, i: str, row: dict[str, Any]) -> dict[str, Any]:
        from . import server, waveforms

        t = _track(self.place, i, row)
        made, bpm, sure = waveforms.analyse(t.path, t.bpm)
        for ext, data in made.items():
            (self.place / i / f"ANLZ0000.{ext}").write_bytes(data)
        server.store.measure([t], 120, full=True)
        m = server.store.measured(t)
        return {"state": "ready", "bpm": round(bpm, 2), "key": t.key or (m.key if m else ""), "sure": sure >= 0.35}

    def song(self, i: str, path: str, taken: Callable[[str], bool]) -> Any:
        """The song made ready for its place on a pendrive."""
        from . import usbsongs

        row = self.rows().get(i)
        if not row or row["state"] != "ready":
            raise CannotWrite("A song of this playlist is no longer on the server. Add it again and ask for the "
                              "playlist again.")
        song = usbsongs.prepare([_track(self.place, i, row)], [], lambda p: (
            p != path if p.startswith("/Contents/") else taken(p)))[0]
        return song

    def state(self) -> dict[str, Any]:
        rows = self.rows().values()
        return {"ready": sum(r["state"] == "ready" for r in rows),
                "preparing": sum(r["state"] == "waiting" for r in rows),
                "bad": [r["title"] for r in rows if r["state"] == "bad"], "bytes": sum(r["size"] for r in rows)}

    def remove(self, keep: set[str]) -> None:
        """Remove the songs from the server, except those that still have to go onto a pendrive."""
        with self.lock:
            rows = self.rows()
            gone = [i for i, r in rows.items() if i not in keep and r["state"] != "waiting"]
            self._save({i: r for i, r in rows.items() if i not in gone})
            for i in gone:
                shutil.rmtree(self.place / i, ignore_errors=True)
