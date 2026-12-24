"""rekordbox: the PC/Mac database, USB sticks, and exported XML."""

from __future__ import annotations

import struct
from collections import defaultdict
from pathlib import Path
from urllib.parse import unquote

from defusedxml import ElementTree

from ..model import Library, Playlist, Track, to_float, to_int
from ._sqlite import snapshot, tree_path


def read_master_db(db: Path, source: str) -> Library:
    """rekordbox 6 and 7."""
    from pyrekordbox.masterdb.database import BLOB

    lib = Library(source, "rekordbox", str(db))
    share = db.parent / "share"
    with snapshot(db, BLOB) as con:
        rows = con.execute(
            "SELECT c.ID, c.Title, a.Name, al.Name, g.Name, c.BPM, k.ScaleName, c.Length, c.ReleaseYear, "
            "c.DJPlayCount, c.Commnt, c.FolderPath, c.created_at, c.AnalysisDataPath, c.FileNameL "
            "FROM djmdContent c LEFT JOIN djmdArtist a ON a.ID=c.ArtistID LEFT JOIN djmdAlbum al ON al.ID=c.AlbumID "
            "LEFT JOIN djmdGenre g ON g.ID=c.GenreID LEFT JOIN djmdKey k ON k.ID=c.KeyID "
            "WHERE COALESCE(c.rb_local_deleted,0)=0")
        for i, title, artist, album, genre, bpm, key, secs, year, plays, comment, path, added, anlz, name in rows:
            if "/rekordbox/Sampler/" in (path or "").replace("\\", "/"):
                continue  # rekordbox's own one-shot samples are not songs
            lib.tracks[str(i)] = Track(
                source, str(i), title or name or "", artist or "", album or "", genre or "", (bpm or 0) / 100,
                key or "", to_int(secs), to_int(year), to_int(plays), comment or "", path or "",
                (added or "")[:10], str(share / anlz.lstrip("/")) if anlz else "")
        for table, id_col, song_table, target in (
            ("djmdPlaylist", "PlaylistID", "djmdSongPlaylist", lib.playlists),
            ("djmdHistory", "HistoryID", "djmdSongHistory", lib.history),
        ):
            entries = defaultdict(list)
            for pid, cid in con.execute(
                f"SELECT {id_col}, ContentID FROM {song_table} WHERE COALESCE(rb_local_deleted,0)=0 ORDER BY TrackNo"
            ):
                entries[str(pid)].append(str(cid))
            nodes = con.execute(
                f"SELECT ID, Name, ParentID, Attribute FROM {table} WHERE COALESCE(rb_local_deleted,0)=0 ORDER BY Seq"
            ).fetchall()
            names = {str(n[0]): n[1] or "" for n in nodes}
            parents = {str(n[0]): str(n[2]) for n in nodes}
            for i, name, _, attribute in nodes:
                if attribute == 1:  # folder
                    continue
                target.append(Playlist(tree_path(str(i), names, parents), entries[str(i)]))
                if attribute == 4:
                    lib.warnings.append(f"'{name}' is an intelligent playlist; its tracks are not listed.")
    return lib


def read_usb(root: Path, source: str) -> Library:
    """A stick or SD card exported from rekordbox.

    A stick can hold two copies of the library: export.pdb for older players and OneLibrary for newer
    ones. They can differ, so both are read and any difference is reported.
    """
    old, new = (root / "PIONEER" / "rekordbox" / n for n in ("export.pdb", "exportLibrary.db"))
    if not old.exists():
        return read_onelibrary(new, root, source)
    lib = read_pdb(old, root, source)
    if new.exists():
        try:
            _merge(lib, read_onelibrary(new, root, source))
        except Exception as e:  # noqa: BLE001 - the older copy is still good
            lib.warnings.append(f"The newer OneLibrary copy on this stick could not be read ({type(e).__name__}).")
    return lib


def _merge(lib: Library, new: Library) -> None:
    by_path = {t.path.lower(): i for i, t in lib.tracks.items()}
    ids = {}
    for i, t in new.tracks.items():
        known = by_path.get(t.path.lower())
        if known is None:
            known = t.id = f"n{i}"
            t.only = "newer"
            lib.tracks[known] = t
        ids[i] = known
    extra = sum(1 for i in ids.values() if i.startswith("n"))
    missing = 0
    for i in lib.tracks.keys() - set(ids.values()):
        lib.tracks[i].only = "older"
        missing += 1
    have = {p.path: p for p in lib.playlists}
    only_new, differ = [], []
    for p in new.playlists:
        p.track_ids = [ids[i] for i in p.track_ids if i in ids]
        if p.path not in have:
            only_new.append(p.path)
            lib.playlists.append(p)
        elif have[p.path].track_ids != p.track_ids:
            differ.append(p.path)
    only_old = sorted(set(have) - {p.path for p in new.playlists})
    played = [p.track_ids for p in lib.history]
    for p in new.history:
        p.track_ids = [ids[i] for i in p.track_ids if i in ids]
        if p.track_ids not in played:
            p.path += " (newer players)"
            lib.history.append(p)
    for names, text in (
        (only_new, "Only newer players (OneLibrary) will show these playlists"),
        (only_old, "Only older players (export.pdb) will show these playlists"),
        (differ, "These playlists have different contents on older and newer players"),
    ):
        if names:
            lib.warnings.append(f"{text}: {', '.join(names)}.")
    if extra or missing:
        lib.warnings.append(f"{extra} tracks are listed only for newer players and {missing} only for older ones.")

def _usb_path(root: Path, path: str) -> str:
    return str(root / path.lstrip("/")) if path else ""


def read_onelibrary(db: Path, root: Path, source: str) -> Library:
    from pyrekordbox.onelibrary.database import BLOB

    lib = Library(source, "rekordbox USB", str(root))
    with snapshot(db, BLOB) as con:
        rows = con.execute(
            "SELECT c.content_id, c.title, a.name, al.name, g.name, c.bpmx100, k.name, c.length, c.releaseYear, "
            "c.djPlayCount, c.djComment, c.path, c.dateAdded, c.analysisDataFilePath, c.fileName FROM content c "
            "LEFT JOIN artist a ON a.artist_id=c.artist_id_artist LEFT JOIN album al ON al.album_id=c.album_id "
            "LEFT JOIN genre g ON g.genre_id=c.genre_id LEFT JOIN key k ON k.key_id=c.key_id")
        for i, title, artist, album, genre, bpm, key, secs, year, plays, comment, path, added, anlz, name in rows:
            lib.tracks[str(i)] = Track(
                source, str(i), title or name or "", artist or "", album or "", genre or "", (bpm or 0) / 100,
                key or "", to_int(secs), to_int(year), to_int(plays), comment or "", _usb_path(root, path or ""),
                added or "", _usb_path(root, anlz or ""))
        for table, target in (("playlist", lib.playlists), ("history", lib.history)):
            entries = defaultdict(list)
            for pid, cid in con.execute(f"SELECT {table}_id, content_id FROM {table}_content ORDER BY sequenceNo"):
                entries[str(pid)].append(str(cid))
            nodes = con.execute(
                f"SELECT {table}_id, name, {table}_id_parent, attribute FROM {table} ORDER BY sequenceNo").fetchall()
            names = {str(n[0]): n[1] or "" for n in nodes}
            parents = {str(n[0]): str(n[2]) for n in nodes}
            for i, _, _, attribute in nodes:
                if attribute != 1:
                    target.append(Playlist(tree_path(str(i), names, parents), entries[str(i)]))
    return lib


class _Pdb:
    """Minimal DeviceSQL reader. The format was documented by the Deep Symmetry project."""

    def __init__(self, data: bytes):
        self.d = data
        if len(data) < 64:
            raise ValueError("not a rekordbox export.pdb file")
        self.page_len, self.tables = self.u32(4), self.u32(8)
        if not 512 <= self.page_len <= 65536 or self.tables > 64:
            raise ValueError("not a rekordbox export.pdb file")

    def u16(self, o: int) -> int:
        return struct.unpack_from("<H", self.d, o)[0]

    def u32(self, o: int) -> int:
        return struct.unpack_from("<I", self.d, o)[0]

    def text(self, o: int) -> str:
        first = self.d[o]
        if first & 1:
            return self.d[o + 1 : o + (first >> 1)].decode("latin1").strip()
        raw = self.d[o + 4 : o + self.u16(o + 1)]
        return raw.decode("utf-16-le" if first == 0x90 else "latin1", "replace").strip()

    def rows(self, table: int):
        d, size = self.d, self.page_len
        for i in range(self.tables):
            kind, _, page, last = struct.unpack_from("<4I", d, 0x1C + 16 * i)
            if kind != table:
                continue
            seen = set()
            while page not in seen and (page + 1) * size <= len(d):
                seen.add(page)
                b = page * size
                if not d[b + 0x1B] & 0x40 and self.u32(b + 8) == table:
                    count = (d[b + 0x18] | d[b + 0x19] << 8) & 0x1FFF
                    for r in range(count):
                        base = b + size - (r // 16) * 0x24
                        if self.u16(base - 4) >> (r % 16) & 1:
                            yield b + 0x28 + self.u16(base - 6 - 2 * (r % 16))
                if page == last:
                    break
                page = self.u32(b + 12)


def read_pdb(pdb: Path, root: Path, source: str) -> Library:
    p = _Pdb(pdb.read_bytes())
    lib = Library(source, "rekordbox USB", str(root))
    genres = {p.u32(o): p.text(o + 4) for o in p.rows(1)}
    artists = {p.u32(o + 4): p.text(o + (p.u16(o + 10) if p.u16(o) & 4 else p.d[o + 9])) for o in p.rows(2)}
    albums = {p.u32(o + 12): p.text(o + (p.u16(o + 22) if p.u16(o) & 4 else p.d[o + 21])) for o in p.rows(3)}
    keys = {p.u32(o): p.text(o + 8) for o in p.rows(5)}
    bad = 0
    for o in p.rows(0):
        try:
            s = [p.text(o + p.u16(o + 0x5E + 2 * n)) for n in range(21)]
            i = str(p.u32(o + 0x48))
            lib.tracks[i] = Track(
                source, i, s[17] or s[19], artists.get(p.u32(o + 0x44), ""), albums.get(p.u32(o + 0x40), ""),
                genres.get(p.u32(o + 0x3C), ""), p.u32(o + 0x38) / 100, keys.get(p.u32(o + 0x20), ""),
                p.u16(o + 0x54), p.u16(o + 0x50), p.u16(o + 0x4E), s[16], _usb_path(root, s[20]), s[10],
                _usb_path(root, s[14]))
        except (IndexError, struct.error):
            bad += 1
    if bad:
        lib.warnings.append(f"{bad} damaged track rows were skipped.")
    # (sort order, id, parent, is folder, name)
    nodes = sorted((p.u32(o + 8), str(p.u32(o + 12)), str(p.u32(o)), p.u32(o + 16), p.text(o + 20)) for o in p.rows(7))
    entries = defaultdict(list)
    for o in p.rows(8):
        entries[str(p.u32(o + 8))].append((p.u32(o), str(p.u32(o + 4))))
    names = {n[1]: n[4] for n in nodes}
    parents = {n[1]: n[2] for n in nodes}
    for _, i, _, is_folder, _ in nodes:
        if not is_folder:
            lib.playlists.append(Playlist(tree_path(i, names, parents), [t for _, t in sorted(entries[i])]))
    played = defaultdict(list)
    for o in p.rows(12):
        played[p.u32(o + 4)].append((p.u32(o + 8), str(p.u32(o))))
    for o in p.rows(11):
        lib.history.append(Playlist(p.text(o + 4), [t for _, t in sorted(played[p.u32(o)])]))
    return lib


def read_xml(path: Path, source: str) -> Library:
    """File > Export Collection in xml format."""
    root = ElementTree.parse(path).getroot()
    lib = Library(source, "rekordbox XML", str(path))
    by_location = {}
    for t in root.iterfind("./COLLECTION/TRACK"):
        location = unquote(t.get("Location", "").removeprefix("file://localhost"))
        if len(location) > 2 and location[0] == "/" and location[2] == ":":
            location = location[1:]
        i = t.get("TrackID", "")
        lib.tracks[i] = Track(
            source, i, t.get("Name", ""), t.get("Artist", ""), t.get("Album", ""), t.get("Genre", ""),
            to_float(t.get("AverageBpm")), t.get("Tonality", ""), to_int(t.get("TotalTime")), to_int(t.get("Year")),
            to_int(t.get("PlayCount")), t.get("Comments", ""), location, t.get("DateAdded", ""))
        by_location[t.get("Location", "")] = i

    def walk(node, trail: tuple[str, ...]) -> None:
        for n in node.iterfind("NODE"):
            here = (*trail, n.get("Name", ""))
            if n.get("Type") == "0":
                walk(n, here)
                continue
            keys = [e.get("Key", "") for e in n.iterfind("TRACK")]
            if n.get("KeyType") == "1":  # playlist refers to file locations instead of ids
                keys = [by_location.get(k, "") for k in keys]
            lib.playlists.append(Playlist(" / ".join(here), keys))

    top = root.find("./PLAYLISTS/NODE")
    if top is not None:
        walk(top, ())
    return lib
