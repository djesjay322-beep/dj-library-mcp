import struct

import pytest

from dj_library_mcp import analysis, sets
from dj_library_mcp.keys import bpm_gap, key_move, to_camelot
from dj_library_mcp.matching import SongIndex, core_title, duplicate_groups, phonetic
from dj_library_mcp.model import Track


@pytest.mark.parametrize("name,camelot", [
    ("Am", "8A"), ("C", "8B"), ("8A", "8A"), ("08a", "8A"), ("F#m", "11A"), ("Gbm", "11A"), ("Ebm", "2A"), ("Db", "3B"),
    ("B", "1B"), ("G minor", "6A"), ("Bbmaj", "6B"), ("A\u266dm", "1A"), ("1m", "8A"), ("1d", "8B"), ("6d", "1B"),
    ("12B", "12B"), ("", ""), ("13A", ""), ("Hello", "")])
def test_keys(name, camelot):
    assert to_camelot(name) == camelot


def test_key_moves():
    assert key_move("8A", "9A") == (0.9, "one step up")
    assert key_move("12A", "1A")[1] == "one step up"
    assert key_move("8A", "8B")[1] == "relative major/minor"
    assert key_move("8A", "2A") == (0.0, "key clash")
    assert key_move("", "2A")[1] == "key unknown"


def test_bpm_gap_allows_half_time():
    assert bpm_gap(140, 70) == 0
    assert bpm_gap(100, 105) == pytest.approx(5)
    assert bpm_gap(0, 120) == 100


@pytest.mark.parametrize("a,b", [
    ("Chaiyya Chaiyya", "Chhaiya Chhaiya"), ("Kaala Chashma", "Kala Chasma"), ("Zingaat", "Jhingaat"),
    ("Dilliwaali Girlfriend", "Dilliwali Girlfriend"), ("Nagada Sang Dhol", "Nagaada Sang Dhol")])
def test_spelling_variants(a, b):
    assert phonetic(a) == phonetic(b)


@pytest.mark.parametrize("title,core", [
    ("01 - Tum Hi Ho (Official Video) [DJMaza.com]", "tum hi ho"), ("Dholida - Pagalworld.org", "dholida"),
    ("Yeah ft. Ludacris & Lil' Jon", "yeah"), ("(Remix)", "remix"), ("Dholida-Songspkhero.com", "dholida"),
    ("Y2meta.app - Tari Madh Mithi", "tari madh mithi"), ("DJMaza.com", "djmaza com"), ("24K Magic", "24k magic"),
    ("\u0a97\u0ab0\u0aac\u0acb", "\u0a97\u0ab0\u0aac\u0acb")])
def test_core_title(title, core):
    assert core_title(title) == core


def T(i, title, artist="", bpm=120.0, key="8A", seconds=200, **kw):
    return Track("t", str(i), title, artist, bpm=bpm, key=key, seconds=seconds, **kw)


def verdict(index, *song):
    hits = index.find(*song)
    return hits[0][0] if hits else "missing"


def test_song_index():
    index = SongIndex([
        T(1, "Kala Chashma", "Amar Arshi, Badshah"), T(2, "Work", "Rihanna feat. Drake"),
        T(3, "Work It", "Missy Elliott"),
        T(4, "Chaiyya Chaiyya (From Dil Se)", "Sapna Awasthi"), T(5, "Arijit Singh - Kesariya (DJ X Remix)"),
        T(6, "Club Mix #3 Straight To Work! Masters edition"), T(7, "\u0a97\u0ab0\u0aac\u0acb"),
        T(8, "Who Can It Be Now", "Men At Work")])
    assert verdict(index, "Kaala Chashma", "Badshah") == "owned"
    assert verdict(index, "Kesariya", "Arijit Singh") == "owned"
    assert verdict(index, "Chaiyya Chaiyya", "Sukhwinder Singh") == "likely"
    assert verdict(index, "Down Under", "Masters At Work") == "missing"
    assert verdict(index, "Work", "Masters At Work") == "possible"
    assert verdict(index, "Work", "Rihanna") == "owned"
    assert verdict(index, "Gotilo", "Aditya Gadhvi") == "missing"
    assert verdict(index, "\u0ca8\u0ca8\u0ccd\u0ca8") == "missing"
    assert verdict(index, "") == "missing"


def test_duplicates():
    same, versions = duplicate_groups([
        T(1, "Dholida", "Udit Narayan", seconds=216), T(2, "Dholida - JioSongs.com", "Udit Narayan, Neha", seconds=217),
        T(3, "Baby", "Justin Bieber", seconds=214), T(4, "Baby (Slick Extended Mix)", "Justin Bieber", seconds=250),
        T(5, "Hello", "Adele", seconds=295), T(6, "Hello", "Lionel Richie", seconds=250)])
    assert [[t.id for t in g] for g in same] == [["1", "2"]]
    assert [[t.id for t in g] for g in versions] == [["3", "4"]]


def test_measure(tmp_path, song):
    m = analysis.measure(str(song(tmp_path / "a.wav", 124, 60)), 60, full=True)
    assert min(abs(m.bpm * k - 124) for k in (0.5, 1, 2)) < 1
    assert m.key == "8A"
    assert 1 <= m.energy <= 10


def test_measure_without_ffmpeg(tmp_path, song, monkeypatch):
    f = str(song(tmp_path / "a.wav", 124, 60))
    with_ffmpeg = analysis.measure(f, 60)
    monkeypatch.setattr(analysis.shutil, "which", lambda _: None)
    assert analysis.measure(f, 60).energy == pytest.approx(with_ffmpeg.energy, abs=1)


@pytest.mark.parametrize("masked", [False, True])
def test_phrases(tmp_path, masked):
    def section(tag, header, body):
        return tag + struct.pack(">II", 12 + len(header), 12 + len(header) + len(body)) + header + body

    beats = b"".join(struct.pack(">HHI", n % 4 + 1, 12000, n * 500) for n in range(200))
    dat = section(b"PMAI", b"\0" * 16, b"") + section(b"PQTZ", struct.pack(">III", 0, 0x80000, 200), beats)
    rows = [(1, 1, 1), (2, 33, 2), (3, 65, 5), (4, 129, 6)]
    body = b"".join(struct.pack(">HHH", *r) + b"\0" * 18 for r in rows)
    pssi = bytearray(section(b"PSSI", struct.pack(">IHH6sHHBB", 24, 4, 1, b"", 161, 0, 1, 0), body))
    if masked:
        for n in range(18, len(pssi)):
            pssi[n] ^= (analysis._MASK[(n - 18) % 19] + 4) & 0xFF
    (tmp_path / "ANLZ0000.DAT").write_bytes(dat)
    (tmp_path / "ANLZ0000.EXT").write_bytes(section(b"PMAI", b"\0" * 16, b"") + pssi)
    f = str(tmp_path / "ANLZ0000.DAT")
    assert [p["phrase"] for p in analysis.phrases(f)] == ["intro", "up", "chorus", "outro"]
    assert analysis.mix_points(f) == {"intro_ends": 16.0, "first_chorus": 32.0, "outro_starts": 64.0}
    assert analysis.phrases(str(tmp_path / "none.DAT")) == []


def test_build_set():
    energy = {}
    pool = []
    for n in range(80):
        pool.append(T(n, f"Song number {n:02d}x", f"Artist{n % 20}", bpm=100 + n % 30, key=f"{n % 12 + 1}A"))
        energy[pool[-1].ref] = 1 + n * 9 / 79
    order = sets.build(pool, 20, "build", lambda t: energy[t.ref], must=[pool[40]])
    assert len(order) == len({t.ref for t in order}) == 20
    assert pool[40] in order
    levels = [energy[t.ref] for t in order]
    assert sum(levels[-5:]) > sum(levels[:5]) + 10
    pairs = list(zip(order, order[1:]))
    assert sum(key_move(a.key, b.key)[0] >= 0.85 for a, b in pairs) >= 15
    assert sum(bpm_gap(a.bpm, b.bpm) > 8 for a, b in pairs) <= 2  # the made-up tempos wrap round twice


def test_build_set_edges():
    one = T(1, "Only Song")
    assert sets.build([one, T(2, "Only Song (Remix)")], 10, "party", lambda t: None) == [one]
    assert sets.build([], 10, "party", lambda t: None) == []


@pytest.mark.parametrize("shape", sets.SHAPES)
def test_shapes(shape):
    assert all(0 <= sets.level_at(shape, x / 50) <= 1 for x in range(51))
