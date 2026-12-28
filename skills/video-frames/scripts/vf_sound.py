#!/usr/bin/env python3
"""vf_sound - the sound of a video as a picture, and who speaks when.

    vf_sound.py picture  DIR [START END] [--no-tags] [-o OUT.png]
    vf_sound.py speakers DIR [--count N] [-o SHEET.jpg]
    vf_sound.py speakers DIR --name A="Kim Minsu" [--name B=...] | --discard
    vf_sound.py speakers DIR --set 12:44-12:46=E       (correct who speaks in one span)
    vf_sound.py dialogue DIR [START END] [--sounds] [-o OUT.txt]

picture draws the sound under the pictures of the same moments: a spectrogram, how loud it
is, and where a sound recognizer finds music, applause or laughter, other sounds, or
nothing at all.

speakers finds the voices and stores in DIR who speaks when, as A, B, C ... in the order
they are first heard. Give --count when the screen shows how many people talk; it helps.
It also makes a sheet with the screen while each voice speaks, so that names can be
matched to letters. dialogue then prints what each of them said.

The recognizers run on this machine with sherpa-onnx (pip install sherpa-onnx). Their
models, 34 MB for speakers and 6 MB for sounds, are fetched once from huggingface.co and
checked against a fixed SHA-256. Without them, picture --no-tags still draws the sound.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ytframes import YtFramesError, _font, build_sheet, fmt_ts, font_covers, parse_ts, set_font  # noqa: E402
from vf_bundle import (SPEAKERS_NAME, _is_audio, _proxy, _segments, _tick_of, decode_audio, frame_at, load,  # noqa: E402
                       read_speakers, speaker_label)
from ytframes import AUDIO_NAMES  # noqa: E402

RATE = 16000
HUB = "https://huggingface.co/{}/resolve/{}/{}"
MODELS = {
    # who speaks when: pyannote segmentation 3.0 (MIT) and a 3D-Speaker voice print (Apache 2.0)
    "segmentation": ("csukuangfj/sherpa-onnx-pyannote-segmentation-3-0", "9403a6902bb58e3d5ae8c7e77c3422de279db2e0",
                     "model.onnx", "220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079"),
    "voice": ("csukuangfj/speaker-embedding-models", "7829dca2f727a909e19d85983779c16db91a8f98",
              "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx",
              "53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b"),
    # which sound it is: CED-tiny (Apache 2.0), 527 AudioSet classes
    "sounds": ("k2-fsa/sherpa-onnx-ced-tiny-audio-tagging-2024-04-19", "efe3a5cfad74e56598d855d055006903adc00e38",
               "model.int8.onnx", "73aa22e783115f6a4ae169b36089907e07d0fd44795595eddea9c1bfc74cc945"),
    "sound names": ("k2-fsa/sherpa-onnx-ced-tiny-audio-tagging-2024-04-19", "efe3a5cfad74e56598d855d055006903adc00e38",
                    "class_labels_indices.csv", "cdd1049833c4b86127c2773ac0d14a2754b6a6d0d1798002ed5c66e699708429"),
}
SAME_VOICE = 0.6                 # how far apart two voice prints may be and still count as one person
MAX_SPEAKERS = 20
TWO_IN_ONE = 0.12                # see two_people
GAP = 4.0                        # seconds without a word that dialogue points out
UNHEARD = 1.0                    # a word this many seconds from every voice found belongs to nobody
WINDOW, STEP = 3.0, 1.5          # seconds the sound recognizer hears at a time, and how far it moves on
SURE = {"speech": 0.4, "music": 0.4, "applause": 0.3, "laughter": 0.2, "other": 0.4}  # score that counts as found
QUIET_DB, QUIET_LONG = 25.0, 3.0  # this far below the speech level, for this many seconds
KINDS = {"music": "music", "applause": "applause", "laughter": "laughter", "other": "other sound",
         "quiet": "nearly silent"}
_NAMED = {**dict.fromkeys(("Clapping", "Applause", "Cheering"), "applause"), "Speech synthesizer": "speech",
          **dict.fromkeys(("Laughter", "Belly laugh", "Giggle", "Chuckle, chortle", "Baby laughter", "Snicker"), "laughter")}
_MUSIC = re.compile(r"music|singing|song|instrument|guitar|piano|organ|synthesizer|drum|orchestra|violin|flute|jingle (?!bell)",
                    re.I)
_VOICE = re.compile(r"speech|speaking|conversation|narration|whisper|^inside|^outside|silence|babble|breath|"
                    r"noise|^sound effect$|echo|reverb|static|hum$|field recording|television|radio|vehicle|animal", re.I)


# ----------------------------------------------------------------------- models

def model_file(which: str) -> str:
    """The path of a model file, fetched once and checked every time."""
    repo, revision, name, digest = MODELS[which]
    folder = Path(os.environ.get("VIDEO_FRAMES_CACHE") or Path.home() / ".cache" / "video-frames") / digest[:12]
    path = folder / name
    if not path.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(f".part{os.getpid()}")
        url = HUB.format(repo, revision, name)
        print(f"fetching {name} from huggingface.co/{repo} ...", file=sys.stderr, flush=True)
        try:
            with urllib.request.urlopen(url, timeout=60) as src, open(part, "wb") as out:
                shutil.copyfileobj(src, out)
            os.replace(part, path)
        except OSError as exc:
            raise YtFramesError(f"could not fetch the model from huggingface.co ({exc}). Without it there are no "
                                "speakers or sound names; do not look for it elsewhere") from None
        finally:
            part.unlink(missing_ok=True)
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        path.unlink()
        raise YtFramesError(f"{name} is not the file expected (wrong SHA-256); it was removed. Try once more")
    return str(path)


def sherpa():
    try:
        import sherpa_onnx
    except ImportError:
        raise YtFramesError("this needs sherpa-onnx: pip install sherpa-onnx") from None
    return sherpa_onnx


def threads() -> int:
    return max(1, min(8, os.cpu_count() or 1))


def sound_of(bundle: Path, manifest: dict, start: float, end: float):
    """The samples from start to end (seconds of the video)."""
    path = next((bundle / n for n in AUDIO_NAMES if (bundle / n).is_file()), None)
    if path is None or not (manifest.get("audio") or {}).get("available"):
        raise YtFramesError("this bundle has no sound")
    if not _is_audio(path):
        raise YtFramesError(f"{path.name} is not an audio file of the expected kind; refusing to open it")
    if not shutil.which("ffmpeg"):
        raise YtFramesError("ffmpeg is needed to read the sound")
    base = manifest["sampling"]["start"]
    return decode_audio(path, max(0.0, start - base), end - base)


# --------------------------------------------------------------------- picture

def sound_scores(samples) -> list:
    """Per STEP: {'speech', 'music', 'applause', 'laughter', 'other': score, 'name': {kind: best label}}."""
    import numpy as np
    so = sherpa()
    tagger = so.AudioTagging(so.AudioTaggingConfig(
        model=so.AudioTaggingModelConfig(ced=model_file("sounds"), num_threads=threads()),
        labels=model_file("sound names"), top_k=30))
    cells = max(1, int(np.ceil(len(samples) / RATE / STEP)))
    found = [{**{kind: [] for kind in SURE}, "name": {}} for _ in range(cells)]
    for k in range(max(1, cells - 1)):
        a = int(k * STEP * RATE)
        stream = tagger.create_stream()
        stream.accept_waveform(RATE, samples[a:a + int(WINDOW * RATE)])
        best = {kind: (0.0, "") for kind in SURE}
        for e in tagger.compute(stream):
            kind = _NAMED.get(e.name) or ("music" if _MUSIC.search(e.name) else
                                          "speech" if _VOICE.search(e.name) else "other")
            if kind == "speech" and "peech" not in e.name and "speaking" not in e.name:
                continue                                 # rooms and noise are not worth a mark
            if e.prob > best[kind][0]:
                best[kind] = (float(e.prob), e.name)
        for cell in found[k:k + 2]:
            for kind, (score, name) in best.items():
                if score >= max(cell[kind], default=0.0):
                    cell["name"][kind] = name
                cell[kind].append(score)
    for cell in found:
        for kind in SURE:                                # laughter is short: one of the two windows is enough
            both = cell[kind] or [0.0]
            cell[kind] = max(both) if kind in ("applause", "laughter") else sum(both) / len(both)
    return found


def events(samples, start: float, tags: bool) -> list:
    """[{kind, t, end, name, speech}] in time order."""
    import numpy as np
    from vf_focus import HOP, loudness
    end = start + len(samples) / RATE
    out = []
    cells = sound_scores(samples) if tags else []
    for kind in ("music", "applause", "laughter", "other"):
        run = None
        for k, cell in enumerate(cells + [None]):
            on = cell is not None and cell[kind] >= SURE[kind]
            if on and run is None:
                run = [k, k, []]
            if on:
                run[1] = k
                run[2].append((cell[kind], cell["name"].get(kind, ""), cell["speech"]))
            elif run and (cell is None or k - run[1] >= 2):
                names = [n for _, n, _ in sorted(run[2], reverse=True)]
                out.append({"kind": kind, "t": start + run[0] * STEP, "end": min(end, start + (run[1] + 1) * STEP),
                            "name": names[0], "speech": float(np.mean([s for _, _, s in run[2]])) >= SURE["speech"]})
                run = None
    db = loudness(samples)
    if len(db) >= 100:
        smooth = np.convolve(db, np.ones(50) / 50, mode="same")
        level = np.percentile(db, 95) - QUIET_DB
        still = np.concatenate([[False], smooth < level, [False]])
        edges = np.flatnonzero(still[1:] != still[:-1])
        for a, b in zip(edges[::2], edges[1::2]):
            t0, t1 = start + a * HOP, start + b * HOP
            if t1 - t0 >= QUIET_LONG and not any(e["t"] < t1 and e["end"] > t0 for e in out):
                out.append({"kind": "quiet", "t": t0, "end": min(end, t1), "name": "", "speech": False})
    return sorted(out, key=lambda e: e["t"])


def pick_pictures(bundle: Path, manifest: dict, times: list, tmp: Path) -> list:
    """A small picture for each time, from the proxy or else from the kept frames."""
    from PIL import Image
    try:
        proxy, ticks = _proxy(bundle, manifest)
        wanted = [_tick_of(manifest, t, ticks) for t in times]
        order = sorted(set(wanted))
        chosen = "+".join(f"eq(n\\,{k})" for k in order)
        cmd = [shutil.which("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-f", "mov",
               "-protocol_whitelist", "file", "-i", str(proxy), "-an", "-sn", "-vf",
               f"select='{chosen}',setpts=N/(FRAME_RATE*TB)", "-frames:v", str(len(order)), "-q:v", "3",
               str(tmp / "p%05d.jpg")]
        subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        files = sorted(tmp.glob("p*.jpg"))
        if len(files) == len(order):
            return [Image.open(files[order.index(k)]).convert("RGB") for k in wanted]
    except YtFramesError:
        pass
    out = []
    for t in times:
        fr = frame_at(manifest, t)
        path = bundle / fr["file"] if fr.get("file") else None
        out.append(Image.open(path).convert("RGB") if path and path.is_file() else None)
    return out


def spectrogram(samples, columns: int, height: int):
    """Loudness per pixel: time to the right, pitch upwards from 60 Hz to 8 kHz, in dB."""
    import numpy as np
    size = 1024
    window = np.hanning(size)
    edges = np.geomspace(60, 7900, height + 1) / (RATE / size)
    grid = np.empty((height, columns))
    padded = np.concatenate([samples, np.zeros(size, dtype=samples.dtype)])
    per = len(samples) / columns
    for c in range(columns):
        a = int(c * per)
        starts = np.unique(np.linspace(a, max(a, a + per - size / 2), max(1, min(12, int(per / 400)))).astype(int))
        power = (np.abs(np.fft.rfft(padded[starts[:, None] + np.arange(size)] * window)) ** 2).mean(axis=0)
        total = np.concatenate([[0.0], np.cumsum(power)])
        points = np.arange(len(total))
        cum = np.interp(edges + 0.5, points, total)
        grid[:, c] = 10 * np.log10(np.diff(cum) / np.diff(edges) + 1e-9)
    return grid[::-1]


def draw_picture(bundle: Path, manifest: dict, samples, start: float, end: float, found: list, turns: list,
                 names: dict, tagged: bool, out: Path) -> tuple:
    import numpy as np
    from PIL import Image, ImageDraw
    from vf_focus import HOP, loudness
    ink, soft, grid, axis = (25, 25, 25), (102, 102, 102), (231, 231, 231), (194, 194, 194)
    colors = {"music": (37, 125, 224), "applause": (244, 114, 48), "laughter": (106, 76, 226), "other": (0, 184, 148), "quiet": (212, 212, 212)}
    left, right, width = 74, 14, 1560
    plot = width - left - right
    row_s = next((s for s in (15, 30, 60, 120, 300, 600, 900, 1800) if (end - start) / s <= 5.01), (end - start) / 5)
    rows = max(1, int(np.ceil((end - start) / row_s - 1e-6)))
    turns = [(a, b, names.get(k) or k) for a, b, k in turns]     # two letters with one name share a line
    voices = sorted({t[2] for t in turns if t[1] > start and t[0] < end})
    short = {v: v if v not in names.values() else str(n) for n, v in enumerate(voices, 1)}
    listed = [f"{short[v]} = {v}" for v in voices if short[v] != v]
    who_h = 22 if listed else 0
    pic_n = 9
    pic_w = plot // pic_n - 4
    aspect = 9 / 16
    pic_h = int(pic_w * aspect)
    spec_h, loud_h, band_h = 100, 40, 24
    voice_h = 16 * len(voices) + (6 if voices else 0)
    row_h = pic_h + 6 + spec_h + 4 + loud_h + 4 + band_h + voice_h + 26
    top = 64 + who_h
    image = Image.new("RGB", (width, top + rows * row_h + 4), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    font, small = _font(22), _font(15)
    draw.text((left, 8), f"Sound {fmt_ts(start)} - {fmt_ts(end)}", fill=ink, font=font)
    x = left
    for kind in KINDS:
        if kind != "quiet" and not tagged:
            continue
        draw.rectangle([x, 42, x + 12, 54], fill=colors[kind])
        draw.text((x + 18, 38), KINDS[kind], fill=soft, font=small)
        x += 40 + int(draw.textlength(KINDS[kind], font=small))
    draw.text((x, 38), "darker = louder; low sounds at the bottom, 60 Hz to 8 kHz"
              + ("" if tagged else "; sounds were not identified"), fill=soft, font=small)
    if listed:
        draw.text((left, 60), "speaking: " + "   ".join(listed), fill=soft, font=small)
    db = loudness(samples)
    high = float(np.percentile(db, 99.5))
    ramp = np.array([(255, 255, 255), (204, 227, 253), (106, 171, 241), (35, 112, 205), (14, 61, 126)], dtype=float)
    centres = [start + (r + (i + 0.5) / pic_n) * row_s for r in range(rows) for i in range(pic_n)]
    shown = [t for t in centres if t < end]
    with tempfile.TemporaryDirectory(prefix="vf_sound_") as tmp:
        pictures = dict(zip(shown, pick_pictures(bundle, manifest, shown, Path(tmp))))
        full = spectrogram(samples, max(1, int(plot * (end - start) / row_s)), spec_h)
        floor = float(np.percentile(full, 99.5)) - 55
        for r in range(rows):
            t0 = start + r * row_s
            t1 = min(end, t0 + row_s)
            at = lambda t: left + (t - t0) / row_s * plot  # noqa: E731, B023
            y = top + r * row_h
            for i in range(pic_n):
                pic = pictures.get(centres[r * pic_n + i])
                if pic is not None:
                    pic.thumbnail((pic_w, pic_h))
                    image.paste(pic, (int(left + i * plot / pic_n) + 2 + (pic_w - pic.width) // 2, y + pic_h - pic.height))
            y += pic_h + 6
            part = full[:, int(r * plot):int((r + 1) * plot)]
            level = np.clip((part - floor) / 55, 0, 1) * (len(ramp) - 1)
            low = np.minimum(level.astype(int), len(ramp) - 2)
            rgb = ramp[low] + (ramp[low + 1] - ramp[low]) * (level - low)[..., None]
            image.paste(Image.fromarray(rgb.astype(np.uint8)), (left, y))
            for label, hz in (("4 kHz", 4000), ("1 kHz", 1000), ("250 Hz", 250)):
                yy = y + spec_h * (1 - np.log(hz / 60) / np.log(7900 / 60))
                draw.line([left - 5, yy, left - 1, yy], fill=axis)
                draw.text((left - 8, yy), label, fill=soft, font=small, anchor="rm")
            y += spec_h + 4
            draw.text((left - 8, y + loud_h / 2), "loudness", fill=soft, font=small, anchor="rm")
            line = db[int((t0 - start) / HOP):int((t1 - start) / HOP)]
            wide = max(1, int(at(t1) - left))
            for c in range(wide):
                piece = line[int(c * len(line) / wide):max(int((c + 1) * len(line) / wide), int(c * len(line) / wide) + 1)]
                if len(piece):
                    h = loud_h * min(1.0, max(0.0, (float(piece.max()) - high + 50) / 50))
                    draw.line([left + c, y + loud_h, left + c, y + loud_h - h], fill=(150, 150, 150))
            y += loud_h + 4
            lanes = {"music": 0, "quiet": 0, "applause": 1, "laughter": 1, "other": 2}
            for e in found:
                if e["t"] < t1 and e["end"] > t0:
                    x0, x1 = at(max(t0, e["t"])), at(min(t1, e["end"]))
                    yy = y + lanes[e["kind"]] * 8
                    draw.rectangle([x0, yy, max(x0 + 2, x1 - 2), yy + 6], fill=colors[e["kind"]])
            y += band_h
            for n, who in enumerate(voices):
                draw.text((left - 8, y + n * 16 + 8), short[who] if len(voices) > 1 else "voice", fill=soft, font=small, anchor="rm")
                for a, b, k in turns:
                    if k == who and a < t1 and b > t0:
                        x0, x1 = at(max(t0, a)), at(min(t1, b))
                        draw.rectangle([x0, y + n * 16 + 4, max(x0 + 1, x1), y + n * 16 + 12], fill=(90, 90, 90))
            y += voice_h
            step = next(s for s in (1, 2, 5, 10, 30, 60, 120, 300, 600, 3600) if row_s / s <= 13 or s == 3600)
            mark = int(np.ceil(t0 / step - 1e-6)) * step
            draw.line([left, y, at(t1), y], fill=axis)
            while mark <= t1 + 1e-6:
                draw.line([at(mark), y, at(mark), y + 4], fill=axis)
                draw.text((min(at(mark), width - right - 14), y + 5), fmt_ts(mark), fill=soft, font=small, anchor="ma")
                mark += step
    out.parent.mkdir(parents=True, exist_ok=True)
    image.save(out)
    return image.size


def span_of(manifest: dict, args) -> tuple:
    smp = manifest["sampling"]
    start = max(smp["start"], parse_ts(args.start)) if args.start else smp["start"]
    end = min(smp["end"], parse_ts(args.end)) if args.end else smp["end"]
    if end - start < 1:
        raise YtFramesError(f"that span is empty; the bundle covers {fmt_ts(smp['start'])} to {fmt_ts(smp['end'])}")
    return start, end


def cmd_picture(args) -> int:
    bundle = Path(args.dir)
    manifest = load(bundle)
    start, end = span_of(manifest, args)
    samples = sound_of(bundle, manifest, start, end)
    found = events(samples, start, not args.no_tags)
    who = read_speakers(bundle)
    set_font(None)
    out = Path(args.out) if args.out else bundle / f"sound_{int(start):05d}-{int(end):05d}.png"
    size = draw_picture(bundle, manifest, samples, start, min(end, start + len(samples) / RATE), found, who["turns"],
                        who["names"], not args.no_tags, out)
    print(f"picture: {out}  ({size[0]}x{size[1]})")
    if args.no_tags:
        print("sounds were not identified (--no-tags); only loudness was measured")
    print("found (a recognizer's guess, good to about 2 s):" if found else "no music, applause, laughter or long silence found")
    for kind in KINDS:
        some = [e for e in found if e["kind"] == kind]
        if some:
            print(f"  {KINDS[kind].upper()}  {len(some)} place(s), {fmt_ts(sum(e['end'] - e['t'] for e in some))} in all")
        for e in some[:12]:
            name = e["name"].lower() if e["name"].lower() not in (kind, "") else ""
            under = "while someone speaks" if e["speech"] else ""
            print(f"    {fmt_ts(e['t'])} - {fmt_ts(e['end'])}  {', '.join(x for x in (name, under) if x)}".rstrip())
        if len(some) > 12:
            print(f"    ... and {len(some) - 12} more on the picture")
    return 0


# -------------------------------------------------------------------- speakers

def split_voices(samples, count) -> list:
    """[(start, end, number)] by time, as the diarizer finds them."""
    so = sherpa()
    config = so.OfflineSpeakerDiarizationConfig(
        segmentation=so.OfflineSpeakerSegmentationModelConfig(
            pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(model=model_file("segmentation")),
            num_threads=threads()),
        embedding=so.SpeakerEmbeddingExtractorConfig(model=model_file("voice"), num_threads=threads()),
        clustering=so.FastClusteringConfig(num_clusters=count or -1, threshold=SAME_VOICE),
        min_duration_on=0.3, min_duration_off=0.5)
    if not config.validate():
        raise YtFramesError("the speaker models could not be loaded")
    found = so.OfflineSpeakerDiarization(config).process(samples).sort_by_start_time()
    return [(round(s.start, 2), round(s.end, 2), s.speaker) for s in found]


def voice_printer(samples):
    """A function (start, end) -> voice print of length 1."""
    import numpy as np
    so = sherpa()
    tool = so.SpeakerEmbeddingExtractor(so.SpeakerEmbeddingExtractorConfig(model=model_file("voice"), num_threads=threads()))

    def printed(a: float, b: float):
        stream = tool.create_stream()
        stream.accept_waveform(RATE, samples[int(a * RATE):int(b * RATE)])
        stream.input_finished()
        v = np.array(tool.compute(stream))
        return v / (np.linalg.norm(v) or 1.0)
    return printed


def join_voices(samples, turns: list, count: int) -> list:
    """Join the voices found until `count` are left, the cheapest pair first (Ward's method).

    The cost grows with the time both have spoken. So a jingle or a laugh is taken up by
    somebody, where a plain cut at `count` voices keeps it and joins two people instead."""
    import numpy as np
    printed, groups = voice_printer(samples), {}
    for n, (a, b, k) in enumerate(turns):
        free = [(a, b)]
        for c, d, m in turns:
            if m != k and d > a and c < b:
                free = [q for x, y in free for q in ((x, min(y, c)), (max(x, d), y)) if q[1] > q[0]]
        x, y = max(free, key=lambda q: q[1] - q[0], default=(a, a))
        if y - x >= 0.5:
            weight = min(y - x, 10.0)
            total, time = groups.get(k, (0.0, 0.0))
            groups[k] = (total + weight * printed(x, min(y, x + 20.0)), time + weight)
    into = {k: k for _, _, k in turns}
    while len(groups) > count:
        _, one, two = min((v * w / (v + w) * float(np.sum((s / v - t / w) ** 2)), i, j)
                          for i, (s, v) in groups.items() for j, (t, w) in groups.items() if i < j)
        (s, v), (t, w) = groups[one], groups.pop(two)
        groups[one] = (s + t, v + w)
        into = {k: one if g == two else g for k, g in into.items()}
    if groups:                                           # voices too short for a print go to whoever speaks next to them
        sure = [t for t in turns if into[t[2]] in groups]
        for k in {k for k in into if into[k] not in groups}:
            a, b = next((a, b) for a, b, m in turns if m == k)
            into[k] = into[min(sure, key=lambda t: max(t[0] - b, a - t[1]))[2]]
    return [(a, b, into[k]) for a, b, k in turns]


def find_voices(samples, count) -> list:
    """[(start, end, number)] by time, the numbers given in order of first appearance."""
    turns = split_voices(samples, None)
    if count and turns:
        if len({t[2] for t in turns}) >= count:
            turns = join_voices(samples, turns, count)
        else:
            turns = split_voices(samples, count)
    numbers = {}
    return [(a, b, numbers.setdefault(k, len(numbers))) for a, b, k in turns]


def letter(n: int) -> str:
    return chr(65 + n) if n < 26 else f"Z{n - 25}"


def solo_parts(turns: list, who: str) -> list:
    """The stretches in which only this voice is heard, longest first."""
    others = sorted((a, b) for a, b, k in turns if k != who)
    parts = []
    for a, b in ((a, b) for a, b, k in turns if k == who):
        for c, d in others:
            if d <= a or c >= b:
                continue
            if c > a:
                parts.append((a, c))
            a = max(a, d)
        if b > a:
            parts.append((a, b))
    return sorted(parts, key=lambda p: p[0] - p[1])


def two_people(samples, turns: list, who: str) -> list:
    """The spans of the smaller half, when one letter seems to hold two people; else [].

    Pieces of the voice are sorted into two groups by voice print. With one person the
    groups are alike; with two, pieces are much closer to their own group than to the other."""
    import numpy as np
    pieces = []
    for a, b in solo_parts(turns, who):
        n = max(1, round((b - a) / 3))
        pieces += [(a + (b - a) * i / n, a + (b - a) * (i + 1) / n) for i in range(n)]
    pieces = sorted(p for p in pieces if p[1] - p[0] >= 1.5)
    if len(pieces) > 40:
        pieces = [pieces[int(i)] for i in np.linspace(0, len(pieces) - 1, 40)]
    if len(pieces) < 6:
        return []
    printed = voice_printer(samples)
    prints = np.array([printed(a, b) for a, b in pieces])
    like = prints @ prints.T
    one, two = prints[list(np.unravel_index(like.argmin(), like.shape))]
    for _ in range(20):
        second = prints @ one < prints @ two
        if min(second.sum(), (~second).sum()) < 3:
            return []
        one, two = (m / np.linalg.norm(m) for m in (prints[~second].mean(0), prints[second].mean(0)))
    within = [(like[np.ix_(g, g)].sum() - g.sum()) / (g.sum() - 1) for g in (second, ~second)]
    if sum(within) / len(pieces) - like[np.ix_(second, ~second)].mean() < TWO_IN_ONE:
        return []
    small = second if second.sum() <= len(pieces) / 2 else ~second
    spans, last = [], None
    for k in np.flatnonzero(small):
        if last is not None and k == last + 1:
            spans[-1] = (spans[-1][0], pieces[k][1])
        else:
            spans.append(pieces[k])
        last = k
    return spans


def set_turn(data: dict, spec: str) -> str:
    """Give one span to a letter, known or new, or to nobody with '-'."""
    span, eq, who = spec.partition("=")
    a, dash, b = span.partition("-")
    who = who.strip().upper()
    if not (eq and dash and re.fullmatch(r"[A-Y]|Z\d+|-", who)):
        raise YtFramesError(f"--set wants START-END=LETTER, e.g. 12:44-12:46=E, or =- for nobody; got {spec!r}")
    a, b = parse_ts(a.strip()), parse_ts(b.strip())
    if b <= a:
        raise YtFramesError(f"the end of {span} is not after its start")
    turns = [] if who == "-" else [(a, b, who)]
    for c, d, k in data["turns"]:
        turns += [(x, y, k) for x, y in ((c, min(d, a)), (max(c, b), d)) if y > x]
    data["turns"] = sorted(turns)
    return f"{fmt_ts(a)} - {fmt_ts(b)} now belongs to {'nobody' if who == '-' else who}"


def cmd_speakers(args) -> int:
    bundle = Path(args.dir)
    manifest = load(bundle)
    path = bundle / SPEAKERS_NAME
    if args.discard:
        path.unlink(missing_ok=True)
        print("speakers removed")
        return 0
    if args.name or args.set:
        data = read_speakers(bundle)
        if not data["turns"]:
            raise YtFramesError("run speakers without --name or --set first")
        for spec in args.set or []:
            print(set_turn(data, spec))
        known = sorted({t[2] for t in data["turns"]})
        for pair in args.name or []:
            who, eq, name = pair.partition("=")
            if not eq or who.strip() not in known:
                raise YtFramesError(f"--name wants LETTER=NAME with a letter out of {', '.join(known)}; got {pair!r}")
            data["names"][who.strip()] = " ".join(name.split())[:60]
            if not name.strip():
                del data["names"][who.strip()]
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        print("  ".join(f"{k} = {data['names'].get(k, '(no name)')}" for k in known))
        return 0
    if args.count is not None and not 1 <= args.count <= MAX_SPEAKERS:
        raise YtFramesError(f"--count must be from 1 to {MAX_SPEAKERS}")
    smp = manifest["sampling"]
    samples = sound_of(bundle, manifest, smp["start"], smp["end"])
    print(f"listening to {fmt_ts(len(samples) / RATE)} of sound ...", file=sys.stderr, flush=True)
    raw = find_voices(samples, args.count)
    if not raw:
        if getattr(args, "allow_empty", False):
            path.write_text(json.dumps(dict(schema=1,count_given=args.count,turns=[],names={})))
            print("No voice detected.")
            return 0
        raise YtFramesError("no voice was found in the sound")
    turns = [(round(a + smp["start"], 2), round(b + smp["start"], 2), letter(k)) for a, b, k in raw]
    if path.is_file() and '"names": {}' not in path.read_text(encoding="utf-8", errors="replace"):
        print("the names given before are gone: the letters may mean other people now")
    data = {"schema": 1, "count_given": args.count, "turns": turns, "names": {}}
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    segments = _segments(bundle, manifest)
    talk = {}
    for a, b, k in turns:
        talk[k] = talk.get(k, 0.0) + b - a
    total = sum(talk.values())
    print(f"{len(talk)} voice(s)" + (" as you said" if args.count else ", a guess: if the video shows another number of "
                                     "speakers, run it again with --count"))
    if args.count and len(talk) < args.count:
        print(f"  only {len(talk)} could be told apart")
    shift = [(a, b, letter(k)) for a, b, k in raw]
    joined = {k: two_people(samples, shift, k) for k in sorted(talk)}
    for k, spans in joined.items():
        if spans:
            some = ", ".join(f"{fmt_ts(a + smp['start'])} - {fmt_ts(b + smp['start'])}" for a, b in spans[:6])
            print(f"  ! {k} SOUNDS LIKE TWO PEOPLE: compare the screen at {some}{' ...' if len(spans) > 6 else ''} with the rest of {k}. "
                  f"If they are two, run it again with --count {len(talk) + 1}")
    tiny = [k for k in talk if talk[k] < 0.05 * total]
    if tiny and args.count:
        print(f"  {', '.join(sorted(tiny))} hardly speaks: right for someone who says one sentence. If you do not see such a person, it is a "
              f"scrap of somebody else, and two of the others may share a letter: try --count {len(talk) + 1}")
    tiles = []
    set_font(None)
    with tempfile.TemporaryDirectory(prefix="vf_voices_") as tmp:
        for k in sorted(talk):
            solo = solo_parts(turns, k)
            solo = [p for p in solo if p[1] - p[0] >= 1.5][:3] or solo[:1]
            spots = sorted((a + b) / 2 for a, b in solo)
            weak = "  very little to go by" if talk[k] < 10 else ""
            print(f"  {k}  {fmt_ts(talk[k])} of speech ({100 * talk[k] / total:.0f}%), {sum(t[2] == k for t in turns)} turns{weak}")
            for t in spots:
                line = next((s["text"] for s in reversed(segments) if s["t"] <= t), "") if segments else ""
                print(f"       {fmt_ts(t)}  {line[:100]}")
                tiles.append((k, t, line))
        out = Path(args.out) if args.out else bundle / "speakers.jpg"
        pictures = pick_pictures(bundle, manifest, [t for _, t, _ in tiles], Path(tmp))
        sheets, cells = [], []
        for n, ((k, t, line), pic) in enumerate(zip(tiles, pictures)):
            if pic is None:
                continue
            file = Path(tmp) / f"tile{n:03d}.jpg"
            pic.save(file, quality=90)
            cells.append({"path": file, "label": f"voice {k}  {fmt_ts(t)}", "text": line, "mark": None})
        for first in range(0, len(cells), 9):
            group = cells[first:first + 9]
            cols = min(3, len(group))
            to = out if len(cells) <= 9 else out.with_name(f"{out.stem}_{first // 9 + 1}{out.suffix}")
            lines = 2 if font_covers(_font(16), "".join(c["text"] for c in group)) else 0
            build_sheet(group, cols, -(-len(group) // cols), "the screen while each voice speaks alone", to,
                        quality=85, text_lines=lines)
            sheets.append(str(to))
    if sheets:
        print("sheet: " + "  ".join(sheets))
    both = sum(max(0.0, min(b, d) - max(a, c)) for i, (a, b, k) in enumerate(turns) for c, d, m in turns[i + 1:] if m != k)
    if both >= 1:
        print(f"  {both:.0f} s in which voices overlap: words there may be given to the wrong person")
    if segments:
        owners = who_said(spoken_words(segments), turns)
        lost = sum(o is None for o in owners) / max(1, len(owners))
        if lost >= 0.03:
            print(f"  {100 * lost:.0f}% of the words were spoken where no voice was found (noise or music under the speech); "
                  "dialogue marks them 'voice ?'")
    print('next: match letters to people from the sheet and the words, then: speakers DIR --name A="..."')
    return 0


# -------------------------------------------------------------------- dialogue

def who_said(words: list, turns: list) -> list:
    """The letter of the voice heard in the middle of each (time, end, text) word, else the
    nearest one; None when there is none near. Where two overlap, the one already speaking keeps the word."""
    letters, k = [], 0
    for t, end, _ in words:
        mid = (t + end) / 2
        while k < len(turns) and turns[k][1] < mid - 30:
            k += 1
        near = [(max(a - mid, mid - b, 0.0), c) for a, b, c in turns[k:k + 400] if a <= mid + 30]
        gap = min((n[0] for n in near), default=99.0)
        if gap > UNHEARD:
            letters.append(None)
            continue
        close = {c for g, c in near if g <= gap + 1e-9}
        letters.append(letters[-1] if letters and letters[-1] in close else sorted(close)[0])
    return letters


def spoken_words(segments: list) -> list:
    """[(t, end, text)]; a whole line at a time where the captions have no word times."""
    words = []
    for seg in segments:
        if seg.get("w"):
            w = seg["w"]
            for n, x in enumerate(w):
                end = min(w[n + 1][0] if n + 1 < len(w) else x[0] + 0.4, x[0] + 0.8)
                words.append((x[0], end, x[1] + ("(?)" if "(?)" in seg["text"] and len(x) > 2 and x[2] < 0.4 else "")))
        elif seg["text"].strip():
            words.append((seg["t"], seg["t"] + max(0.5, seg.get("d") or 0.5), seg["text"].strip()))
    return words


def dialogue(segments: list, turns: list, longest: int = 600) -> list:
    """[(t, letter, text)]: the words in order, a new entry at each change of speaker. The
    letter is None where the words were spoken but no voice was found. Long entries are cut at
    the end of a sentence."""
    words, out, last = spoken_words(segments), [], 0.0
    for (t, end, text), who in zip(words, who_said(words, turns)):
        full = out and (len(out[-1][2]) > longest * 1.5 or
                        len(out[-1][2]) > longest and re.search(r"[.?!。？！…]['\"”’)]*$", out[-1][2]))
        same = out and out[-1][1] == who and t - last < GAP and not full
        last = end
        if same:
            out[-1][2] += " " + text
        else:
            out.append([t, who, text])
    return [tuple(x) for x in out]


def cmd_dialogue(args) -> int:
    bundle = Path(args.dir)
    manifest = load(bundle)
    data = read_speakers(bundle)
    if not data["turns"]:
        raise YtFramesError("run `vf_sound.py speakers` first")
    segments = _segments(bundle, manifest)
    if not segments:
        raise YtFramesError("there are no captions to divide among the speakers; run vf_bundle.py transcribe first")
    start, end = span_of(manifest, args)
    said = dialogue(segments, data["turns"])
    after = [x[0] for x in said[1:]] + [end + 1]         # an entry lasts until the next one starts
    rows = [(t, f"[{fmt_ts(t)}] {speaker_label(data, who)}: {text}") for (t, who, text), till in zip(said, after)
            if t <= end and till > start]
    words = spoken_words(segments)
    if any(s.get("w") for s in segments):
        for (_, a, _), (b, _, _) in zip(words, words[1:]):
            if b - a >= GAP and start <= a <= end:
                rows.append((a, f"[{fmt_ts(a)}] ({b - a:.0f} s without a transcribed word)"))
    if args.sounds:
        for e in events(sound_of(bundle, manifest, start, end), start, True):
            if e["kind"] in ("applause", "laughter") or e["kind"] == "music" and e["end"] - e["t"] >= 5:
                rows.append((e["t"], f"[{fmt_ts(e['t'])} - {fmt_ts(e['end'])}] ({e['kind']}, by the sound recognizer)"))
    lines = [text for _, text in sorted(rows, key=lambda r: r[0])]
    if not any(s.get("w") for s in segments):
        lines.insert(0, "(whole caption lines: without word times a line with two speakers goes to one of them)")
    if args.out:
        Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"{len(lines)} line(s): {args.out}")
    else:
        print("\n".join(lines))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="vf_sound", description="The sound as a picture, and who speaks when.")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("picture", help="spectrogram, loudness, music, applause and silence under the pictures")
    a.add_argument("dir")
    a.add_argument("start", nargs="?", default=None)
    a.add_argument("end", nargs="?", default=None)
    a.add_argument("--no-tags", action="store_true", help="do not identify sounds (needs no model)")
    a.add_argument("-o", "--out")
    a.set_defaults(func=cmd_picture)
    a = sub.add_parser("speakers", help="find the voices, or give them names")
    a.add_argument("dir")
    a.add_argument("--count", type=int, default=None, help="how many people speak, when you can tell from the screen")
    a.add_argument("--name", action="append", metavar="A=NAME")
    a.add_argument("--set", action="append", metavar="START-END=LETTER", help="correct one span; a new letter is a new person, - is nobody")
    a.add_argument("--discard", action="store_true", help="forget the speakers")
    a.add_argument("-o", "--out", help="where the sheet goes (default speakers.jpg in DIR)")
    a.add_argument("--allow-empty", action="store_true", help="record no turns when no voice is detected")
    a.set_defaults(func=cmd_speakers)
    a = sub.add_parser("dialogue", help="what each speaker said, in order")
    a.add_argument("dir")
    a.add_argument("start", nargs="?", default=None)
    a.add_argument("end", nargs="?", default=None)
    a.add_argument("--sounds", action="store_true", help="mark applause, laughter and music between the lines")
    a.add_argument("-o", "--out")
    a.set_defaults(func=cmd_dialogue)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except YtFramesError as exc:
        print(f"vf_sound: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
