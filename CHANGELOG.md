# Changelog

## 0.2.0

- Online version (`--web`): any AI app that supports online MCP servers can make playlists, and a private page puts them
  on the stick from a phone or computer. Not yet tested on a real phone.
- `DJ_LIBRARY_NO_MUSIC=1` works on a copy of a stick's library without the music, for an AI with its own computer.
- `build_set` leaves out songs that only older or only newer players would show.
- Shorter backup folder names, which could be too long for Windows.

## 0.1.0

First version.

- Reads rekordbox (database, USB sticks in both formats, XML), Serato, Traktor, Engine DJ, VirtualDJ and plain folders.
- Search, statistics, duplicates, owned/missing checks, gig readiness and pre-gig checks.
- Set building by key, tempo and energy, with mix points from rekordbox phrase analysis.
- Measures energy, tempo and key from the audio.
- Adds playlists to rekordbox USB sticks in both formats, with backup and undo (not yet confirmed on a real player).
- Saves sets as M3U8, rekordbox XML, Serato crate or CSV, and buy lists as CSV.
- Optional Beatport search through the official API (not yet tested with a live account).
