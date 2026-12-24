"""Beats and waveforms for a song rekordbox has never analysed, in the files that players read.

The shapes were fitted against songs that rekordbox had analysed; docs/ACCURACY.md has the comparison. The beat grid
assumes one steady tempo, which is right for most club music and wrong for live drummers and old film songs.
"""

from __future__ import annotations

import shutil
import struct
import subprocess
from pathlib import Path

import numpy as np

from .analysis import _NO_WINDOW

RATE = 44100
STEP = 294  # samples per waveform column, 150 columns a second


def _decode(path: str) -> np.ndarray:
    """The whole song, mono, 44.1 kHz."""
    import soundfile

    try:
        with soundfile.SoundFile(path) as f:  # in parts, because a whole song in stereo needs a lot of memory
            rate = f.samplerate
            parts = [b.mean(axis=1) for b in f.blocks(1 << 20, dtype="float32", always_2d=True)]
        y = np.concatenate(parts) if parts else np.zeros(0, np.float32)
        del parts
    except (soundfile.LibsndfileError, OSError):
        if not shutil.which("ffmpeg"):
            raise ValueError(f"{Path(path).name} cannot be opened without ffmpeg.") from None
        run = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe", "-i", path,
                              "-vn", "-ac", "1", "-ar", str(RATE), "-f", "f32le", "-"],
                             capture_output=True, timeout=180, creationflags=_NO_WINDOW, check=False)
        y, rate = np.frombuffer(run.stdout[: len(run.stdout) // 4 * 4], np.float32), RATE
    if len(y) < 5 * rate:
        raise ValueError(f"{Path(path).name} is too short or cannot be decoded.")
    if rate != RATE:
        y = _resample(y, rate)
    return np.concatenate([np.zeros(_delay(path) + STEP, np.float32), y])


def _resample(y: np.ndarray, rate: int) -> np.ndarray:
    """To 44.1 kHz, in parts, because a whole long song needs more memory than a small server has."""
    step = rate / RATE
    count = int(np.ceil(len(y) / step))
    out = np.empty(count, np.float32)
    for a in range(0, count, 1 << 20):
        at = np.arange(a, min(a + (1 << 20), count)) * step
        first = int(at[0])
        near = y[first : int(at[-1]) + 2]
        out[a : a + len(at)] = np.interp(at - first, np.arange(len(near)), near)
    return out


def _delay(path: str) -> int:
    """Samples that rekordbox counts at the start of an mp3 and that other decoders leave out."""
    with open(path, "rb") as f:
        head = f.read(10)
        if head[:3] == b"ID3":
            f.seek(10 + (head[6] << 21 | head[7] << 14 | head[8] << 7 | head[9]))
        else:
            f.seek(0)
        frame = f.read(4096)
    if not path.lower().endswith(".mp3"):
        return 0
    at = max(frame.find(b"Xing", 0, 64), frame.find(b"Info", 0, 64))
    if at < 0:
        return 0
    return 1105 + (1152 if frame[at + 120 : at + 124] == b"LAME" else 0)


def _bands(y: np.ndarray) -> np.ndarray:
    """Peak of the lows, mids and highs in every column."""
    n, block, edge = len(y) // STEP, 256 * STEP, 8 * STEP
    size = 1 << 17  # holds a block with some of its surroundings, so that the seams cannot be seen
    f = np.fft.rfftfreq(size, 1 / RATE)
    padded = np.concatenate([np.zeros(edge, np.float32), y, np.zeros(size, np.float32)])
    out = np.empty((3, n), np.float32)
    for k in range(0, n, 256):
        spectrum = np.fft.rfft(padded[k * STEP : k * STEP + block + 2 * edge], size)
        columns = min(256, n - k)
        for b, (low, high) in enumerate(((0, 200), (200, 2000), (2000, RATE))):
            part = np.fft.irfft(spectrum * ((f >= low) & (f < high)), size)[edge : edge + columns * STEP]
            out[b, k : k + columns] = np.abs(part).reshape(-1, STEP).max(axis=1)
    return out


# --- beats --------------------------------------------------------------------------------------


def beat_grid(y: np.ndarray, hint: float = 0) -> tuple[float, float, float]:
    """(tempo, time of the first downbeat in seconds, how sure from 0 to 1) assuming a steady tempo."""
    hop, size = 128, 1024
    n = (len(y) - size) // hop
    window = np.hanning(size).astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(y, size)[::hop][:n]
    parts = []
    for start in range(0, n, 8192):
        s = np.log1p(20 * np.abs(np.fft.rfft(frames[start : start + 8192] * window, axis=1)))
        parts.append(np.stack([s[:, 1:6].mean(1), s[:, 6:60].mean(1), s[:, 60:].mean(1)]))
    levels = np.concatenate(parts, axis=1)
    rise = np.maximum(np.diff(levels, axis=1, prepend=levels[:, :1]), 0)
    fps = RATE / hop
    rise /= rise.std(axis=1, keepdims=True) + 1e-6
    onset = rise[0] * 1.5 + rise[1] * 0.7 + rise[2] * 0.7
    onset = np.maximum(onset - np.convolve(onset, np.ones(int(fps)) / int(fps), "same"), 0)
    padded = 1 << int(np.ceil(np.log2(2 * len(onset))))
    f = np.fft.rfft(onset, padded)
    ac = np.fft.irfft(np.abs(f) ** 2)[: len(onset)] / (np.arange(len(onset), 0, -1) + fps)
    bpms = np.arange(70, 180, 0.05)
    lags, grid = 60 * fps / bpms, np.arange(len(ac))
    score = sum(w * np.interp(lags * k, grid, ac) for k, w in
                ((1, 1), (2, 1), (4, 1), (8, .8), (16, .6), (32, .4)) if k * lags.max() < len(ac))
    score = score * np.exp(-0.5 * (np.log2(bpms / 118) / 0.7) ** 2)
    if hint:
        near = np.min([np.abs(bpms / (hint * m) - 1) for m in (0.5, 1, 2)], axis=0) < 0.02
        score = np.where(np.abs(bpms / hint - 1) < 0.02, score * 4, np.where(near, score, 0))
    best = float(bpms[int(np.argmax(score))])
    # Tune the tempo over the whole song: the right one keeps every beat on a hit from start to end.
    times = np.arange(len(onset)) / fps
    use = onset > 0
    times, weight = times[use], onset[use]

    def pull(bpm: float) -> complex:
        phase = 2j * np.pi * times * bpm / 60
        return complex(np.dot(weight, np.exp(phase)) + 0.5 * np.dot(weight, np.exp(2 * phase)))

    for span, step in ((0.4, 0.02), (0.03, 0.002)):
        options = np.arange(best - span, best + span + step / 2, step)
        best = float(options[int(np.argmax([abs(pull(b)) for b in options]))])
    if abs(best - round(best)) < 0.08:  # nearly all produced music has a round tempo
        best = float(round(best))
    period = 60 / best
    folded, _ = np.histogram(times % period, bins=np.linspace(0, period, 201), weights=weight)
    smooth = np.convolve(np.tile(folded, 3), np.hanning(9), "same")[200:400]
    at = int(np.argmax(smooth))
    sure = float(smooth.max() / (smooth.mean() + 1e-9))
    # Hi-hats between the beats can be louder than the beat, so let the bass drum decide between the two.
    kick, _ = np.histogram(np.arange(n) / fps % period, bins=np.linspace(0, period, 201), weights=rise[0])
    kick = np.convolve(np.tile(kick, 3), np.hanning(15), "same")[200:400]
    if kick[(at + 100) % 200] > 1.3 * kick[at] and smooth[(at + 100) % 200] > 0.25 * smooth[at]:
        near = [(at + 100 + k) % 200 for k in range(-12, 13)]
        at = max(near, key=lambda k: smooth[k])
    offset = (at + 0.5) / 200 * period + size / 2 / RATE - 0.004
    beats = np.arange(offset % period, len(y) / RATE, period)
    low = np.interp(beats, np.arange(n) / fps, np.convolve(rise[0], np.hanning(15), "same"))
    first = int(np.argmax([low[k::4].mean() if len(low) > k + 4 else 0 for k in range(4)]))
    return round(best, 2), float(beats[0] + first * period), min(1.0, sure / 8)


# --- the files ----------------------------------------------------------------------------------

_LEVEL = [np.array(v) for v in (
    ([0, .032, .165, .476, .909, 1.286, 1.5], [0, 10, 30, 60, 90, 120, 127]),
    ([0, .106, .323, .66, .99, 1.323, 1.5], [0, 10, 30, 60, 90, 120, 127]),
    ([0, .275, .496, .763, 1.023, 1.398, 1.5], [0, 10, 30, 60, 90, 120, 127]))]


def _tag(name: str, head: bytes, body: bytes) -> bytes:
    return name.encode() + struct.pack(">2I", 12 + len(head), 12 + len(head) + len(body)) + head + body


def _columns(a: np.ndarray, n: int, how) -> np.ndarray:
    edges = np.linspace(0, len(a), n + 1).astype(int)
    return np.array([how(a[i : max(j, i + 1)]) for i, j in zip(edges, edges[1:])])


# How rekordbox's overviews follow from the detailed waveform: height, whiteness, lows, mids, highs, plus a constant.
_HEIGHT = (.5663, -.5499, .1335, -.0168, .0151, 3.82)
_SHADE = (-.0451, .0415, -.0191, -.0047, .0126, 4.833)
_TINY = (.0442, -.467, .0933, .0154, .0159, 5.272)
_COLORED = ((2.9876, .4411, .0442, .0544, .0171, 20.79), (-2.8776, -1.629, .0443, .1319, -.0246, 220.26),
            (1.2833, -2.4781, .7046, .0669, -.0276, 9.153), (1.2515, -2.3422, .909, -.2764, -.0478, 6.195),
            (.7074, 1.6312, -.1068, .6332, -.0257, -13.594), (.3523, .0331, .0203, -.017, .6717, 4.179))
_THREE = ((-.0169, -1.0338, .3875, .0652, .0658, 8.583), (.0063, .2791, .004, .5737, -.0305, 1.773),
          (-.1751, .9684, .0904, .2087, .6102, 1.566))


def files(y: np.ndarray, bpm: float, first: float) -> dict[str, bytes]:
    n = len(y) // STEP
    peak = np.abs(y[: n * STEP]).reshape(-1, STEP).max(axis=1)
    height = np.clip(np.round(16.3 * peak**2), 0, 31).astype(np.uint8)
    three = np.array([np.interp(b, *level) for b, level in zip(_bands(y), _LEVEL)]).T
    ones = np.column_stack([three, np.ones(n)])

    def shade(low: float, mid: float, high: float, base: float) -> np.ndarray:
        return np.clip(np.round(ones @ np.array([low, mid, high, base])), 0, 7).astype(np.uint16)

    white = shade(-.0677, .0386, .0145, 5.49).astype(np.uint8)
    color = (shade(.0898, -.0539, -.0147, 2.34) << 13 | shade(-.0411, .0496, -.0084, 4.05) << 10
             | shade(-.0364, .0079, .0541, 5.47) << 7 | height.astype(np.uint16) << 2)
    bands = three.astype(np.uint8)

    period = 60 / bpm
    start = first % period
    beats = np.arange(start, len(y) / RATE, period)
    lead = round((first - start) / period)
    grid = b"".join(struct.pack(">2HI", (k - lead) % 4 + 1, round(bpm * 100), round(b * 1000))
                    for k, b in enumerate(beats))
    detail = np.column_stack([height, white, three]).astype(np.float64)

    def overview(n: int, how, fits, top: int) -> np.ndarray:
        x = np.column_stack([_columns(detail, n, how), np.ones(n)])
        quiet = x[:, 0:1] + x[:, 2:5].max(axis=1, keepdims=True) < 1
        return np.where(quiet, 0, np.clip(np.round(x @ np.array(fits).T), 0, top)).astype(np.uint8)

    def p90(a: np.ndarray) -> np.ndarray:
        return np.percentile(a, 90, axis=0)

    small = overview(400, lambda a: np.sqrt((a**2).mean(0)), [_HEIGHT], 31)
    preview = (overview(400, p90, [_SHADE], 7) << 5 | small).tobytes()
    tiny = overview(100, p90, [_TINY], 15).tobytes()
    most, high = lambda a: a.max(0), p90
    colored = np.column_stack([overview(1200, h, [fit], 255) for h, fit in
                               zip((most, most, most, high, most, high), _COLORED)])
    over = overview(1200, lambda a: a.mean(0), _THREE, 127)

    def cues(tag: str, hot: int) -> bytes:
        return _tag(tag, struct.pack(">3I", hot, 0, 0xFFFFFFFF) if tag == "PCOB" else struct.pack(">2I", hot, 0), b"")

    wide = struct.pack(">I", 0x960000)
    return {
        "DAT": _wrap(_tag("PVBR", b"\0" * 4, b"\0" * 1604), _tag("PQTZ", struct.pack(">3I", 0, 0x80000, len(beats)),
                     grid), _tag("PWAV", struct.pack(">2I", 400, 0x10000), preview),
                     _tag("PWV2", struct.pack(">2I", 100, 0x10000), tiny), cues("PCOB", 1), cues("PCOB", 0)),
        "EXT": _wrap(_tag("PWV3", struct.pack(">2I", 1, n) + wide, (white << 5 | height).tobytes()),
                     cues("PCOB", 1), cues("PCOB", 0), cues("PCO2", 1), cues("PCO2", 0),
                     _tag("PWV5", struct.pack(">3I", 2, n, 0x960305), color.astype(">u2").tobytes()),
                     _tag("PWV4", struct.pack(">3I", 6, 1200, 0), colored.tobytes())),
        "2EX": _wrap(_tag("PWV7", struct.pack(">2I", 3, n) + wide, bands.tobytes()),
                     _tag("PWV6", struct.pack(">2I", 3, 1200), over.tobytes()),
                     _tag("PWVC", b"\0\0", struct.pack(">3H", 0x66, 0x9C, 0x6B))),
    }


def _wrap(*sections: bytes) -> bytes:
    body = b"".join(sections)
    return b"PMAI" + struct.pack(">2I", 28, 28 + len(body)) + b"\0" * 16 + body


def analyse(path: str, bpm: float = 0) -> tuple[dict[str, bytes], float, float]:
    """Analysis files (still without the song's place on the stick), the tempo, and how sure that is (0 to 1)."""
    y = _decode(path)
    tempo, first, sure = beat_grid(y, bpm)
    return files(y, tempo, first), tempo, sure
