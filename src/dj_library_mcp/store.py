"""Finds DJ libraries, keeps them in memory, and remembers audio measurements between runs."""

from __future__ import annotations

import json
import os
import sqlite3
import string
import sys
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path

from . import analysis
from .model import Library, Track
from .readers import engine, folder, rekordbox, serato, traktor, virtualdj

MEASURE_VERSION = 1


@dataclass
class Found:
    source: str
    read: Callable[[Path, str], Library]
    path: Path
    watch: tuple[Path, ...]  # reload when one of these changes

    def stamp(self) -> tuple:
        out = []
        folders = [Path(d) for d, _, _ in os.walk(self.path)] if self.read is folder.read else []
        for p in (*self.watch, *folders):
            try:
                s = p.stat()
                out.append((s.st_mtime_ns, s.st_size))
            except OSError:
                out.append(None)
        return tuple(out)


def without_music() -> bool:
    """True when only copies of a stick's library files are here and the music itself is somewhere else."""
    return os.environ.get("DJ_LIBRARY_NO_MUSIC", "0") == "1"


def playable(t: Track) -> bool:
    return bool(t.path) and (without_music() or os.path.isfile(t.path))


def drives() -> list[tuple[str, Path]]:
    if sys.platform == "win32":
        system = os.environ.get("SystemDrive", "C:")[0].upper()
        return [(c, Path(f"{c}:/")) for c in string.ascii_uppercase[2:] if c != system and os.path.exists(f"{c}:/")]
    bases = [Path("/Volumes")] if sys.platform == "darwin" else [Path("/media") / os.environ.get("USER", ""),
                                                                  Path("/run/media") / os.environ.get("USER", "")]
    return [(p.name.replace(":", "_"), p) for b in bases if b.is_dir() for p in sorted(b.iterdir()) if p.is_dir()]


def stick_problem(root: Path) -> str:
    """Why a new library should not be started on this drive, or nothing when it is fine."""
    if sys.platform == "win32":
        import ctypes

        name = ctypes.create_unicode_buffer(64)
        drive = f"{root.drive or root}\\"
        kernel = ctypes.windll.kernel32
        if kernel.GetDriveTypeW(drive) != 2:
            return f"{drive} is not a removable drive, so no library is started on it."
        if not kernel.GetVolumeInformationW(drive, None, 0, None, None, None, name, 64):
            return f"{drive} cannot be read."
        if name.value.upper() not in ("FAT32", "FAT"):
            return (f"This stick is formatted as {name.value}. Many players only read FAT32. Formatting erases "
                    "everything on the stick, so the user has to do that.")
    return ""


def detect(path: Path, name: str = "") -> list[Found]:
    """What DJ libraries does this file or folder hold? Checks the folder itself, not its sub folders."""
    end = f"-{name}" if name else ""
    found = []
    if path.is_file():
        if path.name == "master.db":
            return [Found("rekordbox" + end, rekordbox.read_master_db, path, (path, Path(f"{path}-wal")))]
        if path.suffix.lower() == ".nml":
            return [Found("traktor" + end, traktor.read, path, (path,))]
        if path.name == "database.xml":
            return detect(path.parent, name)
        if path.suffix.lower() == ".xml":
            return [Found("rekordbox-xml" + end, rekordbox.read_xml, path, (path,))]
        return []
    pdb = path / "PIONEER" / "rekordbox"
    exports = (pdb / "export.pdb", pdb / "exportLibrary.db")
    if any(p.exists() for p in exports):
        found.append(Found("usb" + end, rekordbox.read_usb, path, exports))
    for p in (path / "_Serato_", path):
        if (p / "database V2").exists() or (p.name == "_Serato_" and (p / "Subcrates").is_dir()):
            found.append(Found("serato" + end, serato.read, p, (p / "database V2", p / "Subcrates")))
            break
    for p in (path / "Engine Library", path):
        if (p / "Database2" / "m.db").exists():
            db = p / "Database2" / "m.db"
            found.append(Found("engine" + end, engine.read, p, (db, Path(f"{db}-wal"))))
            break
    for p in (path / "VirtualDJ", path):
        if (p / "database.xml").exists():
            found.append(Found("virtualdj" + end, virtualdj.read, p,
                               (p / "database.xml", p / "Playlists", p / "MyLists")))
            break
    return found


def discover() -> list[Found]:
    home = Path.home()
    documents = [d for d in (home / "Documents", home / "OneDrive" / "Documents") if d.is_dir()]
    found: list[Found] = []
    if os.environ.get("DJ_LIBRARY_DISCOVER", "1") != "0":
        if sys.platform == "win32":
            apps = [Path(os.environ.get("APPDATA", home)), Path(os.environ.get("LOCALAPPDATA", home))]
        else:
            apps = [home / "Library", home / "Library" / "Application Support"]
        for p in (apps[0] / "Pioneer" / "rekordbox" / "master.db", home / "Music" / "_Serato_",
                  home / "Music" / "Engine Library", apps[1] / "VirtualDJ", *(d / "VirtualDJ" for d in documents)):
            if p.exists():
                found += detect(p)
        collections = [c for d in documents for c in (d / "Native Instruments").glob("Traktor*/collection.nml")]
        if collections:  # every Traktor version keeps its own; use the latest
            found += detect(max(collections, key=lambda c: c.stat().st_mtime))
        for name, root in drives():
            found += detect(root, name)
    for n, raw in enumerate(filter(None, os.environ.get("DJ_LIBRARY_PATHS", "").split(os.pathsep)), 1):
        found += from_path(Path(raw).expanduser(), str(n))
    if os.environ.get("DJ_LIBRARY_STICKS"):  # the online version keeps a copy of each stick's library here
        for d in sorted(Path(os.environ["DJ_LIBRARY_STICKS"]).glob("*/")):
            found += detect(d, d.name)
        from . import uploads

        songs = Path(os.environ["DJ_LIBRARY_STICKS"]).parent / "songs"
        if (songs / "index.json").exists():
            found.append(Found(uploads.SOURCE, uploads.read, songs, (songs / "index.json",)))
    else:
        from . import export

        free = export.free_songs()
        if free.is_dir():
            found.append(Found("free-songs", folder.read, free, (free,)))
    unique: dict[tuple, Found] = {}
    for f in found:
        unique.setdefault((f.read, str(f.path).lower()), f)
    return list(unique.values())


def from_path(path: Path, name: str) -> list[Found]:
    """A library at this path or, failing that, a plain folder of audio files."""
    if not path.exists():
        return []
    return detect(path, name) or ([Found(f"folder-{name}", folder.read, path, (path,))] if path.is_dir() else [])


def cache_dir() -> Path:
    if os.environ.get("DJ_LIBRARY_CACHE"):
        return Path(os.environ["DJ_LIBRARY_CACHE"])
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "dj-library-mcp"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "dj-library-mcp"
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "dj-library-mcp"


class Store:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._loaded: dict[str, tuple[tuple, Library]] = {}
        self._added: list[Found] = []
        self._measured: dict[str, analysis.Measured] | None = None
        self._carry: tuple[int, dict[str, list]] = (0, {})
        self.problems: dict[str, str] = {}

    # --- libraries

    def add(self, path: Path) -> list[Library]:
        with self._lock:
            known = {str(f.path).lower(): f for f in (*discover(), *self._added)}
            if str(path).lower() in known:
                new = [known[str(path).lower()]]
            else:
                new = from_path(path, f"added{len(self._added) + 1}")
                self._added += new
            return [lib for f in new if (lib := self._load(f))]

    def _load(self, f: Found) -> Library | None:
        stamp = f.stamp()
        cached = self._loaded.get(f.source)
        if cached and cached[0] == (str(f.path), stamp):
            return cached[1]
        try:
            lib = f.read(f.path, f.source)
        except Exception as e:  # noqa: BLE001 - one broken library must not hide the others
            self.problems[f.source] = f"{f.path}: {type(e).__name__}: {e}"
            return None
        self.problems.pop(f.source, None)
        self._loaded[f.source] = ((str(f.path), stamp), lib)
        return lib

    def libraries(self, sources: Iterable[str] | None = None) -> list[Library]:
        with self._lock:
            wanted = {s.lower() for s in sources or ()}
            found = [*discover(), *self._added]
            unknown = wanted - {f.source.lower() for f in found}
            if unknown:
                raise LookupError(f"No library called {', '.join(sorted(unknown))}. "
                                  f"Available: {', '.join(f.source for f in found) or 'none'}.")
            return [lib for f in found if not wanted or f.source.lower() in wanted if (lib := self._load(f))]

    def track(self, ref: str) -> Track:
        source, _, i = ref.rpartition(":")
        for lib in self.libraries([source] if source else None):
            if i in lib.tracks:
                return lib.tracks[i]
        raise LookupError(f"No track with ref '{ref}'. Use search_tracks to get valid refs.")

    # --- measurements

    def _db(self) -> sqlite3.Connection:
        d = cache_dir()
        d.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(d / "measurements.db", timeout=10)
        con.execute("CREATE TABLE IF NOT EXISTS measured (file TEXT PRIMARY KEY, energy REAL, bpm REAL, key TEXT)")
        return con

    @staticmethod
    def _file_key(path: str) -> str:
        s = os.stat(path)
        return f"v{MEASURE_VERSION}|{path}|{s.st_size}|{int(s.st_mtime)}"

    def _cache(self) -> dict[str, analysis.Measured]:
        if self._measured is None:
            con = self._db()
            try:
                self._measured = {f: analysis.Measured(e, b, k) for f, e, b, k in con.execute(
                    "SELECT file, energy, bpm, key FROM measured")}
            finally:
                con.close()
        return self._measured

    def measured(self, t: Track) -> analysis.Measured | None:
        try:
            with self._lock:
                return self._cache().get(self._file_key(t.path))
        except (OSError, ValueError):
            return self._carried(t) if without_music() else None

    def _carried(self, t: Track) -> analysis.Measured | None:
        """A measurement made on the computer that has the music, saved by --save-measurements."""
        root = os.environ.get("DJ_LIBRARY_STICKS")
        if not root:
            return None
        f = Path(root).parent / "measurements.json"
        with self._lock:
            try:
                stamp = f.stat().st_mtime_ns
                if self._carry[0] != stamp:
                    self._carry = (stamp, json.loads(f.read_text("utf-8")))
            except (OSError, ValueError):
                return None
            path = t.path.replace("\\", "/").casefold()
            row = self._carry[1].get(path[path.rfind("/contents/"):]) if "/contents/" in path else None
        return analysis.Measured(*row) if row else None

    def save_measurements(self, target: Path) -> int:
        """Measurements of songs on connected sticks, by their place on the stick. Holds file names, no music."""
        rows = {}
        for lib in self.libraries():
            for t in lib.tracks.values() if lib.app == "rekordbox USB" else ():
                path = t.path.replace("\\", "/").casefold()
                if "/contents/" in path and (m := self.measured(t)):
                    rows[path[path.rfind("/contents/"):]] = [m.energy, m.bpm, m.key]
        with open(target, "x", encoding="utf-8") as f:
            json.dump(rows, f)
        return len(rows)

    def energy(self, t: Track) -> float | None:
        """Measured energy if there is one, else the value another program wrote in the comment."""
        m = self.measured(t)
        return m.energy if m else t.tagged_energy

    def measure(self, tracks: list[Track], budget: float, full: bool = False) -> dict[str, object]:
        """Measure what is not measured yet, until the time budget runs out. Safe to call again."""
        todo, missing = [], 0
        for t in {t.path: t for t in tracks}.values():
            if not t.path or not os.path.isfile(t.path):
                missing += 1
                continue
            m = self.measured(t)
            if m is None or (full and not m.key):
                todo.append(t)
        end = time.monotonic() + budget
        done: dict[str, analysis.Measured] = {}
        failed: list[str] = []
        queue, running = iter(todo), {}
        with ThreadPoolExecutor(max(2, min(6, (os.cpu_count() or 4) - 1))) as pool:
            while True:
                while len(running) < 8 and time.monotonic() < end and (t := next(queue, None)):
                    running[pool.submit(analysis.measure, t.path, t.seconds, t.bpm, full)] = t
                if not running:
                    break
                for f in wait(running, return_when=FIRST_COMPLETED).done:
                    t = running.pop(f)
                    try:
                        done[self._file_key(t.path)] = f.result()
                    except Exception:  # noqa: BLE001 - unreadable audio, reported below
                        failed.append(t.title)
        if done:
            with self._lock:
                self._cache().update(done)
                con = self._db()
                try:
                    with con:
                        con.executemany("INSERT OR REPLACE INTO measured VALUES (?,?,?,?)",
                                        [(k, m.energy, m.bpm, m.key) for k, m in done.items()])
                finally:
                    con.close()
        return {"measured_now": len(done), "still_to_measure": len(todo) - len(done) - len(failed),
                "files_missing": missing, "unreadable": failed}
