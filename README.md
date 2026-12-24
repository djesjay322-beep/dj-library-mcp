# DJ Library MCP

Ask your AI assistant about your DJ library. It reads **rekordbox, Serato, Traktor, Engine DJ, VirtualDJ**, USB sticks and
plain music folders, and helps you get ready for a gig:

- "Build me a 90 minute garba set that rises and falls, and skip what I played last time."
- "Which of these 40 wedding songs am I missing? Make me a buy list."
- "What mixes well out of this track?"
- "Make me a 40 minute Bollywood set and put it on my pendrive."
- "Check my USB stick before tonight."
- "Find me 20 free house songs that I may play at a gig, and put them on my pendrive."
- "I just bought these. Do I already have any of them?"

It works with Claude Code, Claude Desktop and any other app that supports the
[Model Context Protocol](https://modelcontextprotocol.io).

## Paste this into your AI

> Read https://github.com/djesjay322-beep/dj-library-mcp/blob/main/AGENTS.md and follow it. Ask me what I need, one question
> at a time: my device, my DJ software, where my songs are, and the gig. Ask before you open my Google Drive, copy songs,
> install anything or write to my pendrive. Then make my playlist.

Your AI needs to be able to open web pages and use MCP. [AGENTS.md](AGENTS.md) tells it the rest.

## How it works, in short

1. Plug in your rekordbox pendrive.
2. Tell your AI what you are playing. It builds a playlist from the songs on the pendrive and shows it to you.
3. It saves the playlist. Eject the pendrive, plug it into the player, open **Playlists**, and play.

Want to do it from your phone? See the [online version](#online-version-for-phones-and-any-ai-app).

**Good to know:** it works with songs you already have, on the pendrive or on the computer. It tells you which songs you
are missing and makes a list with store links. You buy them yourself. It can also download music that is free to play at
gigs, see [free songs](#free-songs). It never buys music, and never takes it from video or streaming sites.

## Your library is safe

- **It can only add songs and playlists to a rekordbox USB stick, and change or remove playlists it added.** It can also add a
  playlist to a Serato, Traktor or Engine DJ library. Your music, tags, cues and own playlists stay as they are. See
  [below](#putting-a-playlist-on-a-usb-stick).
- Nothing else edits, moves or deletes music, playlists, cues or tags.
- For reading, DJ databases are copied to a temporary folder, so the originals are not locked.
- Exported sets are saved as **new** files in their own folder, `DJ Library MCP` in your home folder. Existing files are
  never overwritten.
- It only downloads songs whose licence allows it, and only when you ask.
- It runs on your computer (or your own server, if you choose the online version) and collects nothing. The assistant you use does see the track names it asks for. Only the
  free song search and the optional Beatport search go online.

## What it reads

| App | What is read | Tested with |
| --- | --- | --- |
| rekordbox 6 / 7 | Tracks, playlists, history, phrase analysis | A real rekordbox 7 library on Windows |
| rekordbox USB sticks | Both formats: `export.pdb` (older players) and OneLibrary (newer players) | Two real sticks, 3,600 tracks |
| rekordbox XML | Tracks, playlists | Files made for the tests |
| Serato DJ | `database V2`, crates | Files made for the tests |
| Traktor Pro | `collection.nml` | Files made for the tests |
| Engine DJ | `m.db`, playlists | Files made for the tests |
| VirtualDJ | `database.xml`, playlists, My Lists | Files made for the tests |
| Folders and USB drives | Tags of mp3, wav, flac, m4a, aac, aiff, ogg, opus | Files made for the tests |

If you use Serato, Traktor, Engine DJ or VirtualDJ, please try it and report what works. Smart playlists are named but
their contents are not listed.

## Install

### Windows, without typing anything

1. Download **DJ-Pendrive.exe** from the [latest release](https://github.com/djesjay322-beep/dj-library-mcp/releases/latest).
2. Double click it. Windows may warn you, because the program is not signed: choose **More info**, then **Run anyway**.
3. A window shows your pendrives. Press **Connect the Claude app** or **Connect Claude Code**, and restart that app.

The same window puts a test playlist on a pendrive and restores backups. For other AI apps, use the full path of the
program with `--mcp` as the command.

### With Python (Windows, Mac, Linux)

You need [Python 3.11 or newer](https://www.python.org/downloads/). [ffmpeg](https://ffmpeg.org/download.html) is
optional: it is needed to measure m4a and aac files.

**Windows** (PowerShell)

```powershell
py -m pip install --user pipx
py -m pipx install https://github.com/djesjay322-beep/dj-library-mcp/archive/refs/heads/main.zip
py -m pipx ensurepath
```

**Mac** (Terminal)

```bash
brew install pipx
pipx install https://github.com/djesjay322-beep/dj-library-mcp/archive/refs/heads/main.zip
pipx ensurepath
```

Open a new terminal window afterwards.

### Claude Code

```
claude mcp add --scope user dj-library -- dj-library-mcp
```

### Claude Desktop

Open Settings > Developer > Edit Config, add this, then restart Claude Desktop:

```json
{
  "mcpServers": {
    "dj-library": { "command": "dj-library-mcp" }
  }
}
```

If it cannot find the command, use the full path that `where.exe dj-library-mcp` (Windows) or `which dj-library-mcp`
(Mac) prints. In the config file, write each `\` in a Windows path as `\\`.

### Other apps

Any app that can start a local (stdio) MCP server on your computer should work: use the command `dj-library-mcp` with no
arguments. The server has to run on the computer the stick is plugged into.

**ChatGPT** and phone apps connect to MCP servers over the internet, not to a program on your computer. Use the
[online version](#online-version-for-phones-and-any-ai-app) for those.

## Tools

| Tool | What it does |
| --- | --- |
| `list_libraries` | Finds every DJ library on the computer and connected drives |
| `add_library` | Also reads a folder or collection file you name |
| `list_playlists`, `get_playlist` | Playlists, crates and past sets |
| `search_tracks` | Search by words, tempo, mixable key, genre or date added |
| `library_stats` | Tempo, key, genre and year breakdown |
| `check_songs` | Which songs you own, might own or are missing |
| `gig_readiness` | Do you have enough songs for this kind of gig? |
| `find_duplicates` | Duplicates and different versions of a song |
| `pregig_check` | Missing files, missing BPM/key/analysis, playlists that only some players will show |
| `analyze_tracks` | Measures energy, and tempo and key if asked |
| `find_mix_partners` | What to play next, by key and tempo |
| `mix_points` | Intro, chorus and outro times from rekordbox phrase analysis |
| `build_set` | Puts songs in order by key, tempo and energy |
| `check_new_files` | Checks new downloads for duplicates, BPM, key and energy |
| `make_gig_usb` | The whole job: check the stick, back up, build the set, copy missing songs, write, read back, count |
| `copy_songs_to_usb` | Copies songs onto a stick with beats, waveforms, cues and covers |
| `test_usb_stick` | Test mode: five songs to try on your player before a gig |
| `restore_usb_backup` | Lists the backups of a stick and goes back to one |
| `add_playlist_to_usb` | Puts a new playlist on a rekordbox USB stick, or in Serato, Traktor or Engine DJ |
| `change_usb_playlist` | Adds or drops songs, reorders or renames a playlist made that way |
| `remove_usb_playlist` | Removes a playlist made that way |
| `undo_usb_playlist` | Takes back the latest change |
| `export_playlist` | Saves a set as M3U8, rekordbox XML, Serato crate or CSV |
| `find_free_songs`, `get_free_songs` | Finds and downloads music that is free to play at gigs |
| `export_buy_list` | Saves missing songs with store search links |
| `beatport_search` | Optional, see below |

Gig types: wedding, bollywood, punjabi, garba, kannada, south, club, house, afro, techno, hiphop, latin, retro, newyear,
christmas and chill. They go by your playlist names, genre tags and titles, so well named playlists give better results.

Song matching handles messy file names (`01 - Tum Hi Ho [SomeSite.com]`) and different spellings of Indian titles
(`Kaala Chashma`, `Kala Chasma`).

BPM, key and energy measurements are good but not perfect. [docs/ACCURACY.md](docs/ACCURACY.md) has the numbers.

## Free songs

Ask for example "find me free techno". It searches two collections of the Internet Archive:
[netlabels](https://archive.org/details/netlabels), where small labels publish their own releases, and
[Jamendo albums](https://archive.org/details/jamendo-albums), which artists gave away. It only offers songs under CC0,
CC BY or CC BY-SA. Those licences allow downloading and playing at paid gigs. After your yes it downloads them, checks that they are complete, and
can put them on a pendrive, also an empty one.

- It is mostly electronic music, hip hop and independent artists, also Christmas songs. There are no chart hits and hardly any Bollywood, Punjabi or garba. Buy those.
- Name the artists when you publish a mix. `Credits.txt` in `DJ Library MCP/Free songs` has the list.
- The licence is what the label says it is. Some venues also need their own licence for playing music in public.

## Putting a playlist on a USB stick

Plug in a stick that was exported from rekordbox, close rekordbox, and ask for a playlist. Then eject the stick safely.
There is nothing to do in rekordbox.

- `add_playlist_to_usb` uses songs that are on the stick. To copy others onto it, see [below](#filling-a-stick).
- Every library format on the stick is updated: Device Library (`export.pdb`) for older players, OneLibrary for newer.
- The stick's databases are first backed up to `DJ Library MCP/USB backups`. `undo_usb_playlist` puts them back.
- The new files are built and checked on your computer, then read back from the stick. If a check fails, the stick is put
  back as it was. If the stick has a layout the tool does not know, it refuses to write.
- **This is new and has not been confirmed on a real player yet.** Try it at home before a gig, and keep a second stick.
  [docs/PLAYERS.md](docs/PLAYERS.md) shows how, and will list the players that work.
- You can change or remove these playlists later, just by asking. Playlists made in rekordbox are left alone.
- If you later export to the stick from rekordbox, run `pregig_check`. It says whether these playlists are still complete.

### Serato, Traktor and Engine DJ

`add_playlist_to_usb` also adds a playlist to these, on a stick or on the computer, using songs that are already in that
library. Close the app first. The library is backed up, checked afterwards, and `undo_usb_playlist` takes the playlist off
again. It cannot copy songs into these libraries. **This was only tested with files made for the tests**, so open the
playlist in the app before you rely on it.

## Filling a stick

Say "make my stick ready for a two hour garba night" and `make_gig_usb` does the rest. It shows a plan first. It also
works on an empty FAT32 stick.

- Songs on the stick are used first. Songs that are only on the computer are copied, or swapped for a similar song that is
  on the stick, whichever you prefer.
- If rekordbox has analysed a song, on the computer or another stick, its own beats, waveforms and cues are copied. The
  result was compared with rekordbox's own export of the same 255 songs: the analysis files are identical.
- Play counts, star ratings, colours and remixer names are not copied.
- A song rekordbox has never seen gets a simpler analysis made here. The tempo was right for about 5 in 6 songs, and the
  exact beat for fewer. You are told which songs these are. For Sync and Quantize you can rely on, analyse them in
  rekordbox. See [docs/ACCURACY.md](docs/ACCURACY.md).
- A new library on an empty stick **has not been tried on a real player yet**. Use `test_usb_stick` at home first.

## Online version, for phones and any AI app

`dj-library-mcp --web` runs the server on the internet instead of next to the stick. It keeps a copy of the stick's
library files (a few MB, no music), so your assistant can plan sets while the stick is in your pocket.

1. Open your private page with the pendrive plugged into the phone or computer, and press **Load my songs** once.
2. The page has a link and a message to copy into your AI app. Ask it for a playlist.
3. Open the page again with the pendrive plugged in and press **Save to my pendrive**. Wait for **Ready to play**.

Changing, renaming and removing playlists works the same way. The page recognises each pendrive by its songs, and always
says whether anything is not saved yet.

Where the browser can open folders (Chrome and Edge on computers, and recent Chrome on Android), the page writes to the
pendrive itself, reads everything back, and puts the old files back if anything fails. A web page on an iPhone cannot do
that: you choose the pendrive's folder, save the new files there with **Save files**, and the page checks them.
**This has not been tested on a real phone yet.** Whether a phone can write to a pendrive depends on the phone. See
[how to try it](docs/PLAYERS.md#try-it-on-a-phone).

- **Empty pendrive or new songs:** press **Choose songs** on the page and pick songs you own, from the phone or Google Drive.
  The server makes their beats and waveforms, your AI makes the playlist, and **Save to my pendrive** copies everything. This
  works on Android and computers, not on an iPhone. The pendrive has to be FAT32. A song can be up to 15 minutes long.
- Added songs stay on your server until you press **Remove my songs from the server**.
- For songs that came from rekordbox, energy is not measured online. Run
  `dj-library-mcp --save-measurements measurements.json` on the computer with the music, then add that file on the page.
- One server is for one person. The private key in the address is the only lock, so treat the address like a password.
  Assistants you connect can see it. To change it, set a new `DJ_LIBRARY_KEY` and restart.
- Always use https. Without it the key can be read on the way, and the page cannot write to the stick.

To host it on a server with Docker, put a `.env` file next to `compose.yaml` with the settings below, run
`docker compose up -d --build`, and point a web server with https (such as Caddy) at port 8765. `docker compose logs` shows
the private links. On other hosts, use the `Dockerfile` with a permanent disk at `/data`.

| Variable | Meaning |
| --- | --- |
| `DJ_LIBRARY_URL` | The public address, e.g. `https://dj.example.com`, used in the links |
| `DJ_LIBRARY_KEY` | The private key, at least 32 letters and numbers. Left out, one is made and shown at the start |
| `DJ_LIBRARY_DATA` | Where library copies are kept. Default: `DJ Library MCP/online` in your home folder |
| `DJ_LIBRARY_SONGS_GB` | Room for added songs, default 5. The server always keeps 3 GB of its disk free |
| `PORT` | Default 8765 |

The page is then `https://<address>/<key>/`, and AI apps use `https://<address>/<key>/mcp` with no sign-in.

### An AI with its own computer

It can also run the normal server over a copy of the stick's `PIONEER/rekordbox` folder: keep that folder structure, set
`DJ_LIBRARY_PATHS` to the folder that holds `PIONEER`, and `DJ_LIBRARY_NO_MUSIC=1`. The changed files then have to go
back onto the stick.

## Getting a set into your DJ app

- **rekordbox:** File > Import > Import Playlist and choose the `.m3u8`, or point Preferences > Advanced > Database >
  rekordbox xml at the `.xml`.
- **Traktor:** right-click Playlists > Import Playlist, choose the `.m3u8`.
- **VirtualDJ:** open the `.m3u8` from the folder list.
- **Serato:** close Serato and copy the `.crate` into `_Serato_/Subcrates` on the drive that holds the music.

## Android app (test version)

The `android` folder has a small app that opens your private page and lets it save straight to the pendrive, also on phones
where Chrome cannot. It needs the online version. After you choose the pendrive once, it remembers it. It can also fill an
empty pendrive with your own songs. It has only been run on a virtual phone so far, so try it with a spare pendrive first.
There is no iPhone app.

Download `DJ-Pendrive.apk` from the [releases](https://github.com/djesjay322-beep/dj-library-mcp/releases). To move to a newer
test version, uninstall the old one first.

## Settings

All optional, set as environment variables.

| Variable | Meaning |
| --- | --- |
| `DJ_LIBRARY_PATHS` | More libraries or music folders, separated by `;` on Windows and `:` on Mac |
| `DJ_LIBRARY_OUTPUT` | Where sets and buy lists are saved |
| `DJ_LIBRARY_CACHE` | Where measurements are remembered |
| `DJ_LIBRARY_DISCOVER` | `0` turns off automatic search, so only `DJ_LIBRARY_PATHS` is read |
| `BEATPORT_ACCESS_TOKEN`, or `BEATPORT_CLIENT_ID` and `BEATPORT_CLIENT_SECRET` | Turns on `beatport_search` |

Beatport search uses the [official Beatport API](https://api.beatport.com/v4/docs/), and you need your own API access
from Beatport. **It has not been tested with a live account yet.** Never put these values in a file you share.

## Development

```
python -m venv .venv
.venv/Scripts/python -m pip install -e . pytest ruff     # Mac: .venv/bin/python
.venv/Scripts/python -m pytest
.venv/Scripts/python -m ruff check src tests
```

The tests build their own tiny libraries. Please never add real libraries or track lists to an issue or pull request.

## Credits

- [pyrekordbox](https://github.com/dylanljones/pyrekordbox) opens the rekordbox databases.
- [Deep Symmetry](https://djl-analysis.deepsymmetry.org/) documented the rekordbox USB and analysis formats.
- [Mixxx](https://github.com/mixxxdj/mixxx) and [libdjinterop](https://github.com/xsco/libdjinterop) documented the
  Serato and Engine DJ formats.

This is an independent project. It is not made or endorsed by AlphaTheta/Pioneer DJ, Serato, Native Instruments, Denon
DJ, VirtualDJ or Beatport. MIT licence.
