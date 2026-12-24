# How accurate are the measurements?

Measured in December 2026 on one working DJ's library: club, pop, retro and Indian music.

## Tempo and key

300 random tracks, none of them used while tuning, compared with the values rekordbox had stored:

| | Result |
| --- | --- |
| BPM within 1% | 89% |
| BPM within 1%, counting half and double time | 93% |
| Key exactly the same | 68% |
| Key the same, one step away or relative major/minor | 86% |

rekordbox is not always right either, so this shows agreement, not absolute truth. **When a track already has a BPM and key from
your DJ app, those are used.** Measurements only fill gaps.

## Energy

Energy runs from 1 (calm) to 10 (peak). It combines loudness, treble, bass, punch, dynamics and tempo from 40 seconds of the
song. There is no agreed standard for energy, so read it as a way to put songs in order.

It was tuned on three groups: tracks rated by Mixed In Key, calm originals (treated as 4) and peak-time playlists (treated
as 8). On songs left out of the tuning:

- A peak-time song scored above a calm one 94% of the time.
- Agreement with Mixed In Key's exact number was weak (correlation 0.19). Nearly all of those tracks were rated 6, 7 or 8, which
  leaves little to compare.

## Song matching

- 294 songs already checked by hand as *not* in the library: 1 was wrongly called owned, and 1 was marked for checking because
  another artist has a song with the same title. Others were listed as "possible", which means a similar title exists.
- 400 songs that *are* in the library, with common spelling changes such as `aa` to `a`: none were called missing.

## Beats and waveforms for songs rekordbox has never seen

Compared with rekordbox's own analysis on 70 songs that were not used for tuning, a mix of Bollywood, Punjabi and
commercial club music, without looking at the tempo in their tags:

- Same tempo: 59 of 70. Half or double: 4. Wrong: 7. The wrong ones usually come with a low score, and are reported.
- When the tempo is right, the beat is within 10 ms for 42 of 59 and within 35 ms for 47. For the rest it sits on the
  off-beat or drifts.
- The first beat of the bar is right for about half of them.
- The start of an mp3 is counted as rekordbox does (checked on 217 songs).
- The detailed waveform follows rekordbox's closely. The colours and small overviews are approximations.

Songs that rekordbox has analysed do not depend on any of this. Their analysis is copied.
