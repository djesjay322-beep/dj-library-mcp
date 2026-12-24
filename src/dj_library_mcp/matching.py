"""Song title matching that copes with messy file names and Indian-language spellings."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from pathlib import PurePosixPath

from rapidfuzz import fuzz

from .model import Track

_SITE = re.compile(
    r"[-_\s]*[\[(]?\b(?:www\.)?\w+\.(?:com|net|in|info|org|fm|pk|se|io|co|me|app|cc|mobi)\b[\])]?", re.I)
_BRACKETS = re.compile(r"[\(\[\{].*?[\)\]\}]")
_FEAT = re.compile(r"\b(?:feat|ft|featuring)\b\.?.*$", re.I)
_VERSION = re.compile(
    r"\b(remix|rmx|mix|edit|mashup|mash up|bootleg|flip|refix|rework|remake|version|vip|dub|extended|"
    r"acoustic|unplugged|lofi|lo fi|reprise|live|instrumental|acapella|slowed|cover|club|sad|female|male)\b"
)
_NOISE = re.compile(
    r"\b(official|video|audio|lyrics?|lyrical|full|song|hd|hq|4k|\d+ ?kbps|kbps|original mix|"
    r"original|explicit|clean|intro|outro|dirty)\b"
)


def norm(text: str) -> str:
    """Lower case, no accents, no punctuation. Keeps other scripts instead of deleting them."""
    text = (text or "").replace("'", "").replace("\u2019", "").replace("&", " and ")
    latin = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    if re.search(r"[a-z0-9]", latin):
        return " ".join(re.sub(r"[^a-z0-9]+", " ", latin).split())
    folded = unicodedata.normalize("NFC", text).casefold()
    return " ".join("".join(c if unicodedata.category(c)[0] in "LMN" else " " for c in folded).split())


def phonetic(text: str) -> str:
    """Collapse common transliteration variants: 'Chaiyya Chaiyya' and 'Chhaiya Chhaiya' become equal."""
    s = norm(text)
    for a, b in (("aa", "a"), ("ee", "i"), ("oo", "u"), ("ou", "u"), ("ph", "f"), ("ck", "k"), ("q", "k"),
                 ("w", "v"), ("z", "j"), ("y", "i"), ("x", "ks"), ("c", "k"), ("h", ""), (" ", "")):
        s = s.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", s)


def core_title(title: str) -> str:
    """The song's own name, without track numbers, site tags, brackets, 'feat.' or 'official video'."""
    t = _SITE.sub(" ", title or "")
    t = re.sub(r"^[\s-]*(\d{1,3}\s*[-._)#]+\s*)?", "", t if norm(t) else title or "")
    bare = _FEAT.sub("", _BRACKETS.sub(" ", t))
    if not norm(bare):
        bare = t
    return " ".join(_NOISE.sub(" ", norm(bare)).split()) or norm(bare)


def version_of(title: str) -> str:
    """Names the remix or edit, so it is not taken for a plain duplicate. '' for the original."""
    parts = [norm(p) for p in re.findall(r"[\(\[\{](.*?)[\)\]\}]", title or "")]
    parts += [norm(p) for p in re.split(r"\s[-|]\s", title or "")[1:]]
    found = [_NOISE.sub(" ", p) for p in parts if _VERSION.search(_NOISE.sub(" ", p))]
    if not found and _VERSION.search(core_title(title)):
        found = [core_title(title)]
    return " ".join(" ".join(found).split())


def _words(text: str) -> set[str]:
    skip = {"and", "the", "dj", "feat", "ft", "featuring", "vs", "mc", "at", "of", "in", "on", "to", "a", "my", "is"}
    return {phonetic(w) for w in norm(text).split() if w not in skip and len(w) > 1} - {""}


def artists_overlap(a: str, b: str, ignore: str = "") -> bool:
    """Do two artist credits share a name? Words in `ignore` (the song title) do not count."""
    skip = _words(ignore)
    wa, wb = _words(a) - skip or _words(a), _words(b) - skip
    if wa & wb:
        return True
    return any(fuzz.ratio(x, y) >= 86 for x in wa for y in wb if len(x) > 4 and len(y) > 4)


@dataclass
class _Entry:
    track: Track
    core: str
    text: str
    text_ph: str
    forms: list[str]  # phonetic spellings of the title and of each part of "Artist - Song"


class SongIndex:
    """Answers 'do I already have this song?' across any number of libraries."""

    def __init__(self, tracks: list[Track]):
        self.entries = []
        for t in tracks:
            text = " ".join((t.title, t.artist, PurePosixPath(t.path.replace("\\", "/")).stem))
            core = core_title(t.title)
            forms = {phonetic(core_title(s)) for s in re.split(r"\s[-|~]\s|\|", t.title)} | {phonetic(core)}
            self.entries.append(_Entry(t, core, norm(text), phonetic(text), sorted(forms - {""})))

    def find(self, title: str, artist: str = "") -> list[tuple[str, Track]]:
        """Matches as (verdict, track), strongest first.

        owned: title and artist match. likely: same distinctive title, different or no artist credit.
        possible: similar or contained title, worth a look.
        """
        core = core_title(title)
        ph = phonetic(core)
        if not ph:
            return []
        word = re.compile(r"(?<!\w)" + re.escape(core) + r"(?!\w)")
        found: dict[str, list[Track]] = {"owned": [], "likely": [], "possible": []}
        for e in self.entries:
            exact = core == e.core or ph in e.forms
            inside = bool(word.search(e.text)) or (len(ph) >= 7 and ph in e.text_ph)
            close = len(ph) >= 5 and any(abs(len(ph) - len(f)) <= 3 and fuzz.ratio(ph, f) >= 85 for f in e.forms)
            if not (exact or inside or close):
                continue
            # A short title such as "Work" turns up inside many others, so there it has to be the whole title.
            distinct = exact or close or len(ph) >= 5
            same_artist = distinct and bool(artist) and artists_overlap(artist, e.text, core)
            if same_artist or (exact and not artist):
                found["owned"].append(e.track)
            elif exact and (len(ph) >= 8 or not e.track.artist):
                found["likely"].append(e.track)
            elif distinct or artists_overlap(artist, e.text, core):
                found["possible"].append(e.track)
        return [(verdict, t) for verdict, tracks in found.items() for t in tracks]

def duplicate_groups(tracks: list[Track]) -> tuple[list[list[Track]], list[list[Track]]]:
    """(likely duplicates, different versions of one song)."""
    buckets: dict[str, list[Track]] = defaultdict(list)
    for t in tracks:
        key = phonetic(core_title(t.title))
        if len(key) >= 3:
            buckets[key].append(t)
    same, versions = [], []
    for bucket in buckets.values():
        for song in _group(bucket, _same_song):
            copies = _group(song, _same_recording)
            same += [c for c in copies if len(c) > 1]
            if len(copies) > 1:
                versions.append([c[0] for c in copies])
    return same, versions


def _group(tracks: list[Track], alike) -> list[list[Track]]:
    groups: list[list[Track]] = []
    for t in tracks:
        home = next((g for g in groups if alike(g[0], t)), None)
        if home is None:
            groups.append([t])
        else:
            home.append(t)
    return groups


def _same_song(a: Track, b: Track) -> bool:
    if a.artist and b.artist:
        if artists_overlap(a.artist, f"{b.artist} {b.title}") or artists_overlap(b.artist, a.title):
            return True
    elif norm(a.title) == norm(b.title):
        return True
    return bool(a.seconds and b.seconds and a.seconds == b.seconds)


def _same_recording(a: Track, b: Track) -> bool:
    va, vb = version_of(a.title), version_of(b.title)
    if va != vb and fuzz.token_sort_ratio(va, vb) < 85:
        return False
    return not (a.seconds and b.seconds) or abs(a.seconds - b.seconds) <= 4
