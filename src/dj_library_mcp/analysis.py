"""Measure energy, tempo and key from the audio, and read rekordbox phrase data for mix points."""

from __future__ import annotations

import shutil
import struct
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .keys import from_pitch

RATE = 11025
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def decode(path: str, start: float, seconds: float) -> np.ndarray:
    """Mono audio at 11 kHz. Uses ffmpeg when installed (all formats), otherwise libsndfile."""
    if shutil.which("ffmpeg"):
        run = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe",
             "-ss", f"{start:.2f}", "-t", f"{seconds:.2f}", "-i", path,
             "-vn", "-ac", "1", "-ar", str(RATE), "-f", "f32le", "-"],
            capture_output=True, timeout=60, creationflags=_NO_WINDOW, check=False)
        if run.stdout:
            return np.frombuffer(run.stdout[: len(run.stdout) // 4 * 4], np.float32)
    import soundfile

    with soundfile.SoundFile(path) as f:
        f.seek(min(int(start * f.samplerate), max(0, f.frames - 1)))
        audio = f.read(int(seconds * f.samplerate), dtype="float32", always_2d=True).mean(axis=1)
        rate = f.samplerate
    # Average down before resampling, which is enough of a low-pass for these measurements.
    step = max(1, rate // RATE)
    audio = audio[: len(audio) // step * step].reshape(-1, step).mean(axis=1)
    at = np.arange(0, len(audio), rate / step / RATE)
    return np.interp(at, np.arange(len(audio)), audio).astype(np.float32)


def _spectrogram(y: np.ndarray, size: int, hop: int) -> np.ndarray:
    if len(y) < size:
        y = np.pad(y, (0, size - len(y)))
    frames = np.lib.stride_tricks.sliding_window_view(y, size)[::hop]
    return np.abs(np.fft.rfft(frames * np.hanning(size), axis=1)).astype(np.float32)


# What the energy score listens to: (name, average, spread, weight). See docs/ACCURACY.md.
_ENERGY = (
    ("loudness", -8.62, 2.46, 0.168),
    ("treble", 0.619, 0.184, 0.347),
    ("bass_punch", 0.317, 0.073, 0.046),
    ("mid_punch", 0.263, 0.040, 0.147),
    ("treble_punch", 0.176, 0.039, 0.009),
    ("bass_share", -0.241, 0.193, 0.434),
    ("dynamics", 3.40, 1.63, 0.229),
    ("bpm", 122.9, 14.07, 0.107),
)


def features(y: np.ndarray, bpm: float = 0) -> dict[str, float]:
    s = _spectrogram(y, 1024, 512)
    log = np.log1p(s)
    rise = np.maximum(np.diff(log, axis=0), 0) if len(log) > 1 else np.zeros_like(log)
    freqs = np.fft.rfftfreq(1024, 1 / RATE)
    bass, treble = (freqs >= 20) & (freqs < 150), freqs >= 2000
    mid = ~bass & ~treble & (freqs > 0)
    quarter = RATE // 4
    blocks = y[: max(1, len(y) // quarter) * quarter]
    levels = np.sqrt((blocks.reshape(-1, quarter) ** 2).mean(axis=1)) if len(y) >= quarter else np.zeros(1)
    return {
        "loudness": float(20 * np.log10(np.sqrt(np.mean(y**2)) + 1e-4)),
        "treble": float(log[:, treble].mean()),
        "bass_punch": float(rise[:, bass].mean()),
        "mid_punch": float(rise[:, mid].mean()),
        "treble_punch": float(rise[:, treble].mean()),
        "bass_share": float(np.log10(((s[:, bass] ** 2).sum() + 1e-6) / ((s**2).sum() + 1e-6))),
        "dynamics": float((20 * np.log10(levels + 1e-4)).std()),
        "bpm": min(max(bpm or 120.0, 80.0), 150.0),
    }


def energy_score(f: dict[str, float]) -> float:
    """1 (calm) to 10 (peak). Good for ordering songs, less so as an absolute number."""
    raw = 6.92 + sum(w * float(np.clip((f[name] - mean) / spread, -4, 3)) for name, mean, spread, w in _ENERGY)
    return round(min(10.0, max(1.0, raw)), 1)

def tempo(y: np.ndarray, low: float = 70, high: float = 180) -> float:
    """Tempo from the spacing of note starts. Half or double time is possible, as with any detector."""
    hop = 64
    fps = RATE / hop
    log = np.log1p(10 * _spectrogram(y, 512, hop))
    onset = np.maximum(np.diff(log, axis=0), 0).mean(axis=1)
    if len(onset) < fps * 8 or onset.std() < 1e-6:
        return 0.0
    onset = onset - np.convolve(onset, np.ones(int(fps)) / int(fps), "same")
    n = 1 << int(np.ceil(np.log2(2 * len(onset))))
    ac = np.fft.irfft(np.abs(np.fft.rfft(onset, n)) ** 2)[: len(onset)]
    ac = ac / (np.arange(len(onset), 0, -1) + fps)
    bpms = np.arange(low, high, 0.1)
    lags = 60 * fps / bpms
    grid = np.arange(len(ac))
    # A real beat also repeats after 2, 4 and 8 beats; the long lags make the result precise.
    score = sum(w * np.interp(lags * k, grid, ac) for k, w in ((1, 1.0), (2, 1.0), (4, 1.0), (8, 0.7), (16, 0.5)))
    score = score * np.exp(-0.5 * (np.log2(bpms / 118) / 0.75) ** 2)
    return round(float(bpms[int(np.argmax(score))]), 1)


# Note profiles for electronic dance music (Faraldo et al., 2016)
_MAJOR = np.array([.1652, .0475, .0829, .0669, .0999, .0927, .0529, .1316, .0522, .0744, .0694, .0643])
_MINOR = np.array([.1724, .0534, .0761, .1004, .0562, .0853, .0498, .1345, .0746, .0500, .0919, .0555])


def musical_key(y: np.ndarray) -> str:
    """Camelot key from the balance of the twelve notes (profile matching)."""
    size = 8192
    s = _spectrogram(y, size, 4096)
    freqs = np.fft.rfftfreq(size, 1 / RATE)
    peaks = np.zeros_like(s)  # keep tones, drop drums and noise
    middle = s[:, 1:-1]
    peaks[:, 1:-1] = middle * ((middle > s[:, :-2]) & (middle >= s[:, 2:]))
    peaks = np.maximum(peaks - np.median(s, axis=1, keepdims=True), 0)
    use = (freqs > 30) & (freqs < 2500)
    strength = (peaks / (peaks.max(axis=1, keepdims=True) + 1e-9)).mean(axis=0)[use]
    note = 12 * np.log2(freqs[use] / 440) + 69
    in_tune = np.cos(np.pi * (note - np.round(note))) ** 2
    chroma = np.bincount(np.round(note).astype(int) % 12, weights=strength * in_tune, minlength=12)
    if chroma.std() < 1e-9:
        return ""
    # Dance music is mostly minor, hence the small bonus.
    best = max((float(np.corrcoef(np.roll(profile, p), chroma)[0, 1]) + (0.2 if minor else 0), p, minor)
               for minor, profile in ((False, _MAJOR), (True, _MINOR)) for p in range(12))
    return from_pitch(best[1], best[2])


@dataclass
class Measured:
    energy: float
    bpm: float = 0.0
    key: str = ""


def measure(path: str, seconds: int, bpm: float = 0, full: bool = False) -> Measured:
    """Energy alone needs 40 s of audio; full=True also measures tempo and key from up to 150 s."""
    length = seconds or 240
    take = min(150 if full else 40, length)
    y = decode(path, max(0.0, min(length * (0.15 if full else 0.3), length - take)), take)
    if len(y) < RATE * 2:
        raise ValueError("could not decode enough audio")
    if not full:
        return Measured(energy_score(features(y, bpm)))
    found = tempo(y[: RATE * 90])
    middle = y[int(len(y) * 0.2) :][: RATE * 40]
    return Measured(energy_score(features(middle, bpm or found)), found, musical_key(y))

# --- rekordbox phrase analysis -------------------------------------------------------------

_MASK = bytes.fromhex("CBE1EEFAE5EEADEEE9D2E9EBE1E9F3E8E9F4E1")
_PHRASES = {
    1: {1: "intro", 2: "up", 3: "down", 5: "chorus", 6: "outro"},
    2: {1: "intro", **dict.fromkeys(range(2, 8), "verse"), 8: "bridge", 9: "chorus", 10: "outro"},
    3: {1: "intro", **dict.fromkeys(range(2, 8), "verse"), 8: "bridge", 9: "chorus", 10: "outro"},
}


def _sections(data: bytes):
    if data[:4] != b"PMAI":
        return
    pos = struct.unpack_from(">I", data, 4)[0]
    while pos + 12 <= len(data):
        size = struct.unpack_from(">I", data, pos + 8)[0]
        if size < 12:
            return
        yield data[pos : pos + 4], data[pos : pos + size]
        pos += size


def phrases(analysis_file: str) -> list[dict[str, object]]:
    """[{'phrase', 'start', 'end'}] in seconds from rekordbox's own analysis. [] if there is none."""
    if not analysis_file:
        return []
    dat = Path(analysis_file)
    ext = dat.with_suffix(".EXT")
    if not dat.exists() or not ext.exists():
        return []
    beats: list[float] = []
    for tag, body in _sections(dat.read_bytes()):
        if tag == b"PQTZ":
            count = struct.unpack_from(">I", body, 20)[0]
            beats = [struct.unpack_from(">I", body, 24 + 8 * n + 4)[0] / 1000 for n in range(count)]
    for tag, body in _sections(ext.read_bytes()):
        if tag != b"PSSI" or not beats:
            continue
        count = struct.unpack_from(">H", body, 16)[0]
        plain = bytearray(body)
        if struct.unpack_from(">H", body, 18)[0] not in _PHRASES:  # masked since rekordbox 6
            for n in range(18, len(plain)):
                plain[n] ^= (_MASK[(n - 18) % 19] + count) & 0xFF
        names = _PHRASES.get(struct.unpack_from(">H", plain, 18)[0])
        if not names:
            return []

        def at(beat: int) -> float:
            return round(beats[min(max(beat, 1), len(beats)) - 1], 1)

        rows = [struct.unpack_from(">HHH", plain, 32 + 24 * n) for n in range(count)]
        ends = [r[1] for r in rows[1:]] + [struct.unpack_from(">H", plain, 26)[0]]
        return [{"phrase": names.get(kind, "other"), "start": at(beat), "end": at(end)}
                for (_, beat, kind), end in zip(rows, ends)]
    return []


def mix_points(analysis_file: str) -> dict[str, float]:
    """Where to bring the next song in, and where to start mixing this one out."""
    ps = phrases(analysis_file)
    if not ps:
        return {}
    out: dict[str, float] = {}
    first_main = next((p for p in ps if p["phrase"] != "intro"), None)
    if ps[0]["phrase"] == "intro" and first_main:
        out["intro_ends"] = first_main["start"]
    first_chorus = next((p for p in ps if p["phrase"] == "chorus"), None)
    if first_chorus:
        out["first_chorus"] = first_chorus["start"]
    tail = len(ps)
    while tail and ps[tail - 1]["phrase"] == "outro":
        tail -= 1
    if 0 < tail < len(ps):
        out["outro_starts"] = ps[tail]["start"]
    return out
