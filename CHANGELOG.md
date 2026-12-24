# Changelog

## Next

- Free songs now also come from the albums that artists gave away on Jamendo, among them many Christmas songs.

## 0.6.0

- **Fill an empty pendrive from an Android phone**, without a computer: choose your songs on the page, from the phone or Google
  Drive, ask your AI for a playlist, and save. Only tried on a virtual phone so far.
- **Free songs from the internet:** `find_free_songs` and `get_free_songs` find and download music that may be played at paid
  gigs, from small labels on the Internet Archive. Also onto an empty pendrive, from only a phone.
- [AGENTS.md](AGENTS.md): what an AI agent should ask, when it needs permission, and what to do on each kind of device.
- Android app, test version: saves playlists and songs to the pendrive from the online page. Only tried on a virtual phone.
- Fixed: the online page could wipe an error message before anyone saw it.
- Fixed: adding a playlist to a Serato library failed on Linux and in some places on a Mac. Nothing was damaged.

## 0.5.0

- A Windows program, `DJ-Pendrive.exe`: double click it, no Python or PowerShell. It finds rekordbox and pendrives, connects
  the Claude app or Claude Code, makes a test playlist, and has a Restore button for every backup.
- Playlists can be added to Serato, Traktor and Engine DJ libraries, with backup, check and undo. Only tested with files made
  for the tests.
- `pregig_check` tells whether playlists made here are still complete after a later rekordbox export.
- Backups belong to one pendrive, even when another gets the same drive letter. Going back to a backup can be undone.
- iPhone: choose one folder instead of several files (iOS 18.4 or newer; not yet tested on a real iPhone).
- [docs/PLAYERS.md](docs/PLAYERS.md): how to try a player or phone, and which ones work.

## 0.4.0

- Songs can be copied onto a rekordbox stick, ready to play, with rekordbox's own analysis and cues when they exist.
- An empty FAT32 stick can be filled: a new rekordbox library is made on it.
- `make_gig_usb` does the whole job in one go and counts the songs that are really there.
- `build_set` can use only songs on one stick, and swaps what is missing for the best match.
- Test mode, and a list of backups to go back to.

## 0.3.0

- Playlists made here can be changed, renamed and removed, on the computer and online. Playlists made in rekordbox cannot.
- New phone page: one clear next step, a plain "not on your pendrive yet" or "ready to play", help, and a link and message
  to copy into an AI app.
- Pendrives are recognised by their songs instead of picked from a list, and an old song list is pointed out.
- A save that stopped half way is finished by pressing the button again.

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
