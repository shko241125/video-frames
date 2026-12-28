# Bundle format (`video-frames/3`)

A bundle is a folder, shipped as one or more zip parts. The reader also opens
older bundles: `video-frames/2` has no sound and no word times; `video-frames/1`
also has no proxy, no `changed_box`, JPEG images only, and fewer counters.

```
manifest.json            index of everything below (always in part 1)
README.txt               note for a person who opens the folder
transcript.json          [{"t": seconds, "d": seconds, "text": "...", "w": [[seconds, "word"], ...]}]   (only with captions)
transcript.txt           "[m:ss] text" per line                          (only with captions)
captions_by_frame.txt    captions grouped under each kept frame, with chapter lines (only with captions)
sheets/sheet_001.webp    contact sheets, long edge at most 1568 px (.jpg with --format jpg)
boards/board_001.webp    a filmed board without the person in front of it, put together from many ticks (since 3.6.0)
audio.opus               the sound, mono 16 kHz speech audio (audio.m4a when ffmpeg has no Opus encoder)
proxy.mp4                every sampled tick as a silent video, one frame per tick
frames/f_000123.webp     kept frames at capture size; the number is the tick
```

Zip parts are named `<id>_vf.zip`, or `<id>_vf_01of03.zip` and so on. Files are
packed in the order above, so the sheets and captions arrive first, then the
sound, the proxy, then the full-size frames. No other file names are valid; the reader
refuses an archive that holds anything else.

## Time

- A **tick** is one sample. Tick `k` is the picture on screen at
  `start + k / fps` seconds, counted from the first video frame. It is the last
  source frame at or before that instant, not the nearest one.
- A **kept frame** stands for the screen from its own time `t` until `until`.
  `until` is the time of the next kept frame, or earlier when the screen went
  blank or began a transition first, or the end of the capture. Between `t` and
  `until` no sample differed from it by a real change, unless its
  `skipped_changes` is above zero: then the sheet budget removed changed
  samples in that span and the picture is only its starting state.
- **Frame `k` of `proxy.mp4` is tick `k`.** The reader selects proxy frames by
  number, never by timestamp, so `still` and `strip` are exact.

- **Second `s` of the sound is second `start + s` of the video**, on the same
  clock as the ticks, also when the sound stream starts later than the picture.
- `w` in `transcript.json` holds the start of each word. Automatic captions
  usually have it; uploader's subtitles and `.vtt`/`.srt` files do not.

## Files written by `transcribe`

These appear next to the bundle's files on the reader's side only. An archive
that contains them is refused.

- `asr.json`: `model`, `lang`, `terms` (hints that were used) and `segments` in the
  shape of `transcript.json`, where `w` entries are `[seconds, word, probability]`.
  While it exists, every command uses it as the captions and regroups the lines
  by frame in memory; the manifest and `transcript.*` are not changed.
- `asr_by_frame.txt`: its text grouped like `captions_by_frame.txt`. `(?)` follows
  a word with probability under 0.4.
- `speakers.json`: written by `vf_sound.py speakers`: `turns` as [start, end, letter] and
  `names` by letter. Like `asr.json` it is made on this machine and refused in an archive.

Word times are approximate. The recognizer tends to date the first word after a
pause too early, so `transcribe` moves such words to where the sound begins, and
a line that starts up to 0.25 s before a new picture is grouped with that picture.
Under constant music the pauses cannot be seen and times are less reliable.

Lines are cut after a sentence, at a pause of 1 s, or at about 10 s, so that each
sits with the picture it was spoken over.

## manifest.json

| Field | Meaning |
|---|---|
| `schema` | `"video-frames/3"` |
| `tool` | name and version of the maker |
| `source` | `kind` (`youtube`, `url`, `file`), `url`, `id`, `title`, `channel`, `duration`, `upload_date`, `language`, `description` (first 5,000 characters), `chapters` `[{"t","title"}]` (from the site, or from "챕터 N:" / "Chapter N" lines of a pasted transcript); `shots` (since 3.7.0, only for a bundle made from screenshots): their times in seconds. Between two of them the picture is unknown, `sampling.board` and `pointer` are off, and every screenshot is a kept frame |
| `sampling` | `preset`, `fps`, `start`, `end`, `height`, `image_format`, `dedup`, `change_threshold_pct`, `cell_delta`, `fine_delta`, `max_gap`, `grid` `[cols, rows]`, `max_sheets`, `motion_mask` (`{"area_pct","box"}` or `null`), `board` (since 3.4.3; true when frames were chosen by the board rule below), `ink_raised` (since 3.5.0; true when faint writing was made darker on sheets and frames, never in the proxy), and the counts below |
| `frames[]` | one per kept frame, in time order (below) |
| `sheets[]` | `n`, `file`, `t_start`, `t_end`, `frames` `[first n, last n]`, `size` `[w, h]`, `transcript` `[first index, last index]` or `null` |
| `boards` | since 3.6.0. `pages` (empty when no board was recognised or with `--no-clean-board`): `n`, `file`, `t`, `since` (what is new on it was written between `since` and `t`), `unseen` (share of the picture nobody could see, hatched), `borrowed` (times of other pages from which hidden parts were taken); `left_out`: pages over the limit of 60 |
| `transcript` | `available`; with captions also `segments`, `kind` (`manual`, `auto`, `file`), `lang`, `drawn_on_sheets`, `word_times`, and `not_drawn_reason` when the font could not draw them |
| `proxy` | `available`; when true `file`, `ticks`, `codec`, `height`, `bytes`; when false `reason` |
| `audio` | `available`; when true `file`, `codec`, `kbps`, `sample_rate`, `start`, `duration`, `bytes`; when false `reason` |
| `pointer` | since 3.3. `available`; when true `fps`, `moves`, `rule`; when false `reason` (below) |
| `files` | every file except the manifest: `bytes`, `sha256`, `part` |
| `parts` | zip part names in order |
| `notes` | plain sentences about anything left out or ignored |

Counts in `sampling` (they add up to `sampled`):

| Count | Samples that were |
|---|---|
| `kept` | kept |
| `dropped_similar` | the same picture as the last kept frame |
| `dropped_blank` | one flat colour |
| `dropped_transition` | caught mid-fade or mid-build and passed over for the settled picture |
| `dropped_budget` | real changes removed to fit `max_sheets` |

`reduction_pct` is the share of samples not kept; `sheet_image_tokens` estimates
the cost of viewing every sheet.

Each entry of `frames[]`:

| Field | Meaning |
|---|---|
| `n` | 1-based number shown on the sheet as `#001` |
| `tick`, `t` | sample index and its time in seconds |
| `until` | time this picture stops standing for the screen |
| `reason` | `first`; `change` or `cut` (a cut changed at least half the picture); `scene_end` (the last picture of a scene, kept because it shows a small addition the earlier kept frame lacks); `interval` (nothing changed for `max_gap` seconds); `writing` (new writing on a board, see the board rule); `sample` (dedup was off) |
| `score` | percent of the picture that changed against the frame it was compared with; `null` for the first |
| `changed_box` | `[x0, y0, x1, y1]` as fractions of the picture: where this frame differs from the kept frame before it. `null` for the first frame, when nothing differs, or when the region covers more than 35% of the picture. Drawn on the sheet as pink corner brackets |
| `skipped_changes` | changed samples between this frame and the next kept one that the sheet budget removed. When it is not zero the frame does not stand for the whole span up to `until` |
| `chapter` | index into `source.chapters`, or `null` |
| `file` | full-size frame path, or `null` when the bundle was made with `--no-full-frames` |
| `sheet`, `tile`, `box` | where it sits on its sheet; `box` is `[x, y, w, h]` of the picture area in sheet pixels |
| `captions` | `[first index, last index]` into `transcript.json`, or `null` when nothing was said |
| `caption_cut_on_sheet` | `true` when the strip under the tile could not hold the whole caption |

Every caption line belongs to exactly one frame: the one on screen when the
line starts. Lines that start before the first kept frame go to the first.

## How frames are chosen

Each sample is reduced to two grayscale thumbnails: coarse (64x36) and fine
(256x144). The **score** against the last kept frame is the percent of the
picture that changed: the larger of the share of coarse cells that moved by
more than `cell_delta` (24 of 255) and the share of fine pixels that moved by
more than `fine_delta` (16). The fine scale is what sees pale text and a single
small line. Comparing with the last *kept* frame, not the previous sample,
means slow drift still adds up.

A sample is kept when its score reaches `change_threshold_pct` and the change
is not just a pointer, or when `max_gap` seconds have passed. Around that rule:

1. **Motion mask.** Cells that change on at least half of the ticks in any
   stretch of about two minutes (an inset camera, a clock, a progress bar) are
   painted out of every comparison, together with the neighbouring cells that
   change on a tenth of them. Stretches where that covers more than 20% of the
   picture are filmed footage and add nothing; if the areas together exceed 20%,
   only cells that are restless over the whole capture are masked. An inset that
   changes corners masks both corners for the whole video. `sampling.motion_mask` and a
   note say where. `--no-motion-mask` turns it off.
2. **Blank frames** are never kept. Blank means under 0.05% of pixels stray more
   than 12 levels from the median brightness, so a dark editor with a few lines
   of code or pale text on white is not blank.
3. **Pointer filter.** Below 0.6% change, the changed pixels are grouped into
   touching patches. If no patch is at least 5 cells wide, 4 cells tall or 48
   fine pixels in size, the change is treated as a pointer and ignored.
   *Known limit:* a one- or two-digit number changing in place looks the same
   and is also ignored; the proxy still shows it.
4. **Transition deferral.** If the candidate is a step on the way from the last
   kept frame to the next sample (every pixel lies between the two, as in a
   cross-fade or a slide that is still filling in) and the next sample still
   differs, it is passed over, at most 2 ticks in a row. A picture that is its
   own content, even for one tick, is not a step and is kept.
5. **Board rule** (since 3.4.3, `--no-board` turns it off). When more than half of the seconds
   count as changed, the picture is looked at again in cells of 16 x 16 pixels at 512 x 288, in colour.
   If three quarters of the time at least 70% of the cells rest and the camera jumps at most
   three times a minute, somebody is moving in front of a board. This is decided once for the
   whole range. What rests in a cell for 4 s is taken for the board's content; when it is gone
   again within 45 s it was the person standing still, unless a tenth of the picture came or went
   with it (a page turned, the camera moved). Empty board that comes into sight is no writing.
   Since 3.5.0 a cell also counts as changed when its *ink* does: the difference between a pixel and
   its surroundings (3 x 3 against 13 x 13 pixels, four times raised, one pixel of play), because a
   marker line filmed from afar is only 4 to 10 of 255 darker than the board. Such a change without a
   change in colour counts only where somebody was in front of the cell in the last 12 s, and
   never in cells that tremble all the time. New writing must have more strokes than there were.
   So a small mark wiped off within 45 s is not kept either; the proxy shows it. A frame is kept for each piece of new writing (when the writer pauses for 3 s),
   taken at the second, before the next piece, at which the new writing and the board are least
   covered; a second or third one when a part stays hidden. `t` can therefore be some seconds
   after the writing; the frame before it ends (`until`) where the writing began. `changed_box`
   surrounds the new writing or the new page, `score` is its share of the picture, the pointer is not followed.
   When the new strokes on a light board are, by their median, less than 16 of 255 darker than it,
   the writing is faint: lines are made four times darker on sheets and frames (`ink_raised`;
   `--no-raise-ink` turns that off), and the readers do the same with pictures from the proxy.
   With nothing new a frame is kept every 4 x `max_gap`. Over the budget, the frame goes first
   whose writing the other kept frames show too.
   Filmed lectures in which the camera follows the speaker all the time do not qualify.
   **Clean boards** (since 3.6.0, `--no-clean-board` turns them off) are put together from the same reading.
   What was taken for content but looks wholly unlike what the cell shows most of the time, and gave way to that again
   without a camera move, was a person standing still. A *view* ends when the camera moves or a page turns (more than
   60% of the strokes change at once in five of eight upright strips); a page uses pictures of its own
   view only. Pages are made at the fewest ticks just before writing goes in 6 or more cells side by side, then for
   what is on none of these yet in 8 or more cells; not in views shorter than 10 s. Smaller marks can be missing. Each cell comes from up to 7 pictures in which it was uncovered, each pixel is their
   median, and the light is evened out between cells. Cells hidden in all of the view are taken from another page
   that shows the same everywhere else, or hatched. A page whose writing is all on one other page is dropped,
   and so is one with more than 40% hidden.
6. **Scene end.** When a change is kept, the last quiet sample before it is
   also kept if it shows a content-shaped difference (at least 0.05%) from the
   earlier kept frame that the new frame does not also show.

When more frames survive than `max_sheets` allows, frames are left out one by one, each
time the one that costs least: the seconds during which the sheets would show an older
picture than the video did, times how much had changed. Pictures that pass by while someone
scrolls go first, a page that stayed is kept, and coverage remains even. The
manifest counts those as `dropped_budget` and says so in `notes`.

## Presets

| Preset | threshold | max gap | grid | height | For |
|---|---|---|---|---|---|
| `general` | 0.1 | 30 s | 3x3 | 480 | talks, slides, explainers |
| `screen` | 0.05 | 60 s | 2x2 | 720 | code and app recordings (small text, bigger tiles) |
| `camera` | 6 | 15 s | 4x4 | 360 | filmed footage (scene changes only) |

An explicit `--threshold`, `--max-gap`, `--grid` or `--height` overrides the preset.

## Proxy video

All sampled ticks are encoded in order at one frame per tick (H.264 at 360p,
falling back to 360p at lower quality, 240p, then MPEG-4) and the first result under `--proxy-mb`
(default 8) is used. Slides and talks cost about 0.5 KB per second; footage
with motion everywhere costs 7 KB or more, and a long noisy video may not fit,
in which case `proxy.available` is false and a note says so.

Before the reader hands `proxy.mp4` to ffmpeg it checks the SHA-256 against the
manifest at `open`, confirms the file starts with an MP4 `ftyp` box, forces the
MP4 demuxer and restricts ffmpeg to local files.

## Pointer

`pointer.moves` is one string, `t,x,y;t,x,y;...`: seconds in the video and the place as
fractions of the picture, one entry per move, looked at 5 times a second at up to 960
pixels width. Between two entries the pointer rested. It is found as the one small thing
that leaves one spot and appears at another over a resting picture, so it can also be a
pen tip or text being typed, never a hand. A place only reached and left by far jumps, ten times or
more, is dropped: a hand in an inset camera, the line number in a status bar. `sampling.motion_mask` is left out,
and so are minutes in which the whole picture keeps changing (filmed footage).

Measured against the real cursor of a ten-minute screencast: within 2% of the picture's
width 84% of the time, within 5% 89%; it errs mostly just after a page change. Changes
within 2% of the picture's edge (scroll and status bars) are ignored. The same
method on the proxy reached 39%, which is why the maker does it and not the reader.

`vf_focus.py` writes `point_*.jpg` and `emphasis.png` next to the bundle's files unless
`-o` says otherwise.

## Sound

Encoded as Opus at 24 kbit/s, about 11 MB per hour, or at 16 or 12 kbit/s when
that would pass `--audio-mb` (default 20). AAC is the fallback. The reader checks
the SHA-256 and the file type, then has ffmpeg decode it with the format pinned and
local files only; the recognizer receives samples and never opens the file.
