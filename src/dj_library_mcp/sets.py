"""Gig profiles and the set builder."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from .keys import bpm_gap, key_move
from .matching import core_title, norm, phonetic
from .model import Library, Track


@dataclass(frozen=True)
class Gig:
    words: tuple[str, ...]  # looked for in playlist names, genres and titles
    shape: str = "party"


GIGS = {
    "wedding": Gig(("wedding", "sangeet", "shaadi", "baraat", "mehndi", "haldi", "reception", "marriage")),
    "bollywood": Gig(("bollywood", "bolly", "hindi", "filmi")),
    "punjabi": Gig(("punjabi", "bhangra", "desi hip hop")),
    "garba": Gig(("garba", "dandiya", "navratri", "gujarati", "gujrati", "raas"), "wave"),
    "kannada": Gig(("kannada", "sandalwood")),
    "south": Gig(("tamil", "telugu", "malayalam", "kuthu", "tollywood", "kollywood", "south indian")),
    "club": Gig(("club", "commercial", "top 40", "dance", "edm", "electro", "mainstream")),
    "house": Gig(("house", "tech house", "boiler", "deep house", "minimal", "underground"), "build"),
    "afro": Gig(("afro", "afrobeats", "amapiano", "afro house"), "build"),
    "techno": Gig(("techno", "trance", "psy", "melodic techno"), "build"),
    "hiphop": Gig(("hip hop", "hiphop", "hip-hop", "rap", "r&b", "rnb", "trap", "urban")),
    "latin": Gig(("latin", "reggaeton", "salsa", "bachata", "dembow", "moombahton")),
    "retro": Gig(("retro", "throwback", "70s", "80s", "90s", "disco", "old school", "oldies", "classics")),
    "newyear": Gig(("new year", "nye", "countdown", "count down")),
    "christmas": Gig(("christmas", "xmas")),
    "chill": Gig(("chill", "lounge", "lofi", "dinner", "cocktail", "sundowner", "acoustic"), "warmup"),
}


def gig_pool(libs: list[Library], gig: str) -> tuple[list[Track], list[str]]:
    """Tracks that fit a gig, judged by playlist name, genre tag or title, and the playlists used."""
    if gig not in GIGS:
        raise LookupError(f"Unknown gig type '{gig}'. Choose from: {', '.join(GIGS)}.")
    word = re.compile(r"\b(?:" + "|".join(re.escape(norm(w)) for w in GIGS[gig].words) + r")\b")
    pool: dict[str, Track] = {}
    used = []
    for lib in libs:
        for p in lib.playlists:
            if word.search(norm(p.path)):
                used.append(f"{lib.source}: {p.path}")
                pool |= {t.ref: t for t in lib.tracks_of(p)}
        pool |= {t.ref: t for t in lib.tracks.values() if word.search(norm(t.genre)) or word.search(norm(t.title))}
    return list(pool.values()), used


# Energy over the night as (position 0-1, level 0-1). Levels are relative to the songs available.
SHAPES = {
    "warmup": ((0, 0.05), (1, 0.55)),
    "build": ((0, 0.2), (0.8, 0.95), (1, 0.9)),
    "peak": ((0, 0.7), (0.5, 0.95), (1, 0.85)),
    "party": ((0, 0.3), (0.35, 0.7), (0.5, 0.6), (0.85, 1.0), (1, 0.75)),
    "wave": ((0, 0.35), (0.2, 0.8), (0.4, 0.45), (0.6, 0.9), (0.75, 0.55), (0.95, 1.0), (1, 0.9)),
    "steady": ((0, 0.6), (1, 0.6)),
    "closing": ((0, 0.9), (0.4, 0.6), (1, 0.2)),
}


def level_at(shape: str, x: float) -> float:
    points = SHAPES[shape]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return points[-1][1]


def song_key(t: Track) -> str:
    return phonetic(core_title(t.title)) or t.ref


def transition_cost(a: Track, b: Track) -> float:
    """0 is a perfect blend; above about 3 the dance floor will notice."""
    gap = bpm_gap(a.bpm, b.bpm)
    cost = 2.5 * (1 - key_move(a.camelot, b.camelot)[0]) + 0.35 * min(gap, 12)
    return cost + (2.5 if gap > 8 else 0)


def build(
    pool: list[Track], count: int, shape: str, energy: Callable[[Track], float | None],
    bpm_start: float = 0, bpm_end: float = 0, must: list[Track] | None = None, width: int = 16,
) -> list[Track]:
    """Beam search for a running order that follows the energy shape with smooth key and tempo moves."""
    must = must or []
    songs: dict[str, Track] = {song_key(t): t for t in reversed(pool)}
    songs |= {song_key(t): t for t in must}
    tracks = list(songs.values())
    count = min(max(count, len(must)), len(tracks))
    if not count:
        return []
    known = sorted(e for t in tracks if (e := energy(t)) is not None) or [5.0]
    middle = known[len(known) // 2]
    level = {t.ref: energy(t) if energy(t) is not None else middle for t in tracks}
    credit = {t.ref: phonetic(re.split(r",|&| x | feat| ft", t.artist)[0]) for t in tracks}
    spot = [i / max(1, count - 1) for i in range(count)]
    want = [known[round(level_at(shape, x) * (len(known) - 1))] for x in spot]
    bpm_end = bpm_end or bpm_start
    bpm_start = bpm_start or bpm_end
    speed = [bpm_start + (bpm_end - bpm_start) * x for x in spot]

    def fit(t: Track, i: int) -> float:
        cost = 0.9 * abs(level[t.ref] - want[i])
        return cost + (0.3 * min(bpm_gap(speed[i], t.bpm), 20) if speed[i] else 0)

    fixed: dict[int, Track] = {}
    for t in must:  # give each requested song the slot that suits it best
        fixed[min((i for i in range(count) if i not in fixed), key=lambda i: fit(t, i))] = t
    reserved = {t.ref for t in must}

    beams: list[tuple[float, tuple[Track, ...]]] = [(0.0, ())]
    for i in range(count):
        choices = [fixed[i]] if i in fixed else [t for t in tracks if t.ref not in reserved]
        fits = {t.ref: fit(t, i) for t in choices}
        nxt = []
        for cost, order in beams:
            used = {t.ref for t in order}
            recent = {credit[t.ref] for t in order[-4:]} - {""}
            for t in choices:
                if t.ref in used:
                    continue
                step = fits[t.ref] + (transition_cost(order[-1], t) if order else 0)
                nxt.append((cost + step + (1.5 if credit[t.ref] in recent else 0), order, t))
        nxt.sort(key=lambda n: n[0])
        beams = [(cost, (*order, t)) for cost, order, t in nxt[:width]]
    return list(beams[0][1])
