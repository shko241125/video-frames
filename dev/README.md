# Development files

The plugin is the repository root (`.claude-plugin/` and `skills/`). `docs/버전별_정리.md`
says what each version changed and how it was checked. There is one commit per version.

## Build the file to upload

From the repository root:

```
zip -r video-frames-3.9.0.zip .claude-plugin skills -x '*__pycache__*'
```

## Tests

Run each from an empty working folder, because they write files there.

| Script | Needs |
|---|---|
| `tests/local.py` | Mac runtime with its bin directory on PATH. Offline regressions include a 2.2 s silent movie with empty OCR fixtures. |
| `node dev/tests/verify_review.cjs ANALYSIS_DIR` | Node, trusted output folder. Tests the interactive review page with a simulated DOM. |
| `tests/sp.py`, `tests/sched.py`, `tests/shots.py` | nothing more than the skill itself |
| `tests/captions.py` | nothing more than the skill itself; which caption track is taken from a video with several |
| `tests/score.py KEY transcript.json --diff --loose --names FILE` | an answer key written by hand; counts wrong characters in a transcription |
| `tests/check_seconds.py BUNDLE_FOLDER VIDEO` | numpy; compares every sampled second with all frames of the original video |
| `tests/make_bands.py VIDEO OUT_FOLDER` | Pillow; collects burned-in subtitles into pictures, to write the answer key for `score.py` by eye. Its pictures show the video: do not commit them |
| `tests/focus.py` | numpy |
| `tests/syn3.py SEED white\|green\|faint` | a folder named `o2` in the working folder; draws a board with a known answer |
| `tests/unit.py`, `sync.py`, `neg.py`, `ankitest.py`, `audit.py`, `cp.py`, `cmpb.py` | bundles and recordings made from real lectures. They are not in this repository, because they belong to their owners, so these scripts are kept for reference |

## stitching/

An unfinished prototype that finds where the camera points in each second, so that a board
filmed by a moving camera can be put together into one picture. It is not part of the skill.
`track.py` followed one 65 minute lecture; nothing is built from the result yet.

## Audio controls

[Paired analysis](../docs/audio-comparison.md) checks the muted container, frame hashes, OCR and captions before comparing the two runs. Keep controls, reports and raw media outside the repository.

## Playback checks

Run `scripts/preview` from the installed skill with absolute paths to the generated review and comparison pages. Use the printed addresses in the target app. Open the playback status, start and pause, check the changing picture, decoded frame count and text. Repeat after a seek, a timestamp link and a change of comparison mode. Verify a file without an audio track separately. A simulated DOM check covers timestamps and links only. Record which preview surface played media.
