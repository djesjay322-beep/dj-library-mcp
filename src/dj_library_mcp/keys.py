"""Musical key names to Camelot, and harmonic mixing rules."""

from __future__ import annotations

import re

_PITCH = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
NOTES = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]


def from_pitch(pitch: int, minor: bool) -> str:
    """Camelot code for a pitch class (0 = C). C major is 8B and A minor is 8A."""
    relative_major = (pitch + 3) % 12 if minor else pitch % 12
    return f"{(relative_major * 7 + 7) % 12 + 1}{'A' if minor else 'B'}"


def to_camelot(key: str) -> str:
    """Accepts 8A, 08A, Am, A minor, F#m, Gbmaj, and Open Key (1m / 1d). '' if unknown."""
    k = (key or "").strip().replace("\u266f", "#").replace("\u266d", "b")
    m = re.fullmatch(r"0?(1[0-2]|[1-9])\s*([ABab])", k)
    if m:
        return f"{m.group(1)}{m.group(2).upper()}"
    m = re.fullmatch(r"0?(1[0-2]|[1-9])\s*([mdMD])", k)
    if m:
        return f"{(int(m.group(1)) + 6) % 12 + 1}{'A' if m.group(2).lower() == 'm' else 'B'}"
    m = re.fullmatch(r"([A-Ga-g])\s*(#|b|sharp|flat)?\s*[-_]?\s*(.*)", k)
    if not m:
        return ""
    quality = m.group(3).strip()
    if quality in ("M", "") or quality.lower() in ("maj", "major", "dur"):
        minor = False
    elif quality == "m" or quality.lower() in ("min", "minor", "moll"):
        minor = True
    else:
        return ""
    shift = {"#": 1, "sharp": 1, "b": -1, "flat": -1}.get(m.group(2) or "", 0)
    return from_pitch(_PITCH[m.group(1).upper()] + shift, minor)


# (steps round the wheel, same letter) -> (score, name)
_MOVES = {
    (0, True): (1.0, "same key"),
    (1, True): (0.9, "one step up"),
    (11, True): (0.9, "one step down"),
    (0, False): (0.85, "relative major/minor"),
    (2, True): (0.6, "energy lift (+2)"),
    (7, True): (0.55, "semitone lift (+7)"),
    (1, False): (0.45, "diagonal"),
    (11, False): (0.45, "diagonal"),
    (10, True): (0.4, "two steps down"),
}


def key_move(a: str, b: str) -> tuple[float, str]:
    """How well key b follows key a: 1.0 same key, 0.0 a clash, 0.4 when either key is unknown."""
    a, b = to_camelot(a), to_camelot(b)
    if not a or not b:
        return 0.4, "key unknown"
    return _MOVES.get(((int(b[:-1]) - int(a[:-1])) % 12, a[-1] == b[-1]), (0.0, "key clash"))


def bpm_gap(a: float, b: float) -> float:
    """Smallest tempo change in percent, allowing half and double time."""
    if a <= 0 or b <= 0:
        return 100.0
    return min(abs(b * m - a) / a * 100 for m in (0.5, 1, 2))
