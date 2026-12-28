#!/usr/bin/env python3
"""vf_bundle - open and query a video-frames bundle made by ytframes.

    vf_bundle.py open PART.zip [PART2.zip ...] --dest NEW_DIR
    vf_bundle.py plan DIR [--sheet N]
    vf_bundle.py at DIR TIME [--window 15]
    vf_bundle.py find DIR "words" [--max 20]
    vf_bundle.py frames DIR START END
    vf_bundle.py zoom DIR START END [--cols 2] [--max 6] [-o OUT.jpg]
    vf_bundle.py strip DIR START END [--box x0,y0,x1,y1] [--cols 4] [--max 20] [-o OUT.jpg]
    vf_bundle.py still DIR TIME [-o OUT.jpg]
    vf_bundle.py crop DIR FRAME [--box x0,y0,x1,y1] [-o OUT.jpg]
    vf_bundle.py board DIR [--at TIME | --make] [-o OUT]
    vf_bundle.py transcribe DIR [--terms FILE] [--lang ko] [--start T --end T]
    vf_bundle.py words DIR START END [--lines]
    vf_bundle.py clip DIR START END [-o OUT.mp4]

zoom shows kept frames larger. strip and still read the proxy video, which holds
every sampled second, so they also show moments between kept frames. crop
enlarges the part of a frame that changed. board lists the pictures of a filmed
board without the person in front of it, or makes them. transcribe turns the bundle's sound
into text with word times, using the terms you read on screen as hints; words
lists each word of a span next to the frame it was spoken over. clip plays a span
back: a short video of the screen with its sound.

A bundle comes from someone else's machine, so `open` treats it as untrusted:
only the expected file names are extracted, sizes are capped while reading, and
every file is checked against the manifest's SHA-256 before it is used. The
proxy and the sound are only handed to ffmpeg after their file type is confirmed,
and ffmpeg is told to read local files only.
"""
from __future__ import annotations

import argparse
import bisect
import functools
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ytframes import (AUDIO_NAMES, MAX_SHEET_EDGE, PROXY_NAME, SCHEMA, TEXT_SIZE, YtFramesError, _font,  # noqa: E402
                      assign_captions, board_picture, board_story, build_sheet, caption_text, clean_board, clean_pages,
                      fmt_ts, font_covers, frame_label, hatch, parse_ts, raise_ink, read_board, save_image, set_font)

READABLE = ("video-frames/1", "video-frames/2", "video-frames/3")

ALLOWED = [
    re.compile(r"^manifest\.json$"),
    re.compile(r"^README\.txt$"),
    re.compile(r"^transcript\.(json|txt)$"),
    re.compile(r"^captions_by_frame\.txt$"),
    re.compile(r"^sheets/sheet_\d{3,6}\.(jpg|webp)$"),
    re.compile(r"^frames/f_\d{6,9}\.(jpg|webp)$"),
    re.compile(r"^boards/board_\d{3}\.(jpg|webp)$"),
    re.compile(r"^proxy\.mp4$"),
    re.compile(r"^audio\.(opus|m4a)$"),
]
ASR_NAME = "asr.json"            # written by `transcribe`; never accepted from an archive
ASR_TEXT = "asr_by_frame.txt"
ASR_PART = "asr_unfinished.json"    # what an interrupted transcription had read so far
SPEAKERS_NAME = "speakers.json"  # written by `vf_sound.py speakers`; never accepted from an archive
ASR_MODEL = "large-v3-turbo"
VAD_LEVEL = 0.015                # see quiet_vad
UNSURE = 0.4                     # words the recognizer gave a lower probability get a "(?)"
MAX_FILE_BYTES = 60 * 1024 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024 * 1024
MAX_MEMBERS = 60000


def _allowed(name: str) -> bool:
    return any(p.match(name) for p in ALLOWED)


def _check_member(info: zipfile.ZipInfo) -> str:
    name = info.filename
    if info.is_dir():
        return ""
    mode = info.external_attr >> 16
    if mode and stat.S_ISLNK(mode):
        raise YtFramesError(f"refusing a symbolic link in the archive: {name!r}")
    if name.startswith(("/", "\\")) or "\\" in name or ":" in name or ".." in name.split("/"):
        raise YtFramesError(f"refusing an unsafe path in the archive: {name!r}")
    if not _allowed(name):
        raise YtFramesError(f"unexpected file in the archive: {name!r} (not part of a video-frames bundle)")
    return name


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract(zips: list, dest: Path) -> list:
    """Extract the allowed members of every part into dest. Returns the names written."""
    if dest.exists() and any(dest.iterdir()):
        raise YtFramesError(f"{dest} is not empty; give a new folder so nothing is mixed in")
    dest.mkdir(parents=True, exist_ok=True)
    written, total = [], 0
    for zip_path in zips:
        if not Path(zip_path).is_file():
            raise YtFramesError(f"file not found: {zip_path}")
        try:
            zf = zipfile.ZipFile(zip_path)
        except zipfile.BadZipFile:
            raise YtFramesError(f"{zip_path} is not a zip file") from None
        with zf:
            members = zf.infolist()
            if len(members) > MAX_MEMBERS:
                raise YtFramesError(f"{zip_path} has too many entries to be a bundle")
            for info in members:
                name = _check_member(info)
                if not name:
                    continue
                target = dest / name
                if target.exists():
                    if name == "manifest.json":
                        raise YtFramesError("two parts contain a manifest; they are from different bundles")
                    raise YtFramesError(f"{name} appears in more than one part")
                target.parent.mkdir(parents=True, exist_ok=True)
                size = 0
                with zf.open(info) as src, open(target, "wb") as out:
                    while True:
                        chunk = src.read(1 << 20)
                        if not chunk:
                            break
                        size += len(chunk)
                        total += len(chunk)
                        if size > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
                            out.close()
                            target.unlink(missing_ok=True)
                            raise YtFramesError(f"{name} expands past the size limit; refusing the archive")
                        out.write(chunk)
                written.append(name)
    return written


def load(bundle: Path) -> dict:
    path = bundle / "manifest.json"
    if not path.is_file():
        raise YtFramesError(f"{bundle} has no manifest.json. Is part 1 of the bundle missing?")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise YtFramesError("manifest.json is not valid JSON") from None
    if not isinstance(manifest, dict) or manifest.get("schema") not in READABLE:
        found = manifest.get("schema") if isinstance(manifest, dict) else None
        raise YtFramesError(f"unsupported bundle schema {found!r}; this tool reads {' and '.join(READABLE)} "
                            f"(it writes {SCHEMA})")
    for key in ("frames", "sheets", "files", "sampling", "source", "transcript"):
        if key not in manifest:
            raise YtFramesError(f"manifest.json is missing '{key}'")
    for fr in manifest["frames"]:
        if fr.get("file") and not _allowed(fr["file"]):
            raise YtFramesError(f"manifest names an unexpected frame path: {fr['file']!r}")
    for sh in manifest["sheets"]:
        if not _allowed(sh["file"]):
            raise YtFramesError(f"manifest names an unexpected sheet path: {sh['file']!r}")
    asr = bundle / ASR_NAME
    if asr.is_file():
        use_asr(manifest, json.loads(asr.read_text(encoding="utf-8")))
    return manifest


def use_asr(manifest: dict, asr: dict) -> None:
    """Make our own transcription the captions of this bundle, in memory only: the
    bundle's files stay as they came, and every command then reads the new words."""
    segments = asr["segments"]
    # A frame time is only known to one sample, so a line that starts just before a
    # change of picture belongs to the new picture.
    assign_captions(manifest["frames"], [{"t": s["t"] + 0.25} for s in segments])
    for sh in manifest["sheets"]:
        spans = [f["captions"] for f in manifest["frames"] if f.get("sheet") == sh["n"] and f["captions"]]
        sh["transcript"] = [spans[0][0], spans[-1][1]] if spans else None
    before = manifest["transcript"]
    manifest["transcript"] = {"available": bool(segments), "segments": len(segments), "kind": "asr",
                              "lang": asr.get("lang"), "model": asr.get("model"), "word_times": True,
                              "near": asr.get("near") or [],
                              "drawn_on_sheets": before.get("drawn_on_sheets", False),
                              "replaces": before.get("kind") if before.get("available") else None}


def verify(bundle: Path, manifest: dict) -> dict:
    """Compare files on disk with the manifest. Returns {'ok', 'missing', 'bad', 'extra'}."""
    from PIL import Image
    ok, missing, bad = [], [], []
    for name, meta in manifest["files"].items():
        if not _allowed(name):
            raise YtFramesError(f"manifest lists an unexpected file: {name!r}")
        path = bundle / name
        if not path.is_file():
            missing.append(name)
        elif path.stat().st_size != meta.get("bytes") or _sha256(path) != meta.get("sha256"):
            bad.append(name)
        else:
            if name.endswith((".jpg", ".webp")):
                try:
                    with Image.open(path) as im:
                        im.verify()
                except Exception:
                    bad.append(name)
                    continue
            elif name == PROXY_NAME and not _is_mp4(path):
                bad.append(name)
                continue
            elif name in AUDIO_NAMES and not _is_audio(path):
                bad.append(name)
                continue
            ok.append(name)
    on_disk = {p.relative_to(bundle).as_posix() for p in bundle.rglob("*") if p.is_file()}
    extra = sorted(on_disk - set(manifest["files"]) - {"manifest.json"})
    return {"ok": ok, "missing": missing, "bad": bad, "extra": extra}


def _is_mp4(path: Path) -> bool:
    """An MP4 file starts with a box whose type, at bytes 4-8, is 'ftyp'. A text
    playlist or script renamed to .mp4 does not, and is never given to ffmpeg."""
    try:
        with open(path, "rb") as fh:
            return fh.read(12)[4:8] == b"ftyp"
    except OSError:
        return False


def _is_audio(path: Path) -> bool:
    if path.suffix == ".m4a":
        return _is_mp4(path)
    try:
        with open(path, "rb") as fh:
            return fh.read(4) == b"OggS"
    except OSError:
        return False


def _segments(bundle: Path, manifest: dict) -> list:
    tr = manifest.get("transcript") or {}
    if tr.get("kind") == "asr":
        return json.loads((bundle / ASR_NAME).read_text(encoding="utf-8"))["segments"]
    path = bundle / "transcript.json"
    if not tr.get("available") or not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise YtFramesError("transcript.json is not valid JSON") from None
    return [s for s in data if isinstance(s, dict) and "t" in s and "text" in s]


def read_speakers(bundle: Path) -> dict:
    """{'turns': [(start, end, letter)], 'names': {letter: name}}, empty when nobody looked."""
    path = bundle / SPEAKERS_NAME
    if not path.is_file():
        return {"turns": [], "names": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        data["turns"] = [(float(a), float(b), str(k)) for a, b, k in data["turns"]]
        data["names"] = {str(k): str(v) for k, v in data["names"].items()}
        return data
    except (ValueError, KeyError, TypeError, AttributeError):
        raise YtFramesError(f"{SPEAKERS_NAME} cannot be read; run vf_sound.py speakers again") from None


def speaker_label(data: dict, who) -> str:
    return data["names"].get(who) or f"voice {who or '?'}"


def frame_at(manifest: dict, t: float) -> dict:
    """The kept frame on screen at time t (the last one at or before t)."""
    frames = manifest["frames"]
    times = [f["t"] for f in frames]
    i = bisect.bisect_right(times, t + 1e-6) - 1
    return frames[max(0, i)]


def print_plan(bundle: Path, manifest: dict, report=None, sheet_no=None) -> None:
    src, smp, tr = manifest["source"], manifest["sampling"], manifest["transcript"]
    segments = _segments(bundle, manifest)
    if sheet_no is not None:
        sheets = [s for s in manifest["sheets"] if s["n"] == sheet_no]
        if not sheets:
            raise YtFramesError(f"there is no sheet {sheet_no}; the bundle has {len(manifest['sheets'])}")
        sh = sheets[0]
        print(f"sheet {sh['n']}: {bundle / sh['file']}")
        print(f"covers {fmt_ts(sh['t_start'])} - {fmt_ts(sh['t_end'])}, frames #{sh['frames'][0]}-#{sh['frames'][1]}")
        if not segments:
            print("no captions in this bundle: only what is shown on screen is known")
        chapter = None
        for fr in manifest["frames"]:
            if fr.get("sheet") == sh["n"]:
                skipped = fr.get("skipped_changes") or 0
                held = (f"then {skipped} change(s) not shown before {fmt_ts(fr['until'])}" if skipped
                        else f"on screen until {fmt_ts(fr['until'])}")
                if fr.get("chapter") is not None and fr["chapter"] != chapter:
                    chapter = fr["chapter"]
                    print(f"  -- chapter {chapter + 1}: {src['chapters'][chapter]['title']} --")
                print(f"  tile {fr['tile']}: #{fr['n']:03d} at {fmt_ts(fr['t'])}, {held}  ({fr['reason']})")
                if segments:
                    span = fr.get("captions")
                    if not span:
                        print("      (no speech while this frame was on screen)")
                    else:
                        for seg in segments[span[0]:span[1] + 1]:
                            print(f"      [{fmt_ts(seg['t'])}] {seg['text']}")
        return

    print("VIDEO")
    print(f"  title:    {src.get('title')}")
    print(f"  channel:  {src.get('channel')}")
    print(f"  url:      {src.get('url')}")
    print(f"  duration: {fmt_ts(src['duration']) if src.get('duration') else 'unknown'}")
    if src.get("chapters"):
        print("  chapters: " + " | ".join(f"{fmt_ts(c['t'])} {c['title']}" for c in src["chapters"]))
    print("CAPTURE")
    print(f"  range {fmt_ts(smp['start'])} - {fmt_ts(smp['end'])} at {smp['fps']:g} frame(s) per second")
    left_out = [f"{smp['dropped_similar']} unchanged"]
    left_out += [f"{smp[key]} {word}" for key, word in (("dropped_blank", "blank"), ("dropped_transition", "mid-transition"))
                 if smp.get(key)]
    left_out.append(f"{smp['dropped_budget']} left out for the sheet budget")
    print(f"  {smp['sampled']} sampled, {smp['kept']} kept ({', '.join(left_out)})")
    print("  a kept frame stands for the screen from its time until the next kept frame's time")
    if any(fr.get("changed_box") for fr in manifest["frames"]):
        print("  pink corner brackets on a tile mark what changed since the tile before (crop DIR N enlarges it)")
    proxy = manifest.get("proxy") or {}
    if proxy.get("available"):
        here = "" if (bundle / PROXY_NAME).is_file() else "  [MISSING: its zip part was not provided]"
        print(f"PROXY  every sampled second is in {bundle / PROXY_NAME} ({proxy.get('height')}p){here}")
        print("  strip DIR START END shows a span second by second; still DIR TIME gives one exact second")
    else:
        print("PROXY  none" + (f": {proxy['reason']}" if proxy.get("reason") else " (bundle made by an older ytframes)")
              + ". Only the kept frames can be viewed.")
    boards = board_pages(manifest)
    if boards:
        print(f"BOARDS  {len(boards)} pictures of the board without the person, {bundle / boards[0]['file']} and on: board DIR lists them")
    elif smp.get("board") and proxy.get("available"):
        print("BOARDS  none stored: board DIR --make puts the board together without the person")
    audio = manifest.get("audio") or {}
    if audio.get("available"):
        here = "" if (bundle / audio["file"]).is_file() else "  [MISSING: its zip part was not provided]"
        print(f"SOUND  {fmt_ts(audio['duration'])} of speech audio in {bundle / audio['file']}{here}")
        if tr.get("kind") != "asr":
            print("  transcribe DIR --terms FILE turns it into text (read the sheets first and list the terms on screen)")
    elif audio.get("reason"):
        print(f"SOUND  none: {audio['reason']}")
    if isinstance(manifest.get("pointer"), dict) and manifest["pointer"].get("available"):
        print("POINTER  the mouse pointer or pen was followed: vf_focus.py point DIR shows what \"this\" and \"here\" mean")
    if tr.get("kind") == "asr":
        print(f"CAPTIONS  {tr['segments']} lines, transcribed here with {tr.get('model')}, lang={tr.get('lang')}")
        if (bundle / ASR_TEXT).is_file():
            print(f"  grouped by frame: {bundle / ASR_TEXT}")
        print("  words DIR START END --lines prints a span line by line; without --lines, word by word with times")
        print("  a word marked (?) was heard with low confidence; machine transcription can also be wrong without a mark")
        if tr.get("replaces"):
            print(f"  used instead of the video's own {tr['replaces']} captions, which are still in transcript.txt")
        if tr.get("drawn_on_sheets"):
            print("  the strips drawn under the tiles still show the video's own captions")
    elif tr.get("available"):
        print(f"CAPTIONS  {tr['segments']} lines, kind={tr.get('kind')}, lang={tr.get('lang')}")
        print(f"  grouped by frame: {bundle / 'captions_by_frame.txt'}   in time order: {bundle / 'transcript.txt'}")
        if tr.get("drawn_on_sheets"):
            print("  each tile also shows its caption under the picture; long ones are cut there, the files are complete")
        else:
            print("  captions are NOT drawn on the sheets; read them from the files above")
        if tr.get("kind") == "auto":
            print("  automatic captions: expect misheard names, symbols and numbers; check them against the screen")
    else:
        print("CAPTIONS  none" + (" yet: transcribe the sound to learn what was said" if audio.get("available") else
                                  ": there is no record of what was said, only of what was shown"))
    who = read_speakers(bundle)
    if who["turns"]:
        print("SPEAKERS  " + ", ".join(f"{k} = {speaker_label(who, k)}" for k in sorted({t[2] for t in who["turns"]}))
              + ": vf_sound.py dialogue DIR prints who said what")
    for note in manifest.get("notes") or []:
        if tr.get("kind") == "asr" and note.startswith("No captions were available, but the sound"):
            continue                                     # done
        print(f"NOTE  {note}")
    if report is not None:
        print(f"FILES  {len(report['ok'])} verified, {len(report['missing'])} missing, {len(report['bad'])} damaged")
        missing_sheets = [m for m in report["missing"] if m.startswith("sheets/")]
        missing_frames = [m for m in report["missing"] if m.startswith("frames/")]
        if missing_sheets:
            print(f"  MISSING SHEETS ({len(missing_sheets)}): a zip part was not provided. Ask for the remaining parts: "
                  + ", ".join(sorted({manifest['files'][m]['part'] for m in missing_sheets})))
        if missing_frames:
            print(f"  {len(missing_frames)} full-size frames are not here (parts: "
                  + ", ".join(sorted({manifest['files'][m]['part'] for m in missing_frames}))
                  + "). Sheets still work; 'at' and 'zoom' need those parts.")
        for name in report["bad"]:
            print(f"  DAMAGED: {name}")
        if report["extra"]:
            print(f"  ignored files not in the manifest: {', '.join(report['extra'][:5])}")
    print("SHEETS  read these in order, each with its captions (plan DIR --sheet N)")
    for sh in manifest["sheets"]:
        present = "" if (bundle / sh["file"]).is_file() else "  [MISSING]"
        cap = sh.get("transcript")
        cap_note = f", caption lines {cap[0]}-{cap[1]}" if cap else ""
        print(f"  {sh['n']:>3}  {fmt_ts(sh['t_start']):>8} - {fmt_ts(sh['t_end']):<8} {bundle / sh['file']}{cap_note}{present}")


def cmd_open(args) -> int:
    dest = Path(args.dest)
    written = extract(args.zips, dest)
    manifest = load(dest)
    report = verify(dest, manifest)
    print(f"extracted {len(written)} files into {dest}")
    print_plan(dest, manifest, report)
    return 1 if report["bad"] else 0


def cmd_plan(args) -> int:
    bundle = Path(args.dir)
    print_plan(bundle, load(bundle), sheet_no=args.sheet)
    return 0


def cmd_at(args) -> int:
    bundle = Path(args.dir)
    manifest = load(bundle)
    t = parse_ts(args.time)
    smp = manifest["sampling"]
    if t < smp["start"] - 1e-6 or t > smp["end"] + 1e-6:
        raise YtFramesError(f"{fmt_ts(t)} is outside the captured range {fmt_ts(smp['start'])} - {fmt_ts(smp['end'])}")
    fr = frame_at(manifest, t)
    skipped = fr.get("skipped_changes") or 0
    if skipped:
        print(f"at {fmt_ts(t)} the nearest earlier kept frame is #{fr['n']:03d} (sampled at {fmt_ts(fr['t'])}). "
              f"CAUTION: {skipped} changed sample(s) between {fmt_ts(fr['t'])} and {fmt_ts(fr['until'])} were left out "
              "for the sheet budget, so the screen at that moment may differ from this frame."
              + _proxy_hint(manifest, f" Run: still DIR {fmt_ts(t)}"))
    else:
        print(f"at {fmt_ts(t)} the screen shows frame #{fr['n']:03d} "
              f"(sampled at {fmt_ts(fr['t'])}, unchanged at the {smp['fps']:g} Hz sampling until {fmt_ts(fr['until'])})")
        if t > fr["until"] + 1e-6:
            print(f"note: the screen was blank or in transition from {fmt_ts(fr['until'])} until the next kept frame"
                  + _proxy_hint(manifest, f"; still DIR {fmt_ts(t)} shows that second"))
    full = bundle / fr["file"] if fr.get("file") else None
    if full and full.is_file():
        print(f"full frame: {full}")
    else:
        print("full frame: not in this folder")
    sh = next(s for s in manifest["sheets"] if s["n"] == fr["sheet"])
    print(f"on sheet {fr['sheet']} tile {fr['tile']}: {bundle / sh['file']}  box(x,y,w,h)={fr['box']}")
    segments = _segments(bundle, manifest)
    if segments:
        said = caption_text(fr, segments)
        print(f"said while this frame was on screen: {said if said else '(no speech)'}")
    near = [s for s in segments if t - args.window <= s["t"] <= t + args.window]
    print(f"captions within {args.window:g}s:" if near else f"captions within {args.window:g}s: none")
    for seg in near:
        print(f"  [{fmt_ts(seg['t'])}] {seg['text']}")
    return 0


def cmd_find(args) -> int:
    bundle = Path(args.dir)
    manifest = load(bundle)
    segments = _segments(bundle, manifest)
    if not segments:
        print("this bundle has no captions to search")
        return 0
    words = [w.casefold() for w in args.query.split() if w]
    # after `transcribe`, a term also finds the misheard spellings that were reported for it
    near = {}
    for heard, term in manifest["transcript"].get("near") or []:
        near.setdefault(term.casefold(), []).append(heard.casefold())
        pairs = list(zip(term.casefold().split(), heard.casefold().split()))
        if len(pairs) > 1:                   # of a term of several words only one was misheard
            for right, wrong in pairs:
                if right != wrong:
                    near.setdefault(right, []).append(wrong)
    spellings = {w: [w] + near.get(w, []) for w in words}
    spoken = {bare for s in segments for bare in re.findall("[\uac00-\ud7a3]+|[A-Za-z]+", s["text"])}
    for w in words:                          # Feature finds its Korean spelling, and the other way round
        same = {said_in_korean(x, w) for x in spoken} if w.isascii() else {x.casefold() for x in spoken if said_in_korean(w, x)}
        spellings[w] += sorted(same - {""} - set(spellings[w]))
    also = sorted({x for v in spellings.values() for x in v[1:]})
    hits = [s for s in segments if all(any(x in s["text"].casefold() for x in v) for v in spellings.values())]
    if also:
        print(f"also looked for: {', '.join(also)}")
    print(f"{len(hits)} caption line(s) contain {args.query!r}" + (f"; showing {args.max}" if len(hits) > args.max else ""))
    for seg in hits[:args.max]:
        # with word times, point at the word itself: a long line can start on an earlier frame
        t = next((w[0] for w in seg.get("w") or [] if words and any(x in w[1].casefold() for x in spellings[words[0]])), seg["t"])
        fr = frame_at(manifest, t)
        print(f"  [{fmt_ts(t)}] frame #{fr['n']:03d} sheet {fr['sheet']}: {seg['text']}")
    return 0


def read_terms(path: Path) -> list:
    """One term per line or separated by commas; '#' starts a comment; duplicates dropped."""
    if not path.is_file():
        raise YtFramesError(f"terms file not found: {path}")
    terms = []
    for line in path.read_text(encoding="utf-8").splitlines():
        for term in re.split(r"[,;\t]", line.split("#", 1)[0]):
            term = " ".join(term.split())
            if term and term.casefold() not in (t.casefold() for t in terms):
                terms.append(term)
    return terms


def fit_terms(terms: list, count, limit: int):
    """The leading terms whose joined text stays within limit tokens, and the rest.
    The recognizer cuts a longer hint silently, in the middle of a term."""
    used = len(terms)
    while used and count(" " + ", ".join(terms[:used])) > limit:
        used -= 1
    return terms[:used], terms[used:]


def decode_audio(path: Path, start: float, end):
    """Sound samples as 16 kHz mono floats, decoded by ffmpeg with the format pinned."""
    import numpy as np
    cmd = [shutil.which("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error",
           "-f", "ogg" if path.suffix == ".opus" else "mov", "-protocol_whitelist", "file,pipe"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", str(path), "-map", "0:a:0", "-vn"]
    if end is not None:
        cmd += ["-t", f"{end - start:.3f}"]
    proc = subprocess.run(cmd + ["-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if proc.returncode != 0 or not proc.stdout:
        tail = proc.stderr.decode("utf-8", "replace").strip().splitlines()[-3:]
        raise YtFramesError("could not decode the sound" + (":\n  " + "\n  ".join(tail) if tail else ""))
    return np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def snap_to_sound(segments: list, samples, rate: int = 16000) -> None:
    """Correct words that the recognizer dated inside a pause, in place.

    After a pause it often dates the first word of a sentence too early: somewhere
    in the silence, or glued to the end of the sentence before. That would put the
    sentence on the previous slide. Two repairs, both measured on the sound itself:
    a first word more than 1 s away from the second one moves to the sound just
    before the second; any word that starts in silence moves to where sound begins.
    Where the background is never quiet (music under speech) only the first applies.

    segments hold "w": [[start, word, ...], ...] and "ends": [end, ...], in seconds
    within samples.
    """
    import numpy as np
    hop = rate // 50                                     # 20 ms
    count = len(samples) // hop
    if count < 3:
        return
    level = np.sqrt((samples[:count * hop].reshape(count, hop) ** 2).mean(axis=1))
    # Loudness is judged against the nearby speech (10 s), because speakers differ.
    near = [np.percentile(level[max(0, i - 250):i + 250], 90) for i in range(0, count, 50)]
    loud = level > 0.05 * np.repeat(near, 50)[:count]
    # sound that lasts 60 ms, so a click does not count
    solid = np.flatnonzero(loud[:-2] & loud[1:-1] & loud[2:])
    # where sound begins after a real pause (0.3 s or more)
    onsets = solid[np.flatnonzero(np.diff(solid) >= 18) + 1] * 0.02
    for seg in segments:
        words = seg["w"]
        if len(words) > 1 and words[1][0] - seg["ends"][0] > 1.0:
            inside = onsets[(onsets > words[0][0]) & (onsets < words[1][0])]
            words[0][0] = round(float(inside[-1]) if len(inside) else words[1][0], 2)
    after = float("inf")
    for word in (w for seg in reversed(segments) for w in reversed(seg["w"])):
        at = int(np.searchsorted(solid, int(word[0] / 0.02)))
        if at < len(solid):
            quiet_from = solid[at - 1] + 3 if at else 0
            onset = float(solid[at]) * 0.02
            if solid[at] - quiet_from >= 15 and onset - word[0] > 0.1:
                word[0] = round(max(word[0], min(onset, after)), 2)
        after = word[0]


LINE_SECONDS = 10.0


def split_lines(segments: list) -> list:
    """Cut recognizer segments, which can run for half a minute, into short lines: after
    a sentence, at a pause of 1 s, or once a line is LINE_SECONDS long. A line belongs to
    one frame, so a long one would pile the words of several slides onto the first."""
    out = []
    for seg in segments:
        line = []
        for i, word in enumerate(seg["w"]):
            line.append(i)
            last = i + 1 == len(seg["w"])
            if not last:
                gap = seg["w"][i + 1][0] - max(seg["ends"][i], word[0])
                long = seg["w"][i + 1][0] - seg["w"][line[0]][0] > LINE_SECONDS
                if not (word[1].endswith((".", "?", "!", "\u3002")) or gap >= 1.0 or long):
                    continue
            words = [seg["w"][k] for k in line]
            # the recognizer's own spacing: "front" + "-facing", and languages without spaces
            text = "".join(seg["raw"][k] + ("(?)" if seg["w"][k][2] < UNSURE else "") for k in line)
            out.append({"t": words[0][0], "d": round(max(0.0, seg["ends"][i] - words[0][0]), 2),
                        "text": " ".join(text.split()), "w": words, "ends": [seg["ends"][k] for k in line]})
            line = []
        if not seg["w"]:
            out.append(seg)
    return out


# ------------------------------------------------------------------ English terms said in Korean

# A Korean lecture shows "Feature Importance" and says it in Korean sounds. Both spellings are
# reduced to the same rough sounds: consonants in lower case, vowels as classes. Korean spells
# loanwords by rule (never a tense consonant, only seven final ones), which tells most
# ordinary Korean words apart.
_KO_FIRST = ("g", None, "n", "d", None, "l", "m", "b", None, "s", None, "", "j", None, "c", "k", "t", "p", "h")
_KO_LAST = {0: "", 1: "K", 4: "n", 8: "l", 16: "m", 17: "B", 19: "T", 21: "N"}
_KO_VOWEL = "AEAEOEOEOAEEOUOEUU II"
_EN_SOUNDS = [(r"[ts]ion", "sOn"), (r"ture", "cO"), (r"tch|ch", "c"), (r"dge", "j"), (r"sh", "s"), (r"th", "z"),
              (r"ph", "p"), (r"ck|qu|q", "k"), (r"x", "ks"), (r"ght", "t"), (r"gh", ""), (r"wh?", ""), (r"ng", "N"),
              (r"age$", "Ej"), (r"sign", "jAn"), (r"es?$|(?<=[^aeiou])ed$", ""), (r"y", "I"), (r"c(?=[eiy])", "s"),
              (r"g(?=[eiy])", "y"), (r"[ck]", "k"), (r"g", "g"), (r"[jz]", "j"), (r"[pf]", "p"), (r"[bv]", "b"),
              (r"t", "t"), (r"d", "d"), (r"(?<=[aeiou])s(?=[aeiou])", "z"), (r"s", "s"), (r"l", "l"),
              (r"r(?=[aeiouy])", "l"), (r"m", "m"), (r"n", "n"), (r"h(?=[aeiouy])", "h"), (r"ee|ea|ie|ei", "e"),
              (r"oo|ou|ow|au|aw", "o"), (r"ai|ay", "a"), (r"([aeiou])", None), (r".", "")]
_EN_RX = re.compile("|".join(f"(?P<r{i}>{a})" for i, (a, _) in enumerate(_EN_SOUNDS)))
_ALSO = {"K": "kg", "B": "pb", "T": "tds", "N": "n", "a": "AEOI", "e": "EIO", "i": "IAO", "o": "OUA", "u": "UOI",
         "z": "sdj", "y": "gj"}
_CLOSE = {frozenset(p) for p in ("gk", "bp", "dt", "sj", "ct", "jc", "sT", "sc")}
_VOWELS = frozenset("AEIOUaeiou")
_KO_ENDING = re.compile(r"(?:\uc774\ub77c\ub294|\ub77c\ub294|\uc774\ub77c\uace0|\ub77c\uace0|\uc774\ub77c\ub4e0\uc9c0|\ub77c\ub4e0\uc9c0|"
                        r"\uc5d0\uc11c\ub294|\uc5d0\uc11c|\uc5d0\ub294|\uc5d0\ub3c4|\uc73c\ub85c|\ub4e4\uc744|\ub4e4\uc774|\ub4e4\uc740|\ub4e4\uc758|\ub4e4|"
                        r"\ud558\uace0|\uae4c\uc9c0|\ubd80\ud130|\ucc98\ub7fc|\ubcf4\ub2e4|\uc774\ub098|\uc778\ub370\uc694|\uc785\ub2c8\ub2e4|\uc774\uc8e0|\uc8e0|"
                        r"\uc774\uace0|\uc774\ub2e4|[\ub85c\ub97c\uc744\uc774\uac00\uc740\ub294\uc758\uc5d0\uc640\uacfc\ub3c4\ub9cc\ub098\ub780])$")


@functools.lru_cache(maxsize=20000)
def ko_stems(word: str) -> list:
    """A Korean word, then the same without its last one or two particles."""
    out = [word]
    for _ in range(2):
        short = _KO_ENDING.sub("", out[-1])
        if len(short) < 2 or short == out[-1]:
            break
        out.append(short)
    return out


@functools.lru_cache(maxsize=20000)
def _ko_sound(word: str):
    """The rough sounds of a Korean spelling, or None when it cannot be a loanword."""
    out = ""
    for ch in word:
        k = ord(ch) - 0xAC00
        if not 0 <= k < 11172 or _KO_FIRST[k // 588] is None or k % 28 not in _KO_LAST:
            return None
        out += _KO_FIRST[k // 588] + _KO_VOWEL[k % 588 // 28].strip() + _KO_LAST[k % 28]
    return re.sub(r"(.)\1+", r"\1", out)


@functools.lru_cache(maxsize=2000)
def _en_sound(word: str) -> str:
    def one(m):
        sound = _EN_SOUNDS[int(m.lastgroup[1:])][1]
        return m.group(0) if sound is None else sound
    out = re.sub(r"(.)\1+", r"\1", _EN_RX.sub(one, word.lower()))
    return out + "I" if out[-1:] in ("j", "c") else out


def _likeness(ko: str, en: str) -> float:
    def alone(x):
        return 0.35 if x in _VOWELS else 1.0

    def pair(x, y):
        if x == y or y in _ALSO.get(x, "") or x in _ALSO.get(y, ""):
            return 0.0
        if (x in _VOWELS) != (y in _VOWELS):
            return 2.0
        return 0.5 if x in _VOWELS or frozenset((x, y)) in _CLOSE else 1.0
    row = [0.0]
    for y in en:
        row.append(row[-1] + alone(y))
    for x in ko:
        new = [row[0] + alone(x)]
        for j, y in enumerate(en, 1):
            new.append(min(row[j] + alone(x), new[-1] + alone(y), row[j - 1] + pair(x, y)))
        row = new
    return 1 - row[-1] / (0.7 * max(len(ko), len(en), 1))


def said_in_korean(korean: str, latin: str, sure: bool = False) -> str:
    """The part of a Korean word that sounds like the Latin-script word, or "". With sure,
    short sounds are refused: they also fit ordinary Korean words."""
    if not re.fullmatch("[\uac00-\ud7a3]{2,20}", korean) or not re.fullmatch("[A-Za-z]{4,30}", latin):
        return ""
    if sure and korean in ("\ubcf4\ud1b5", "\ubcf4\uc2e4", "\uc870\uac74\uc744"):     # "usually", "will see", "the condition": not button, visual, orthogonal
        return ""
    en = _en_sound(latin)
    hard = sum(x not in _VOWELS for x in en)
    if hard < 2 or (sure and hard < 3):
        return ""
    best = (0.0, "")
    for stem in ko_stems(korean):
        ko = _ko_sound(stem)
        if not ko or abs(sum(x not in _VOWELS for x in ko) - hard) > 0.2 * max(len(ko), len(en)):
            continue                         # too different in length to reach the mark below
        like = _likeness(ko, en)
        if like >= max(best[0], 0.95 if hard < 3 else 0.8 if len(stem) > 3 else 0.85):
            best = (like, stem)
    return best[1]


def latin_words(text: str) -> list:
    """The Latin-script words of a name: CloudBlobClient, sign_in and "Feature Importance" alike."""
    return re.findall(r"[A-Z]?[a-z]+|[A-Z]{2,}(?![a-z])", text)


def _letters(word: str) -> str:
    """Korean syllables as their letters, so that one wrong vowel is one difference."""
    import unicodedata
    return unicodedata.normalize("NFD", word)


def near_phrases(segments: list, terms: list) -> list:
    """[(heard, term, times)]: a term of several words of which one was heard as a similar
    word: "reading entry" where the board says "leading entry". The other words vouch for it."""
    import difflib

    def plain(word):
        """In lower case, without marks and Korean particles: "entry" for an entry with one."""
        low = re.sub(r"^\W+|\W+$", "", word).casefold()
        latin = re.match("([a-z]{2,})[\uac00-\ud7a3]{1,4}$", low)
        return latin.group(1) if latin else ko_stems(low)[-1] if re.fullmatch("[\uac00-\ud7a3]{2,20}", low) else low

    heard = [plain(w[1]) for s in segments for w in s["w"]]
    wanted = {tuple(plain(p) for p in t.split()): t for t in terms if 2 <= len(t.split()) <= 5}
    found = {}
    for want, term in wanted.items():
        for i in range(len(heard) - len(want) + 1):
            got = tuple(heard[i:i + len(want)])
            odd = [k for k in range(len(want)) if got[k] != want[k]]
            if len(odd) != 1 or got in wanted:
                continue
            a, b = got[odd[0]], want[odd[0]]
            if min(len(a), len(b)) >= 3 and a not in b and b not in a \
                    and difflib.SequenceMatcher(None, _letters(a), _letters(b)).ratio() >= 0.75:
                key = (" ".join(got), term)
                found[key] = found.get(key, 0) + 1
    return [(got, term, n) for (got, term), n in found.items()]


def near_misses(segments: list, terms: list) -> list:
    """[(heard, term, times)]: words that look like an on-screen term but are not it.
    Only reported, never corrected: the speaker may have meant the other word."""
    import difflib
    # an ordinary word inside a longer term ("ground" in "ground range") is not a name to look out for
    known = {p.casefold(): p for t in terms for p in t.split()
             if len(p) >= 4 and not (" " in t and p.isascii() and p.islower())}
    counts = {}
    # a capital at the start of a line ("More") says nothing about the word being a name
    for word in (w[1].lower() if n == 0 and w[1].istitle() else w[1] for s in segments for n, w in enumerate(s["w"])):
        bare = re.sub(r"^\W+|\W+$", "", re.sub(r"['\u2019]s\b", "", word))
        korean = re.fullmatch("[\uac00-\ud7a3]+", bare)
        if korean:                           # without its particles: they are no misspelling
            bare = ko_stems(bare)[-1]
        if len(bare) >= (3 if korean else 4):
            counts[bare] = counts.get(bare, 0) + 1
    found = []
    for bare, times in counts.items():
        low = bare.casefold()
        if low in known or any(low.startswith(k) or k.startswith(low) or low in re.split(r"\W", k) for k in known):
            continue
        if re.fullmatch("[\uac00-\ud7a3]+", low):
            if any(low in k or k in low for k in known):
                continue                     # part of the term, or a compound with it
            letters = {_letters(k): k for k in known if re.search("[\uac00-\ud7a3]", k)}
            best = [letters[x] for x in difflib.get_close_matches(_letters(low), letters, n=1, cutoff=0.8)]
        elif re.search("[\uac00-\ud7a3]", low):  # half Latin, half Korean: a name it could not spell
            latin, korean = re.match("([a-z]*)(.*)", low).groups()
            sound = next((x for x in map(_ko_sound, reversed(ko_stems(korean))) if x), None)
            best = [k for k in known if sound and latin and k.isalpha() and k.isascii()
                    and _likeness(latin + sound, _en_sound(k)) >= 0.75][:1]
        else:
            best = difflib.get_close_matches(low, known, n=1, cutoff=0.72)
        # an ordinary word ("files") is no mishearing of a name ("Liles")
        if best and not (bare.isascii() and bare.islower() and not known[best[0]].islower()):
            found.append((bare, known[best[0]], times))
    return sorted(found + near_phrases(segments, terms), key=lambda f: -f[2])


def asr_segment(seg) -> dict:
    """One recognizer segment in transcript.json's shape."""
    words = [[round(w.start, 2), w.word.strip(), round(w.probability, 2)]
             for w in seg.words or [] if w.word.strip()]
    text = "".join(w.word + ("(?)" if w.probability < UNSURE else "") for w in seg.words or []) or seg.text
    return {"t": words[0][0] if words else round(seg.start, 2), "d": round(seg.end - seg.start, 2),
            "text": " ".join(text.split()), "w": words,
            "ends": [w.end for w in seg.words or [] if w.word.strip()],
            "raw": [w.word for w in seg.words or [] if w.word.strip()]}


def quiet_vad() -> None:
    """Let the recognizer's speech detector hear every sound at the same modest level.

    It takes loud narrow-band speech (a phone call, an old recording) for noise and drops it:
    in one call it kept 5 of 300 seconds. The same sound turned down is recognized. Only
    the detector gets the quieter copy, the words are read from the original."""
    import numpy as np
    from faster_whisper import transcribe as inner
    detect = getattr(inner, "get_speech_timestamps", None)
    if detect is None or getattr(detect, "quiet", False):
        return

    def quieter(audio, *rest, **options):
        n = len(audio) // 320
        if n:
            level = float(np.percentile(np.sqrt((audio[:n * 320].reshape(n, 320) ** 2).mean(1)), 95))
            if level > VAD_LEVEL:
                audio = audio * np.float32(VAD_LEVEL / level)
        return detect(audio, *rest, **options)
    quieter.quiet = True
    inner.get_speech_timestamps = quieter


def word_gaps(segments: list, total: float, longest: float = 5.0) -> list:
    """[(start, end)] of the stretches of at least longest seconds without a word."""
    said = sorted((w[0], min(end, w[0] + 1.5)) for s in segments for w, end in zip(s["w"], s["ends"]))
    gaps, at = [], 0.0
    for a, b in said + [(total, total)]:
        if a - at >= longest:
            gaps.append((at, a))
        at = max(at, b)
    return gaps


def wordless(segments: list, samples, longest: float = 5.0) -> list:
    """[(start, end)] of the stretches that are not quiet and yet have no words."""
    import numpy as np
    n = len(samples) // 1600
    if not n:
        return []
    energy = (samples[:n * 1600].reshape(n, 1600) ** 2).mean(1)
    if not energy.any():
        return []
    db = 20 * np.log10(np.sqrt(energy) + 1e-6)
    # The relative threshold can be lower than digital silence on a mostly silent track.
    # Require nonzero signal somewhere in the same one-second window.
    width = min(n, 10)
    window = np.ones(width) / width
    audible = np.convolve(energy > 0, window, mode="same") > 0
    loud = audible & (np.convolve(db, window, mode="same") > np.percentile(db, 95) - 20)
    free = np.zeros(n, dtype=bool)
    for a, b in word_gaps(segments, n / 10, longest):
        free[int(a * 10) + 5:max(0, int(b * 10) - 5)] = True
    edges = np.flatnonzero(np.diff(np.concatenate([[False], loud & free, [False]]).astype(int)))
    return [(a / 10, b / 10) for a, b in zip(edges[::2], edges[1::2]) if (b - a) / 10 >= longest]


# What the recognizer is known to make up for music and noise: the ends of the videos it learned from
_MADE_UP = re.compile("\uc2dc\uccad\ud574 ?\uc8fc\uc154\uc11c|\uad6c\ub3c5|\uc88b\uc544\uc694|\ub2e4\uc74c ?\uc601\uc0c1|\uc790\ub9c9|"
                      "MBC|KBS|SBS|for watching|subscribe|subtitles|amara", re.I)


def without_echoes(segments: list) -> tuple:
    """(segments, lines left out): the same line six times or more in half a minute, or one word
    or phrase six times or more filling half a line, is mostly the recognizer stuck on weak speech, often
    with a hint term. Garbled lines in between go too.
    The second try then reads the span again without hints. (Four times would be too few:
    one speaker really said a catchphrase four times in nine seconds.)"""
    def bare(text):
        return re.sub(r"[\W_]+", "", text.replace("(?)", "")).casefold()
    times = {}
    for seg in segments:
        if len(bare(seg["text"])) >= 6:
            times.setdefault(bare(seg["text"]), []).append(seg["t"])
    spans = []                                           # (start, end, the repeated text)
    for text, ts in times.items():
        ts.sort()
        inside = [k for k in range(len(ts) - 5) if ts[k + 5] - ts[k] <= 30]
        if inside:
            spans.append((ts[inside[0]], ts[inside[-1] + 5], text))

    for seg in segments:
        words = [bare(w) for w in seg["text"].split() if bare(w)]
        for size in range(1, 5):                         # "Hermitian operator, Hermitian operator, ..." is one of two words
            phrases = [tuple(words[k:k + size]) for k in range(len(words) - size + 1)]
            if size == 1:
                most = max(sorted(set(phrases)), key=phrases.count, default=())
                often = phrases.count(most)
            else:                                        # back to back only: "not too hot, not too cold, ..." is speech
                most, often, runs = (), 0, {}
                for k, phrase in enumerate(phrases):
                    runs[k] = 1 + (runs[k - size] if k >= size and phrases[k - size] == phrase else 0)
                    if runs[k] > often:
                        most, often = phrase, runs[k]
            if often >= 6 and size * often >= 0.5 * len(words):
                a, b, phrase = seg["t"], seg["t"] + seg["d"], "".join(most)
                for near in sorted(segments, key=lambda x: x["t"]):      # it often goes on in lines of its own
                    if b < near["t"] <= b + 5 and not bare(near["text"]).replace(phrase, ""):
                        b = near["t"] + near["d"]
                        spans.append((near["t"], b, bare(near["text"])))
                spans.append((a, b, bare(seg["text"])))
                break

    def echo(seg):
        sure = [w[2] for w in seg["w"]]
        weak = not sure or sum(sure) / len(sure) < 0.5
        return any(a - 5 <= seg["t"] <= b + 5 and (text == bare(seg["text"]) or weak) for a, b, text in spans)
    out = [s for s in segments if spans and echo(s)]
    return [s for s in segments if s not in out], out


def second_try(model, samples, segments: list, lang) -> tuple:
    """Lines for the stretches the first pass went over without a word although the speech
    detector hears someone: (lines, stretches that gave some, stretches tried).

    The recognizer reads 30 s at a time. Where a loud speaker is followed by a quiet one, a
    question from the back of the room, it tends to stop after the loud one. Alone, the
    stretch is read. No hint this time: on weak speech it would only invite its own words."""
    from faster_whisper import transcribe as inner
    rate = 16000
    heard = [(s["start"] / rate, s["end"] / rate) for s in inner.get_speech_timestamps(samples)]
    lines, hits, tried = [], [], []
    for a, b in word_gaps(segments, len(samples) / rate):
        if sum(max(0.0, min(b, y) - max(a, x)) for x, y in heard) < 3.0:
            continue
        tried.append((a, b))
        found, _ = model.transcribe(samples[int(a * rate):int(b * rate)], language=lang, beam_size=5,
                                    word_timestamps=True, vad_filter=True, condition_on_previous_text=False)
        got = 0
        for seg in found:
            item = asr_segment(seg)
            sure = [w[2] for w in item["w"]]
            if len(sure) < 2 or sum(sure) / len(sure) < 0.5 or _MADE_UP.search(item["text"]):
                continue
            for w in item["w"]:
                w[0] = round(w[0] + a, 2)
            item["t"], item["ends"] = round(item["t"] + a, 2), [e + a for e in item["ends"]]
            lines.append(item)
            got += 1
        if got:
            hits.append((a, b))
    return lines, hits, tried


def untimed(segments: list) -> list:
    """Lines whose words could not be placed in the sound carry no confidence either, and are
    often a garbled double of their neighbours: left out where other lines cover half of
    their time, else marked "(?)" as a whole."""
    timed = [(seg["w"][0][0], max(seg["ends"])) for seg in segments if seg["w"]]
    kept = []
    for seg in segments:
        if not seg["w"]:
            a, b = seg["t"], seg["t"] + max(seg["d"], 0.1)
            covered, at = 0.0, a
            for x, y in sorted(timed):
                covered += max(0.0, min(b, y) - max(at, x))
                at = max(at, min(b, y))
            if covered >= 0.5 * (b - a):
                continue
            seg["text"] += "(?)"
        kept.append(seg)
    return kept


def unfinished(path: Path, key: list) -> list:
    """The lines an interrupted run of the same transcription saved, or none."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        return saved["segments"] if saved["key"] == key and saved["segments"] else []
    except (OSError, ValueError, KeyError, TypeError):
        return []


def cmd_transcribe(args) -> int:
    bundle = Path(args.dir)
    if args.discard:
        for name in (ASR_NAME, ASR_TEXT, ASR_PART):
            (bundle / name).unlink(missing_ok=True)
        print("removed the transcription; the video's own captions are used again")
        return 0
    manifest = load(bundle)
    audio = manifest.get("audio") or {}
    if not audio.get("available"):
        raise YtFramesError("this bundle has no sound (" + (audio.get("reason") or "it was made by an older ytframes")
                            + "); make it again with the current ytframes.py")
    if audio.get("file") not in AUDIO_NAMES:
        raise YtFramesError("manifest names an unexpected audio file")
    path = bundle / audio["file"]
    if not path.is_file():
        part = (manifest["files"].get(audio["file"]) or {}).get("part", "another zip part")
        raise YtFramesError(f"{audio['file']} is not in this folder; it is in {part}. Open the bundle with that part too.")
    if not _is_audio(path):
        raise YtFramesError(f"{audio['file']} is not the audio file it claims to be; refusing to open it")
    if not shutil.which("ffmpeg"):
        raise YtFramesError("ffmpeg is needed to read the sound and was not found")
    base = float(audio["start"])
    partial = args.start is not None or args.end is not None
    first = max(0.0, (args.start or base) - base)
    last = None if args.end is None else args.end - base
    if first >= audio["duration"] or (last is not None and last <= first):
        raise YtFramesError(f"that span is outside the sound, which covers {fmt_ts(base)} - "
                            f"{fmt_ts(base + audio['duration'])}")
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise YtFramesError("the faster-whisper package is needed: pip install faster-whisper") from None
    terms = read_terms(Path(args.terms)) if args.terms else []
    try:
        model = WhisperModel(args.model, device="auto", compute_type="int8")
    except Exception as exc:  # download and model errors come in many types
        raise YtFramesError(f"could not load the speech model {args.model!r}. It is downloaded from huggingface.co "
                            f"on first use. Details: {str(exc)[:300]}") from None
    # the recognizer keeps max_length // 2 - 1 = 223 tokens of hint
    terms, cut = fit_terms(terms, lambda text: len(model.hf_tokenizer.encode(text, add_special_tokens=False).ids), 220)
    if cut:
        print(f"note: the hint is full; {len(cut)} term(s) at the end were not used: {', '.join(cut[:8])}")
    lang = args.lang or (manifest["source"].get("language") or "").split("-")[0] or None
    if not args.lang and lang:
        from faster_whisper.tokenizer import _LANGUAGE_CODES
        lang = lang.lower() if lang.lower() in _LANGUAGE_CODES else None
    samples = decode_audio(path, first, last)
    print(f"transcribing {fmt_ts(len(samples) / 16000)} of sound with {args.model}, {len(terms)} hint term(s) ...",
          flush=True)
    quiet_vad()
    key = [args.model, args.lang, terms, audio["file"], audio["duration"]]
    segments = [] if partial else unfinished(bundle / ASR_PART, key)
    done = max(segments[-1]["ends"] or [segments[-1]["t"] + segments[-1]["d"]]) if segments else 0.0
    if done:
        print(f"  going on at {fmt_ts(base + done)}, where an earlier run stopped", flush=True)
    try:
        found, info = model.transcribe(samples[int(done * 16000):], language=lang, hotwords=", ".join(terms) or None, beam_size=5,
                                       word_timestamps=True, vad_filter=True, condition_on_previous_text=False)
        told = done
        for seg in found:
            item = asr_segment(seg)
            item["t"], item["ends"] = round(item["t"] + done, 2), [e + done for e in item["ends"]]
            item["w"] = [[round(w[0] + done, 2), *w[1:]] for w in item["w"]]
            if item["text"]:
                segments.append(item)
            if seg.end + done - told >= 300:
                told = seg.end + done
                print(f"  ... {fmt_ts(base + first + told)}", flush=True)
                if not partial:
                    part = bundle / (ASR_PART + ".new")
                    part.write_text(json.dumps({"key": key, "segments": segments}, ensure_ascii=False), encoding="utf-8")
                    part.replace(bundle / ASR_PART)
    except ValueError as exc:
        raise YtFramesError(f"the recognizer refused the request: {str(exc)[:300]}") from None
    segments, echoes = without_echoes(segments)
    more, hits, _ = second_try(model, samples, segments, info.language)
    if more:
        segments = sorted(segments + more, key=lambda s: s["t"])
        print(f"went back to {len(hits)} stretch(es) that the first pass had left without words and read {len(more)} more "
              f"line(s): {', '.join(fmt_ts(a + base + first) + ' - ' + fmt_ts(b + base + first) for a, b in hits[:8])}"
              f"{' ...' if len(hits) > 8 else ''}. Often another, quieter speaker")
    if echoes:                                           # nothing better was read there: they stay, marked
        again = [s for s in echoes if not any(a <= s["t"] <= b for a, b in hits)]
        for seg in again:
            seg["text"] += "" if seg["text"].endswith("(?)") else "(?)"
            for word in seg["w"]:
                word[2] = min(word[2], 0.1)
        segments = sorted(segments + again, key=lambda s: s["t"])
        print(f"{len(echoes)} line(s) between {fmt_ts(min(s['t'] for s in echoes) + base + first)} and {fmt_ts(max(s['t'] for s in echoes) + base + first)} "
              f"were the recognizer repeating itself: {len(echoes) - len(again)} replaced, {len(again)} kept and marked (?)")
    segments = untimed(segments)
    missing = wordless(segments, samples)
    snap_to_sound(segments, samples)
    segments = split_lines(segments)
    for seg in segments:                                 # from the decoded span's clock to the video's
        for word in seg["w"]:
            word[0] = round(word[0] + base + first, 2)
        seg.pop("ends"), seg.pop("raw", None)
        end = seg["t"] + seg["d"] + base + first
        seg["t"] = seg["w"][0][0] if seg["w"] else round(seg["t"] + base + first, 2)
        seg["d"] = round(max(0.0, end - seg["t"]), 2)
    segments.sort(key=lambda s: s["t"])
    lost = sum(b - a for a, b in missing)
    if lost >= max(10.0, 0.05 * len(samples) / 16000):
        some = ", ".join(f"{fmt_ts(a + base + first)} - {fmt_ts(b + base + first)}" for a, b in missing[:8])
        print(f"! {fmt_ts(lost)} of sound that is not quiet got no words: {some}{' ...' if len(missing) > 8 else ''}. "
              "Music and noise do that, and so does speech that was missed: look at the screen there, and do not say nobody spoke")
    if not segments:
        print("no speech was found in this span; nothing was saved")
        return 0
    unsure = sum(1 for s in segments for w in s["w"] if w[2] < UNSURE)
    print(f"{len(segments)} lines, language {info.language}, {unsure} low-confidence word(s) marked (?)")
    heard = "".join(s["text"] for s in segments).replace("(?)", "").replace(" ", "").casefold()
    unheard = [t for t in terms if t.replace(" ", "").casefold() not in heard]
    spoken = {re.sub(r"^\W+|\W+$", "", w[1]) for s in segments for w in s["w"]}
    korean = {}                              # {(Korean spelling, word of a term)}: the same word in both scripts
    for word in {p.casefold(): p for t in unheard for p in latin_words(t)}.values():
        for stem in {said_in_korean(x, word, sure=True) for x in spoken} - {""}:
            korean.setdefault(word, set()).add(stem)
    if korean:
        print("terms on screen that seem to be said in Korean: "
              + ", ".join(f"{'/'.join(sorted(v))} = {k}?" for k, v in sorted(korean.items())[:20]))
    unheard = [t for t in unheard if not (latin_words(t) and all(p.casefold() in heard or p.casefold() in {k.casefold() for k in korean} for p in latin_words(t)))]
    if unheard:
        print(f"hint terms not found in the speech ({len(unheard)}): {', '.join(unheard[:20])}")
    close = near_misses(segments, terms)
    if close:
        print("words close to a term on screen; check each against the picture before you quote it: "
              + ", ".join(f"{heard} x{n} ({term}?)" for heard, term, n in close[:15]))
    if partial:
        for seg in segments:
            print(f"  [{fmt_ts(seg['t'])}] {seg['text']}")
        print("this was a trial of one span, so nothing was saved; run without --start/--end for the whole sound")
        return 0
    asr = {"model": args.model, "lang": info.language, "terms": terms, "near": [[h, t] for h, t, _ in close],
           "segments": segments}
    (bundle / ASR_NAME).write_text(json.dumps(asr, ensure_ascii=False), encoding="utf-8")
    (bundle / ASR_PART).unlink(missing_ok=True)
    manifest = load(bundle)
    lines = []
    for sh in manifest["sheets"]:
        lines.append(f"== sheet {sh['n']} ({fmt_ts(sh['t_start'])} - {fmt_ts(sh['t_end'])}) {sh['file']}")
        for fr in manifest["frames"]:
            if fr["sheet"] == sh["n"]:
                more = f" (+{fr['skipped_changes']} changes not shown)" if fr.get("skipped_changes") else ""
                lines.append(f"#{fr['n']:03d} {fmt_ts(fr['t'])}-{fmt_ts(fr['until'])}{more} | "
                             + (caption_text(fr, segments) or "(no speech)"))
        lines.append("")
    (bundle / ASR_TEXT).write_text("\n".join(lines), encoding="utf-8")
    print(f"saved. Read {bundle / ASR_TEXT}; at, find, frames, zoom, strip and plan now use these words")
    return 0


def cmd_words(args) -> int:
    bundle = Path(args.dir)
    manifest = load(bundle)
    start, end = parse_ts(args.start), parse_ts(args.end)
    if end < start:
        raise YtFramesError("END must not be earlier than START")
    segments = _segments(bundle, manifest)
    if args.lines:
        shown = None
        for seg in segments:
            if start - 1e-6 <= seg["t"] + max(0.0, seg.get("d") or 0) and seg["t"] <= end + 1e-6:
                fr = frame_at(manifest, seg["t"])
                if fr["n"] != shown:
                    shown = fr["n"]
                    print(f" over frame #{shown:03d} (from {fmt_ts(fr['t'])}, sheet {fr['sheet']}):")
                print(f"  [{fmt_ts(seg['t'])}] {seg['text']}")
        return 0
    if not any(s.get("w") for s in segments):
        raise YtFramesError("the captions of this bundle have no word times"
                            + ("; run transcribe first" if (manifest.get("audio") or {}).get("available") else ""))
    words = [w for s in segments for w in s.get("w") or [] if start - 1e-6 <= w[0] <= end + 1e-6]
    print(f"{len(words)} word(s) from {fmt_ts(start)} to {fmt_ts(end)}")
    shown = None
    for w in words:
        fr = frame_at(manifest, w[0])
        if fr["n"] != shown:
            shown = fr["n"]
            print(f" over frame #{shown:03d} (from {fmt_ts(fr['t'])}):")
        unsure = "  (?)" if len(w) > 2 and w[2] < UNSURE else ""
        print(f"  {fmt_ts(w[0])}.{int(w[0] * 10 + 1e-6) % 10}  {w[1]}{unsure}")
    return 0


def _range(manifest: dict, start_text: str, end_text: str):
    start, end = parse_ts(start_text), parse_ts(end_text)
    if end < start:
        raise YtFramesError("END must not be earlier than START")
    first = frame_at(manifest, start)
    chosen = [f for f in manifest["frames"] if f["n"] >= first["n"] and f["t"] <= end + 1e-6]
    return start, end, chosen or [first]


def cmd_frames(args) -> int:
    bundle = Path(args.dir)
    manifest = load(bundle)
    start, end, chosen = _range(manifest, args.start, args.end)
    print(f"{len(chosen)} kept frame(s) cover {fmt_ts(start)} - {fmt_ts(end)}")
    for fr in chosen:
        path = bundle / fr["file"] if fr.get("file") else None
        where = str(path) if path and path.is_file() else "(full frame not in this folder)"
        more = f"  (+{fr['skipped_changes']} changes not shown)" if fr.get("skipped_changes") else ""
        print(f"  #{fr['n']:03d}  {fmt_ts(fr['t'])} - {fmt_ts(fr['until'])}{more}  sheet {fr['sheet']} tile {fr['tile']}  {where}")
    return 0


def cmd_zoom(args) -> int:
    bundle = Path(args.dir)
    manifest = load(bundle)
    start, end, chosen = _range(manifest, args.start, args.end)
    have = [f for f in chosen if f.get("file") and (bundle / f["file"]).is_file()]
    if not have:
        raise YtFramesError("the full-size frames for that range are not in this folder; "
                            "open the bundle with all of its parts, or read the sheet instead")
    skipped = len(have) - args.max
    if skipped > 0:
        step = (len(have) - 1) / (args.max - 1) if args.max > 1 else 0
        have = [have[round(i * step)] for i in range(args.max)]
    cols = max(1, min(args.cols, len(have)))
    rows = -(-len(have) // cols)
    out = Path(args.out) if args.out else bundle / f"zoom_{int(start):06d}_{int(end):06d}.jpg"
    step_s = 1.0 / manifest["sampling"]["fps"]
    segments = _segments(bundle, manifest)
    tiles = [{"path": bundle / f["file"],
              "label": frame_label(f["n"], f["t"], f["until"], step_s, f.get("skipped_changes") or 0),
              "text": caption_text(f, segments)} for f in have]
    set_font(args.font)
    text_lines = 0
    if segments and args.caption_lines > 0 and font_covers(_font(TEXT_SIZE), "".join(t["text"] for t in tiles)):
        text_lines = args.caption_lines
    header = f"zoom {fmt_ts(start)} - {fmt_ts(end)} | {len(have)} frames"
    size, _, _ = build_sheet(tiles, cols, rows, header, out, quality=88, text_lines=text_lines)
    print(f"zoom sheet: {out}  ({size[0]}x{size[1]}, {len(have)} frames)")
    if skipped > 0:
        print(f"note: {len(chosen)} frames fall in the range; {args.max} evenly spaced ones are shown. "
              "Narrow the range or raise --max to see the rest.")
    return 0


def _proxy_hint(manifest: dict, text: str) -> str:
    return text if (manifest.get("proxy") or {}).get("available") else ""


def _proxy(bundle: Path, manifest: dict):
    """(path, ticks) of a proxy that is safe to open, or an explanation of why there is none."""
    proxy = manifest.get("proxy") or {}
    if not proxy.get("available"):
        why = proxy.get("reason") or "it was made by an older ytframes"
        raise YtFramesError(f"this bundle has no proxy video ({why}); only kept frames can be shown: use zoom")
    path = bundle / PROXY_NAME
    if not path.is_file():
        part = (manifest["files"].get(PROXY_NAME) or {}).get("part", "another zip part")
        raise YtFramesError(f"{PROXY_NAME} is not in this folder; it is in {part}. Open the bundle with that part too.")
    if not _is_mp4(path):
        raise YtFramesError(f"{PROXY_NAME} is not an MP4 file; refusing to open it")
    if not shutil.which("ffmpeg"):
        raise YtFramesError("ffmpeg is needed to read the proxy video and was not found; use zoom for kept frames")
    return path, int(proxy["ticks"])


def _tick_of(manifest: dict, t: float, ticks: int) -> int:
    smp = manifest["sampling"]
    return max(0, min(ticks - 1, int((t - smp["start"]) * smp["fps"] + 1e-6)))


def _tick_time(manifest: dict, tick: int) -> float:
    smp = manifest["sampling"]
    return smp["start"] + tick / smp["fps"]


def _tick_label(manifest: dict, tick: int) -> str:
    t = _tick_time(manifest, tick)
    label = fmt_ts(t)
    if manifest["sampling"]["fps"] > 1:
        label += f".{int(round((t % 1) * 100)):02d}"
    return label


def proxy_frames(proxy: Path, first: int, last: int, outdir: Path, manifest=None) -> list:
    """Decode proxy frames first..last (inclusive, one per tick) into outdir. Frame
    numbers, not timestamps, select them, so the result is exact. The proxy holds the pictures as
    filmed; given the manifest of a faint board, its strokes are raised as on the kept frames."""
    outdir.mkdir(parents=True, exist_ok=True)
    cmd = [shutil.which("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
           "-f", "mov", "-protocol_whitelist", "file", "-i", str(proxy), "-an", "-sn",
           "-vf", f"select='between(n\\,{first}\\,{last})',setpts=N/(FRAME_RATE*TB)",
           "-frames:v", str(last - first + 1), "-q:v", "2", "-start_number", str(first), str(outdir / "%06d.jpg")]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    files = sorted(outdir.glob("*.jpg"))
    if proc.returncode != 0 or len(files) != last - first + 1:
        tail = proc.stderr.decode("utf-8", "replace").strip().splitlines()[-3:]
        raise YtFramesError("could not read the proxy video" + (":\n  " + "\n  ".join(tail) if tail else ""))
    if manifest and manifest["sampling"].get("ink_raised"):
        from PIL import Image
        for path in files:
            with Image.open(path) as im:
                raised = raise_ink(im)
            raised.save(path, quality=92)
    return files


def cmd_still(args) -> int:
    bundle = Path(args.dir)
    manifest = load(bundle)
    proxy, ticks = _proxy(bundle, manifest)
    t = parse_ts(args.time)
    smp = manifest["sampling"]
    if t < smp["start"] - 1e-6 or t > smp["end"] + 1e-6:
        raise YtFramesError(f"{fmt_ts(t)} is outside the captured range {fmt_ts(smp['start'])} - {fmt_ts(smp['end'])}")
    tick = _tick_of(manifest, t, ticks)
    out = Path(args.out) if args.out else bundle / f"still_{tick:06d}.jpg"
    with tempfile.TemporaryDirectory(prefix="vf_still_") as tmp:
        shot = proxy_frames(proxy, tick, tick, Path(tmp), None if args.original else manifest)[0]
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(shot, out)
    fr = frame_at(manifest, _tick_time(manifest, tick))
    print(f"still at {_tick_label(manifest, tick)} (tick {tick}, proxy quality): {out}")
    if fr["tick"] == tick and fr.get("file") and (bundle / fr["file"]).is_file():
        print(f"this second is kept frame #{fr['n']:03d}; the sharper full frame is {bundle / fr['file']}")
    else:
        print(f"nearest earlier kept frame: #{fr['n']:03d} at {fmt_ts(fr['t'])} (sheet {fr['sheet']} tile {fr['tile']})")
    return 0


def parse_box(text: str) -> list:
    try:
        box = [float(v) for v in text.split(",")]
    except ValueError:
        box = []
    if len(box) != 4 or not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1):
        raise YtFramesError("--box is x0,y0,x1,y1 as fractions of the picture, e.g. 0.1,0.5,0.6,0.9")
    return box


def enlarge_part(path: Path, box: list) -> None:
    from PIL import Image
    with Image.open(path) as im:
        size = im.size
        part = im.convert("RGB").crop((int(box[0] * size[0]), int(box[1] * size[1]),
                                       max(int(box[0] * size[0]) + 1, int(box[2] * size[0])),
                                       max(int(box[1] * size[1]) + 1, int(box[3] * size[1]))))
    scale = min(size[0] / part.width, size[1] / part.height)
    part.resize((max(1, int(part.width * scale)), max(1, int(part.height * scale))), Image.LANCZOS).save(path)


def cmd_strip(args) -> int:
    bundle = Path(args.dir)
    manifest = load(bundle)
    proxy, ticks = _proxy(bundle, manifest)
    start, end = parse_ts(args.start), parse_ts(args.end)
    if end < start:
        raise YtFramesError("END must not be earlier than START")
    smp = manifest["sampling"]
    if start > smp["end"] + 1e-6 or end < smp["start"] - 1e-6:
        raise YtFramesError(f"that span is outside the captured range {fmt_ts(smp['start'])} - {fmt_ts(smp['end'])}")
    first, last = _tick_of(manifest, start, ticks), _tick_of(manifest, end, ticks)
    wanted = list(range(first, last + 1))
    thinned = len(wanted) > args.max
    if thinned:
        step = (len(wanted) - 1) / (args.max - 1) if args.max > 1 else 0
        wanted = sorted({wanted[round(i * step)] for i in range(args.max)})
    kept_by_tick = {fr["tick"]: fr for fr in manifest["frames"]}
    segments = _segments(bundle, manifest)
    tick_len = 1.0 / smp["fps"]
    box = parse_box(args.box) if args.box else None
    out = Path(args.out) if args.out else bundle / f"strip_{first:06d}_{last:06d}{'_part' if box else ''}.jpg"
    with tempfile.TemporaryDirectory(prefix="vf_strip_") as tmp:
        files = proxy_frames(proxy, first, last, Path(tmp), None if args.original else manifest)
        tiles = []
        for pos, tick in enumerate(wanted):
            t = _tick_time(manifest, tick)
            until = _tick_time(manifest, wanted[pos + 1]) if pos + 1 < len(wanted) else t + tick_len
            said = " ".join(s["text"] for s in segments if t - 1e-6 <= s["t"] < until - 1e-6)
            label = _tick_label(manifest, tick)
            if tick in kept_by_tick:
                label += f"   = kept #{kept_by_tick[tick]['n']:03d}"
            if box:
                enlarge_part(files[tick - first], box)
            tiles.append({"path": files[tick - first], "label": label, "text": said})
        cols = max(1, min(args.cols, len(tiles)))
        rows = -(-len(tiles) // cols)
        set_font(args.font)
        text_lines = 0
        if segments and args.caption_lines > 0 and font_covers(_font(TEXT_SIZE), "".join(t["text"] for t in tiles)):
            text_lines = args.caption_lines
        header = (f"strip {_tick_label(manifest, first)} - {_tick_label(manifest, last)} | "
                  f"{len(tiles)} of {last - first + 1} sampled moments | from the proxy video")
        size, _, _ = build_sheet(tiles, cols, rows, header, out, quality=88, text_lines=text_lines)
    print(f"strip sheet: {out}  ({size[0]}x{size[1]}, {len(tiles)} tiles, one per sampled moment, proxy quality)")
    if thinned:
        print(f"note: the span holds {last - first + 1} sampled moments; {len(tiles)} evenly spaced ones are shown. "
              "Narrow the span or raise --max to see every one.")
    return 0


def screen_at(bundle: Path, manifest: dict, t: float, out: Path) -> bool:
    """Write the screen at time t as a JPEG: the sharp kept frame when it still stood for
    the screen then, else that second from the proxy, else the nearest kept frame."""
    from PIL import Image
    fr = frame_at(manifest, t)
    sharp = bundle / fr["file"] if fr.get("file") else None
    if sharp and not sharp.is_file():
        sharp = None
    holds = not (fr.get("skipped_changes") or 0) and t <= fr["until"] + 1e-6
    source, tmp = sharp if holds else None, None
    try:
        if source is None:
            try:
                proxy, ticks = _proxy(bundle, manifest)
                tmp = tempfile.TemporaryDirectory(prefix="vf_screen_")
                tick = _tick_of(manifest, t, ticks)
                source = proxy_frames(proxy, tick, tick, Path(tmp.name), manifest)[0]
            except YtFramesError:
                source = sharp
        if source is None:
            return False
        with Image.open(source) as im:
            save_image(im.convert("RGB"), out, 85)
        return True
    finally:
        if tmp:
            tmp.cleanup()


def board_pages(manifest: dict) -> list:
    """The stored pictures of the board without the person, in time order."""
    pages = (manifest.get("boards") or {}).get("pages") if isinstance(manifest.get("boards"), dict) else None
    return [p for p in pages or [] if isinstance(p, dict) and p.get("file") in manifest["files"]
            and str(p["file"]).startswith("boards/")]


def board_line(page: dict) -> str:
    line = f"written {fmt_ts(page['since'])} - {fmt_ts(page['t'])}"
    if page.get("unseen"):
        line += f", {max(1, round(100 * page['unseen']))}% never seen (slanted lines)"
    if page.get("borrowed"):
        line += ", parts seen only at " + ", ".join(fmt_ts(t) for t in page["borrowed"])
    return line


def board_shot(bundle: Path, manifest: dict, t: float, out: Path) -> bool:
    """Write the first stored picture of the board without the person that is not earlier than t."""
    from PIL import Image
    page = next((p for p in board_pages(manifest) if p["t"] >= t - 1e-6 and (bundle / p["file"]).is_file()), None)
    if page is None:
        return False
    with Image.open(bundle / page["file"]) as im:
        save_image(im.convert("RGB"), out, 85)
    return True


def cmd_board(args) -> int:
    bundle = Path(args.dir)
    manifest = load(bundle)
    stored = board_pages(manifest)
    if args.at is None and not args.make:
        if not stored:
            on_board = manifest["sampling"].get("board")
            raise YtFramesError("this bundle has no pictures of a board without the person"
                                + ("; board DIR --make puts them together from the proxy video" if on_board else
                                   " (no person in front of a board was recognised; if there is one, try board DIR --at TIME)"))
        for page in stored:
            here = "" if (bundle / page["file"]).is_file() else "  [MISSING: its zip part was not provided]"
            print(f"  {page['n']:>3}  {fmt_ts(page['t']):>8}  {bundle / page['file']}  {board_line(page)}{here}")
        print("each shows all writing just before some of it was wiped, covered or turned away; no single second looked like that")
        return 0
    proxy, ticks = _proxy(bundle, manifest)
    smp = manifest["sampling"]
    step = 1.0 / smp["fps"]
    first, last, at = 0, ticks - 1, None
    if args.at is not None:
        t = parse_ts(args.at)
        if t < smp["start"] - 1e-6 or t > smp["end"] + 1e-6:
            raise YtFramesError(f"{fmt_ts(t)} is outside the captured range {fmt_ts(smp['start'])} - {fmt_ts(smp['end'])}")
        at = _tick_of(manifest, t, ticks)
        first, last = max(0, at - round(600 / step)), min(last, at + round(300 / step))
    faint = smp.get("ink_raised")
    with tempfile.TemporaryDirectory(prefix="vf_board_") as tmp:
        files = proxy_frames(proxy, first, last, Path(tmp))
        board = read_board((board_picture(p) for p in files), step)
        if at is not None:
            image, cells = clean_board(board_story(board, step), files, at - first)
            out = Path(args.out) if args.out else bundle / f"board_{at:06d}.jpg"
            made = [(out, image, cells, at, None)]
        else:
            folder = Path(args.out) if args.out else bundle / "boards_made"
            made = [(folder / f"board_{n:03d}.jpg", p["image"], p["cells"], p["tick"], p["since"])
                    for n, p in enumerate(clean_pages(files, board, step)[0], start=1)]
    if not made:
        raise YtFramesError("no writing that stayed for a few seconds was found")
    for out, image, cells, tick, since in made:
        image = raise_ink(image) if faint else image
        hatch(image, cells)
        out.parent.mkdir(parents=True, exist_ok=True)
        image.save(out, quality=90)
        page = {"since": _tick_time(manifest, since or 0), "t": _tick_time(manifest, tick), "unseen": len(cells) / 576}
        print(f"board {_tick_label(manifest, tick)}: {out}" + (f"  {board_line(page)}" if since is not None else
              f"  {max(1, round(100 * page['unseen']))}% never seen (slanted lines)" if cells else ""))
    print("put together from many seconds of the proxy video (proxy quality); no single second looked like that")
    return 0


def cmd_clip(args) -> int:
    from PIL import Image
    bundle = Path(args.dir)
    manifest = load(bundle)
    smp = manifest["sampling"]
    start, end = max(parse_ts(args.start), smp["start"]), min(parse_ts(args.end), smp["end"])
    if end <= start:
        raise YtFramesError(f"that span is empty or outside the capture ({fmt_ts(smp['start'])} - {fmt_ts(smp['end'])})")
    if end - start > 600:
        raise YtFramesError("a clip can be at most 10 minutes long")
    if not shutil.which("ffmpeg"):
        raise YtFramesError("ffmpeg is needed to make a clip and was not found")
    entry = manifest.get("audio") or {}
    sound = bundle / entry["file"] if entry.get("available") and entry.get("file") in AUDIO_NAMES else None
    if sound and not (sound.is_file() and _is_audio(sound)):
        sound = None
    out = Path(args.out) if args.out else bundle / f"clip_{int(start):06d}_{int(end):06d}.mp4"
    # the screen changes only where a sampled second does, so one picture per second is enough
    marks = [start] + [float(t) for t in range(int(start) + 1, int(end) + 1) if t < end - 0.05]
    with tempfile.TemporaryDirectory(prefix="vf_clip_") as tmp:
        size, listing, last, seconds, base = None, [], None, [], 0
        try:                                             # all proxy seconds at once: one ffmpeg run, not hundreds
            proxy, ticks = _proxy(bundle, manifest)
            base = _tick_of(manifest, start, ticks)
            seconds = proxy_frames(proxy, base, _tick_of(manifest, end, ticks), Path(tmp) / "proxy", manifest)
        except YtFramesError:
            pass
        # the size of the sharp frames, also when the clip opens on a small proxy picture
        for fr in manifest["frames"]:
            if fr.get("file") and (bundle / fr["file"]).is_file():
                with Image.open(bundle / fr["file"]) as im:
                    size = (im.width // 2 * 2, im.height // 2 * 2)
                break
        for k, t in enumerate(marks):
            shot = Path(tmp) / f"{k:04d}.jpg"
            fr = frame_at(manifest, t)
            sharp = bundle / fr["file"] if fr.get("file") and (bundle / fr["file"]).is_file() else None
            still = bool(sharp) and not (fr.get("skipped_changes") or 0) and t <= fr["until"] + 1e-6
            if not (last and still and last[0] == fr["n"]):
                pick = _tick_of(manifest, t, base + len(seconds)) - base if seconds else 0
                source = sharp if still or not seconds else seconds[pick]
                if source is None:
                    raise YtFramesError("there is no picture for that span in this folder")
                with Image.open(source) as im:
                    save_image(im.convert("RGB"), shot, 88)
                with Image.open(shot) as im:
                    size = size or (im.width // 2 * 2, im.height // 2 * 2)
                    if im.size != size:
                        im.convert("RGB").resize(size, Image.LANCZOS).save(shot, quality=88)
                last = (fr["n"] if still else None, shot)
            hold = (marks[k + 1] if k + 1 < len(marks) else end) - t
            listing.append(f"file '{last[1].name}'\nduration {hold:.3f}\n")
        listing.append(f"file '{last[1].name}'\n")
        (Path(tmp) / "list.txt").write_text("".join(listing), encoding="utf-8")
        cmd = [shutil.which("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
               "-f", "concat", "-safe", "1", "-i", str(Path(tmp) / "list.txt")]
        if sound:
            cmd += ["-f", "ogg" if sound.suffix == ".opus" else "mov", "-protocol_whitelist", "file",
                    "-ss", f"{start - float(entry['start']):.3f}", "-i", str(sound), "-map", "0:v", "-map", "1:a",
                    "-c:a", "aac", "-b:a", "64k", "-ar", "44100"]
        cmd += ["-t", f"{end - start:.3f}", "-vf", "fps=10,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast",
                "-crf", "24", "-movflags", "+faststart", str(out)]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if proc.returncode != 0 or not out.is_file():
        tail = proc.stderr.decode("utf-8", "replace").strip().splitlines()[-3:]
        raise YtFramesError("could not make the clip" + (":\n  " + "\n  ".join(tail) if tail else ""))
    print(f"clip {fmt_ts(start)} - {fmt_ts(end)}: {out}  ({out.stat().st_size / 1048576:.1f} MB, "
          + ("with sound)" if sound else "NO SOUND: it is not in this bundle)"))
    print("the picture moves once per second; the sound is continuous")
    return 0


def cmd_crop(args) -> int:
    from PIL import Image
    bundle = Path(args.dir)
    manifest = load(bundle)
    try:
        number = int(str(args.frame).lstrip("#"))
    except ValueError:
        raise YtFramesError("FRAME is a kept frame number such as 12 or #012") from None
    fr = next((f for f in manifest["frames"] if f["n"] == number), None)
    if fr is None:
        raise YtFramesError(f"there is no frame #{number}; the bundle has #1 to #{len(manifest['frames'])}")
    if not fr.get("file") or not (bundle / fr["file"]).is_file():
        raise YtFramesError(f"the full-size picture of frame #{number} is not in this folder")
    if args.box:
        box = parse_box(args.box)
        what = "the given region"
    else:
        box = fr.get("changed_box")
        if not box:
            raise YtFramesError(f"frame #{number} has no marked region (the whole picture changed, or nothing did); "
                                "pass --box x0,y0,x1,y1 to choose one")
        what = "what changed since the frame before"
    pad = max(0.0, args.pad)
    with Image.open(bundle / fr["file"]) as im:
        im = im.convert("RGB")
        left, top = int(max(0.0, box[0] - pad) * im.width), int(max(0.0, box[1] - pad) * im.height)
        right, bottom = int(min(1.0, box[2] + pad) * im.width + 0.5), int(min(1.0, box[3] + pad) * im.height + 0.5)
        part = im.crop((left, top, max(right, left + 1), max(bottom, top + 1)))
    scale = min(4.0, MAX_SHEET_EDGE / max(part.size))
    if scale > 1.05:
        part = part.resize((max(1, int(part.width * scale)), max(1, int(part.height * scale))), Image.LANCZOS)
    out = Path(args.out) if args.out else bundle / f"crop_{number:03d}.jpg"
    save_image(part, out, 90)
    print(f"crop of frame #{number:03d} at {fmt_ts(fr['t'])}: {out}  ({part.width}x{part.height}, {what}, "
          f"region x {box[0]:.2f}-{box[2]:.2f}, y {box[1]:.2f}-{box[3]:.2f})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="vf_bundle", description="Open and query a video-frames bundle.")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("open", help="safely extract and verify the zip part(s), then print the reading plan")
    a.add_argument("zips", nargs="+")
    a.add_argument("--dest", required=True, help="a new, empty folder")
    a.set_defaults(func=cmd_open)
    a = sub.add_parser("plan", help="print the reading plan, or one sheet with its captions")
    a.add_argument("dir")
    a.add_argument("--sheet", type=int, default=None)
    a.set_defaults(func=cmd_plan)
    a = sub.add_parser("at", help="what was on screen at a time")
    a.add_argument("dir")
    a.add_argument("time")
    a.add_argument("--window", type=float, default=15.0)
    a.set_defaults(func=cmd_at)
    a = sub.add_parser("find", help="search the captions")
    a.add_argument("dir")
    a.add_argument("query")
    a.add_argument("--max", type=int, default=20)
    a.set_defaults(func=cmd_find)
    a = sub.add_parser("frames", help="list kept frames in a time range")
    a.add_argument("dir")
    a.add_argument("start")
    a.add_argument("end")
    a.set_defaults(func=cmd_frames)
    a = sub.add_parser("zoom", help="build a larger sheet of the full-size frames in a time range")
    a.add_argument("dir")
    a.add_argument("start")
    a.add_argument("end")
    a.add_argument("--cols", type=int, default=2)
    a.add_argument("--max", type=int, default=6)
    a.add_argument("--caption-lines", type=int, default=4)
    a.add_argument("--font", default=None)
    a.add_argument("-o", "--out", default=None)
    a.set_defaults(func=cmd_zoom)
    a = sub.add_parser("strip", help="show a time span second by second, from the proxy video")
    a.add_argument("dir")
    a.add_argument("start")
    a.add_argument("end")
    a.add_argument("--cols", type=int, default=4)
    a.add_argument("--max", type=int, default=20)
    a.add_argument("--box", default=None, help="only this part, enlarged: x0,y0,x1,y1 as fractions of the picture, "
                                               "e.g. the camera picture in the corner")
    a.add_argument("--caption-lines", type=int, default=3)
    a.add_argument("--font", default=None)
    a.add_argument("-o", "--out", default=None)
    a.add_argument("--original", action="store_true", help="as filmed, also where the bundle raises a faint board's strokes")
    a.set_defaults(func=cmd_strip)
    a = sub.add_parser("still", help="one exact sampled second, from the proxy video")
    a.add_argument("dir")
    a.add_argument("time")
    a.add_argument("-o", "--out", default=None)
    a.add_argument("--original", action="store_true", help="as filmed, also where the bundle raises a faint board's strokes")
    a.set_defaults(func=cmd_still)
    a = sub.add_parser("crop", help="enlarge the changed region (or --box) of one kept frame")
    a.add_argument("dir")
    a.add_argument("frame")
    a.add_argument("--box", default=None, help="x0,y0,x1,y1 as fractions of the picture")
    a.add_argument("--pad", type=float, default=0.04)
    a.add_argument("-o", "--out", default=None)
    a.set_defaults(func=cmd_crop)
    a = sub.add_parser("board", help="the writing on a filmed board without the person in front of it")
    a.add_argument("dir")
    a.add_argument("--at", default=None, metavar="TIME", help="put the board together as it was at this time, from the proxy video")
    a.add_argument("--make", action="store_true", help="make all pages from the proxy video (bundles made before 3.6.0)")
    a.add_argument("-o", "--out", default=None, help="file for --at, folder for --make")
    a.set_defaults(func=cmd_board)
    a = sub.add_parser("transcribe", help="turn the bundle's sound into text with word times (needs faster-whisper)")
    a.add_argument("dir")
    a.add_argument("--terms", default=None, help="text file of names and terms read on screen, one per line or comma-separated")
    a.add_argument("--lang", default=None, help="spoken language, e.g. ko or en (default: the video's, else detected)")
    a.add_argument("--model", default=ASR_MODEL, help=f"faster-whisper model name or folder (default {ASR_MODEL}; small is faster)")
    a.add_argument("--start", type=parse_ts, default=None, help="try one span only; prints the text, saves nothing")
    a.add_argument("--end", type=parse_ts, default=None)
    a.add_argument("--discard", action="store_true", help="delete an earlier transcription")
    a.set_defaults(func=cmd_transcribe)
    a = sub.add_parser("words", help="every word in a time range, with the frame it was spoken over")
    a.add_argument("dir")
    a.add_argument("start")
    a.add_argument("end")
    a.add_argument("--lines", action="store_true", help="whole caption lines instead of single words")
    a.set_defaults(func=cmd_words)
    a = sub.add_parser("clip", help="a span of up to 10 minutes as a small video with sound, to send to the user")
    a.add_argument("dir")
    a.add_argument("start")
    a.add_argument("end")
    a.add_argument("-o", "--out", default=None)
    a.set_defaults(func=cmd_clip)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except YtFramesError as exc:
        print(f"vf_bundle: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
