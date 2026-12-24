"""Plain data classes shared by every reader."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .keys import to_camelot


@dataclass
class Track:
    source: str
    id: str
    title: str
    artist: str = ""
    album: str = ""
    genre: str = ""
    bpm: float = 0.0
    key: str = ""
    seconds: int = 0
    year: int = 0
    plays: int = 0
    comment: str = ""
    path: str = ""
    added: str = ""
    analysis: str = ""  # rekordbox ANLZ file, when there is one
    only: str = ""  # "older" or "newer" when just those players see this track on the stick

    def __post_init__(self) -> None:
        for name in ("title", "artist", "album", "genre", "key", "comment"):
            setattr(self, name, getattr(self, name).replace("\0", "").strip())

    @property
    def ref(self) -> str:
        return f"{self.source}:{self.id}"

    @property
    def camelot(self) -> str:
        return to_camelot(self.key)

    @property
    def tagged_energy(self) -> int | None:
        """Energy that Mixed In Key (or similar) wrote into the comment field."""
        m = re.search(r"\benergy\s*[:=-]?\s*(10|[1-9])\b", self.comment, re.I)
        return int(m.group(1)) if m else None


@dataclass
class Playlist:
    path: str  # "Folder / Sub folder / Name"
    track_ids: list[str] = field(default_factory=list)


@dataclass
class Library:
    source: str
    app: str
    location: str
    tracks: dict[str, Track] = field(default_factory=dict)
    playlists: list[Playlist] = field(default_factory=list)
    history: list[Playlist] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def tracks_of(self, playlist: Playlist) -> list[Track]:
        return [self.tracks[i] for i in playlist.track_ids if i in self.tracks]


def to_int(value: object) -> int:
    try:
        return int(float(str(value)))
    except (TypeError, ValueError, OverflowError):
        return 0


def to_float(value: object) -> float:
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return 0.0
