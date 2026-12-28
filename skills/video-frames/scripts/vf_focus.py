#!/usr/bin/env python3
"""vf_focus - what a speaker points at, and what they stress.

    vf_focus.py point DIR [START END] [--max 9] [-o OUT.jpg]
    vf_focus.py emphasis DIR [START END] [--max 10] [-o MAP.png]

point lists the moments at which the speaker says "this", "here", "여기", "이 부분" and
the like, with the place of the mouse pointer or pen at that moment, and draws them on
one sheet: the part of the screen around the pointer, the pointer ringed, both of the
same second. Without a pointer the whole picture of that moment is shown.

emphasis keeps two things apart and draws both on a time line: lines in which the
speaker says outright that something matters ("the key point", "핵심"), and lines that
sound louder or higher than the minute around them.

point needs word times, so run `vf_bundle.py transcribe` first unless the captions have
them. emphasis needs captions, the bundle's sound and numpy.
"""
from __future__ import annotations

import argparse
import bisect
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ytframes import (AUDIO_NAMES, MARK_COLOR, TEXT_SIZE, YtFramesError, _font, build_sheet, fmt_ts,  # noqa: E402
                      font_covers, parse_ts, save_image, set_font, wrap_text)
from vf_bundle import (_is_audio, _proxy, _segments, _tick_of, _tick_time, decode_audio, frame_at, load,  # noqa: E402
                       proxy_frames)

# ------------------------------------------------------------------ pointing words

_HERE = {"here"}
_THERE = {"there"}
_THIS = {"this", "these", "those"}
_NOT_PLACE = {"is", "are", "was", "were", "will", "would", "has", "have", "had", "isn't", "aren't", "wasn't", "weren't",
              "might", "may", "must", "should", "can", "could", "seems", "exists", "go", "goes", "we"}
_NOT_SHOWN = {"video", "episode", "lecture", "course", "class", "week", "year", "month", "morning", "time", "summer",
              "semester", "series", "tutorial", "screencast", "talk", "case", "way", "reason", "means"}
_NOT_THAT = {"time", "point", "case", "way", "moment", "is", "was", "the", "we", "you", "it", "i"}
_THAT_ONE = {"one", "part", "side", "piece", "box", "column", "row", "line", "button", "arrow", "corner"}
_KO_NOUN = r"(?:부분|쪽|그림|그래프|표|식|수식|줄|칸|값|점|선|화살표|버튼|메뉴|박스|네모|동그라미|색|영역|코드|슬라이드|화면|숫자|글자|항|축|곡선)"
_KO_STRONG = re.compile(rf"^(?:여기|요기|이거|이것|이걸|요거|요것|요게|요걸|저거|저것|저걸|이쪽|요쪽|저쪽|얘(?:[가는를도]|네.*)?$|이놈|요놈|"
                        # written as one word only where that cannot be another word (이점, 이식, 이항 ...)
                        r"[이요저](?:부분|그림|그래프|수식|화살표|버튼|메뉴|박스|네모|동그라미|영역|코드|슬라이드|화면|숫자|글자|곡선))")
_KO_WEAK = re.compile(r"^(?:이게|이건|저게|저건|저기|거기|이렇게|요렇게|보시면|보시는|보이시[는죠]|보이는)")
_KO_THIS = {"이", "요", "저"}


def _bare(word: str) -> str:
    return word.casefold().replace("\u2019", "'").strip(".,!?;:\"'()[]…-")


def pointing_words(words: list) -> list:
    """[(index, strength)] of the words that can point at the screen: 2 likely, 1 possible.
    words are the plain texts of one line, in order. Whether one really points is for the
    reader of the picture to decide."""
    out = []
    bare = [_bare(w) for w in words]
    for i, w in enumerate(bare):
        after = bare[i + 1] if i + 1 < len(bare) else ""
        ends = words[i].rstrip()[-1:] in ".,!?;:"
        if w in _HERE:
            strength = 0 if after == "we" and bare[i + 2:i + 3] in (["go"], ["are"]) else 2
        elif w in _THERE:
            strength = 2 if ends or after not in _NOT_PLACE else 0
        elif w in _THIS:
            strength = 0 if w == "those" and after in ("of", "who") else 1 if after in _NOT_SHOWN or after in _NOT_PLACE else 2
        elif w == "that":
            shown = i and bare[i - 1] in ("at", "like") and after not in _NOT_THAT
            strength = 1 if after in _THAT_ONE or ends or shown else 0
        elif w == "that's" and after == "it":
            strength = 1
        elif w == "\ubcf4\uc2dc\uba74" and re.match("[\ub418\ub41c\ub420\ub429\ub3fc]", after) or re.search("\ubfd0\ub9cc|\ubfd0(?:\uc774|$)", w):
            strength = 0                     # "you may take it that ...", "not only this": nothing is shown
        elif _KO_STRONG.match(w):
            strength = 2
        elif w in _KO_THIS and re.match(_KO_NOUN, after):
            strength = 2
        elif _KO_WEAK.match(w):
            strength = 1
        else:
            strength = 0
        if strength:
            out.append((i, strength))
    return out


# ------------------------------------------------------------------ pointer

def pointer_moves(manifest: dict) -> list:
    """[(t, x, y)] from the manifest; entries that make no sense are dropped."""
    entry = manifest.get("pointer") or {}
    if not isinstance(entry, dict) or not entry.get("available") or not isinstance(entry.get("moves"), str):
        return []
    moves = []
    for item in entry["moves"].split(";"):
        try:
            t, x, y = (float(v) for v in item.split(","))
        except ValueError:
            continue
        if 0 <= x <= 1 and 0 <= y <= 1 and t >= 0:
            moves.append((t, x, y))
    return sorted(moves)


LONG_REST = 20.0                 # seconds without a move after which the pointer says nothing


def place_at(moves: list, t: float):
    """(x, y, seconds since it came there) at time t, or None before the first move."""
    past = [m for m in moves if m[0] <= t + 1e-6]
    return (past[-1][1], past[-1][2], t - past[-1][0]) if past else None


def pointer_during(moves: list, t: float, ticks: list):
    """Where the pointer was while the word at time t was spoken: a dict, or None.

    ticks are the times of the sampled pictures. The place is taken at one of them, so
    that ring and picture show the same instant: of the samples from 1 s before to 1.5 s
    after the word, the one at which the pointer lay still longest, near ones first."""
    spots = []
    for tick in (k for k in ticks if t - 1.0 <= k <= t + 1.5):
        at = place_at(moves, tick)
        if at:
            after = next((m[0] for m in moves if m[0] > tick + 1e-6), tick + 9)
            still = min(at[2], 1.0) + min(after - tick, 1.0)
            spots.append((still - 0.8 * abs(tick - t - 0.3), tick, at))
    if not spots:
        return None
    _, tick, (x, y, since) = max(spots)
    if since > LONG_REST:
        return None                                      # left lying, or not a pointer at all
    way = [m for m in moves if t - 1.0 < m[0] <= t + 1.5]
    first = place_at(moves, t - 1.0)
    if first:
        way.insert(0, (t - 1.0, *first[:2]))
    ends = [m[0] for m in way[1:]] + [t + 1.5]
    return {"x": x, "y": y, "tick": tick, "still": since, "moved": any(t - 2.0 <= m[0] <= t + 1.5 for m in moves),
            "path": [m[1:] for m in way], "stops": [m[1:] for m, end in zip(way, ends) if end - m[0] >= 0.39]}


def moments(manifest: dict, segments: list, start: float, end: float) -> list:
    """Pointing words of a span, those that follow each other at the same place joined."""
    moves = pointer_moves(manifest)
    changes = [f for f in manifest["frames"] if f.get("changed_box")]
    smp = manifest["sampling"]
    ticks = [_tick_time(manifest, k) for k in range(int(smp.get("sampled") or 0))]
    out = []
    for seg in segments:
        words = seg.get("w") or []
        for i, strength in pointing_words([w[1] for w in words]):
            t = words[i][0]
            if not start - 1e-6 <= t <= end + 1e-6:
                continue
            k = bisect.bisect_left(ticks, t - 1.0)
            at = pointer_during(moves, t, ticks[k:k + int(3 * smp["fps"]) + 1])
            new = next((f for f in changes if t - 1.5 <= f["t"] <= t + 1.5), None)
            score = strength + (2 if at and at["moved"] else 0) + (1 if new else 0)
            last = out[-1] if out else None
            same = last and t - last["until"] <= 2.5 and (t - last["until"] <= 1 or
                (not at and not last["at"]) or (at and last["at"] and abs(at["x"] - last["at"]["x"]) < 0.06
                                                and abs(at["y"] - last["at"]["y"]) < 0.08))
            if same:
                last["until"] = t
                last["words"].append(_bare(words[i][1]))
                if score > last["score"]:
                    last.update(t=t, at=at, score=score, new=new, strength=strength)
                if last["segs"][-1] is not seg:
                    last["segs"].append(seg)
                last["marks"].add((id(seg), i))
                continue
            out.append({"t": t, "until": t, "words": [_bare(words[i][1])], "segs": [seg], "marks": {(id(seg), i)},
                        "at": at, "new": new, "score": score, "strength": strength})
    return out


def quote(moment: dict, around: int = 9) -> str:
    """The words round a moment, the pointing ones in «»."""
    words = [(f"«{w[1]}»" if (id(s), i) in moment["marks"] else w[1]) for s in moment["segs"] for i, w in enumerate(s["w"])]
    hits = [k for k, w in enumerate(words) if w.startswith("«")]
    lo, hi = max(0, hits[0] - around), min(len(words), hits[-1] + around + 1)
    return ("... " if lo else "") + " ".join(words[lo:hi]) + (" ..." if hi < len(words) else "")


def sharpest(bundle: Path, manifest: dict, t: float, shot, box):
    """The best picture of the sampled second shot (a proxy file). When a full-size kept frame
    shows nearly the same inside box, it is used with the few differing places, such as the
    cursor, filled in from the proxy: sharp, and still the screen of that very second."""
    from PIL import Image, ImageChops, ImageFilter
    around = [f for f in manifest["frames"] if f.get("file") and (bundle / f["file"]).is_file()]
    near = sorted(around, key=lambda f: abs(f["t"] - t))[:4]
    if shot is None:
        fr = frame_at(manifest, t)
        fr = fr if fr in around else (near[0] if near else None)
        return (Image.open(bundle / fr["file"]).convert("RGB"), f"frame #{fr['n']:03d}") if fr else (None, "")
    small = Image.open(shot).convert("RGB")
    area = tuple(int(v * s) for v, s in zip(box, small.size * 2))
    best = None
    for fr in near:
        full = Image.open(bundle / fr["file"]).convert("RGB")
        diff = ImageChops.difference(small.convert("L"), full.convert("L").resize(small.size, Image.BOX))
        hist = diff.crop(area).histogram()
        share = sum(hist[40:]) / sum(hist)
        if best is None or share < best[0]:
            best = (share, fr, full, diff)
    if best is None or best[0] > 0.02:
        return small, "proxy"
    _, fr, full, diff = best
    mask = diff.point(lambda v: 255 if v >= 40 else 0).filter(ImageFilter.MaxFilter(9)).resize(full.size, Image.NEAREST)
    return Image.composite(small.resize(full.size, Image.LANCZOS), full, mask), f"frame #{fr['n']:03d}"


def ring(image, at: dict):
    """Ring the pointer and draw the way it went."""
    from PIL import ImageDraw
    draw, (w, h) = ImageDraw.Draw(image), image.size
    path = [(x * w, y * h) for x, y in at["path"]]
    if len(path) > 1:
        draw.line(path, fill=MARK_COLOR, width=max(2, w // 500))
    r = max(9, w // 45)
    for x, y in at["stops"]:
        if max(abs(x - at["x"]) * w, abs(y - at["y"]) * h) <= r:
            continue                                     # keep the inside of the ring clear: the cursor shows there
        draw.ellipse([x * w - w / 180, y * h - w / 180, x * w + w / 180, y * h + w / 180], fill=MARK_COLOR)
    x, y = at["x"] * w, at["y"] * h
    for grow, color in ((2, (255, 255, 255)), (0, MARK_COLOR)):
        draw.ellipse([x - r - grow, y - r - grow, x + r + grow, y + r + grow], outline=color, width=3 if grow == 0 else 2)


def view_box(at: dict, part: float = 0.5) -> tuple:
    """The part of the picture to show: half its width and height, with the pointer inside."""
    x0 = min(max(at["x"] - part / 2, 0), 1 - part)
    y0 = min(max(at["y"] - part / 2, 0), 1 - part)
    return x0, y0, x0 + part, y0 + part


def cmd_point(args) -> int:
    from PIL import Image
    bundle = Path(args.dir)
    manifest = load(bundle)
    smp = manifest["sampling"]
    start = parse_ts(args.start) if args.start else smp["start"]
    end = parse_ts(args.end) if args.end else smp["end"]
    if end < start:
        raise YtFramesError("END must not be earlier than START")
    segments = _segments(bundle, manifest)
    if not any(s.get("w") for s in segments):
        raise YtFramesError("the captions of this bundle have no word times"
                            + ("; run vf_bundle.py transcribe first" if (manifest.get("audio") or {}).get("available") else ""))
    found = moments(manifest, segments, start, end)
    entry = manifest.get("pointer")
    if entry is None:
        print("POINTER  not in this bundle (made before ytframes 3.3): the pictures show the moment, not the place")
    elif not pointer_moves(manifest):
        print(f"POINTER  none: {entry.get('reason') or 'no moves'}; look at the pictures for a hand or a new mark")
    else:
        print(f"POINTER  {len(pointer_moves(manifest))} moves; places are x,y in percent from the top left corner")
    if not found:
        print("no pointing words in this span")
        return 0
    best = sorted(sorted(found, key=lambda m: -m["score"])[:args.max], key=lambda m: m["t"])
    print(f"{len(found)} moment(s) with pointing words from {fmt_ts(start)} to {fmt_ts(end)}"
          + (f"; the {len(best)} likeliest are on the sheet (*), narrow the span for the others" if len(found) > len(best) else ""))
    proxy, files = None, {}
    try:
        proxy, ticks = _proxy(bundle, manifest)
    except YtFramesError as exc:
        print(f"note: {exc}")
    listed = sorted(sorted(found, key=lambda m: -m["score"])[:max(40, args.max)], key=lambda m: m["t"])
    if len(listed) < len(found):
        print(f"listing the {len(listed)} likeliest; narrow the span to see the rest")
    for m in listed:
        at, bits = m["at"], []
        if at:
            how = ("came there just then" if at["still"] < 0.6 else f"there for {at['still']:.0f} s" if at["still"] >= 1 else
                   "there for under 1 s") + ("" if at["moved"] else ", so perhaps not pointing")
            bits.append(f"pointer at {at['x'] * 100:.0f},{at['y'] * 100:.0f} ({how})")
        if m["new"]:
            bits.append(f"new on screen: frame #{m['new']['n']:03d} (crop DIR {m['new']['n']})")
        star = "*" if m in best else " "
        print(f" {star} {fmt_ts(m['t'])}.{int(m['t'] * 10) % 10}  {quote(m)}\n      {'; '.join(bits) or 'no pointer or change seen'}")
    out = Path(args.out) if args.out else bundle / f"point_{int(start):06d}_{int(end):06d}.jpg"
    with tempfile.TemporaryDirectory(prefix="vf_point_") as tmp:
        tiles = []
        for k, m in enumerate(best):
            shot = None
            if proxy:
                tick = _tick_of(manifest, m["at"]["tick"] if m["at"] else m["t"] + 0.7, ticks)
                if tick not in files:
                    files[tick] = proxy_frames(proxy, tick, tick, Path(tmp) / f"t{tick}", manifest)[0]
                shot = files[tick]
            box = view_box(m["at"]) if m["at"] and m["at"]["moved"] else (0, 0, 1, 1)
            image, source = sharpest(bundle, manifest, m["t"], shot, box)
            if image is None:
                continue
            if m["at"]:
                ring(image, m["at"])
                image = image.crop(tuple(int(v * s) for v, s in zip(box, image.size * 2)))
            if image.width < 640:                        # a proxy picture among sharp ones
                image = image.resize((640, round(image.height * 640 / image.width)), Image.LANCZOS)
            path = Path(tmp) / f"tile{k}.jpg"
            save_image(image, path, 92)
            tiles.append({"path": path, "label": f"{fmt_ts(m['t'])}  {'/'.join(dict.fromkeys(m['words']))}  | {source}",
                          "text": quote(m, 7)})
        if not tiles:
            print("no pictures are in this folder")
            return 0
        set_font(args.font)
        lines = 3 if font_covers(_font(TEXT_SIZE), "".join(t["text"] for t in tiles)) else 0
        out.parent.mkdir(parents=True, exist_ok=True)
        for first in range(0, len(tiles), 9):            # more than nine on a sheet get too small to read
            group = tiles[first:first + 9]
            cols = min(3, len(group))
            path = out if len(tiles) <= 9 else out.with_name(f"{out.stem}_{first // 9 + 1}{out.suffix}")
            size, _, _ = build_sheet(group, cols, -(-len(group) // cols),
                                     f"pointing words {fmt_ts(start)} - {fmt_ts(end)} | ring: pointer, dots: where it "
                                     "paused, line: its way", path, quality=88, text_lines=lines)
            print(f"sheet: {path}  ({size[0]}x{size[1]}, {len(group)} tiles)")
    return 0


# ------------------------------------------------------------------ emphasis

HOP = 0.02                       # seconds between measurements
AROUND = 60.0                    # a line is compared with the speech this many seconds either side
CUES = [
    (re.compile(r"\b(?:most |very |really |more )?important(?:ly)?\b|\bcrucial\b|\bessential\b|\bkey (?:point|idea|thing|concept|"
                r"takeaway|insight)|\bthe point is\b|\bmain (?:point|idea|thing)|\bremember\b|\bdon'?t forget\b|\bkeep in mind\b|"
                r"\bin (?:other words|summary|short|conclusion)\b|\bto sum(?:marize| up)\b|\bas a summary\b|\btake ?away\b|"
                r"\bwhat i want (?:you )?to (?:say|show|see|know|remember)\b|\bnote that\b|\bon the (?:exam|test)\b", re.I)),
    # Only where the speaker says of something that it matters: a lecture on feature importance has the word in
    # every other line. The intensifier belongs to the phrase, so the habit rule cannot drop "most important".
    (re.compile(r"(?:(?:가장|제일|상당히|굉장히|매우|아주|정말|진짜|특히|무엇보다|엄청|너무|더|되게) ?)?중요(?:합니다|하겠|하죠|하다(?!(?:라|이라)?고 ?(?:봤|보|판단|생각))|한데|해요|하구요|하고요|하니까|하거든|"
                r"한 ?(?:문제|이슈|포인트|역할|이유|부분|건|것[은이]|게 |요소|개념|점|내용|얘기|특징|팩터|질문|측면|사항|단계)|하고 [가-힣]+적|한 (?:[가-힣]+ ){0,2}[가-힣]+(?:입니다|이죠|이에요|예요))|핵심|요점|"
                r"(?<!체크 )(?<!데이터 )(?<![가-힣])포인트|결론(?!을 내)|기억하(?!시[지죠는])|알아 ?두(?:셔야|어야|시면 좋|세요)|유의하|외우|외워|잊지|반드시|(?<![가-힣])꼭(?![가-힣])(?!.{0,14}(?:않|안 |없|아니))|"
                r"(?<![가-힣])주의(?!를 기울|력)|시험에|시험 ?문제|정리하(?:면|자면)|요약하|다시 말해|다시 한번 ?(?:말씀|강조|말하|정리|짚)|"
                r"한마디로|강조|명심")),
]
_STOP = set("the a an and or of to in on for is are was were be been it its that this these those we you i he she they "
            "so but with as at by from have has had do does did not no if then there here what which who when how why "
            "can could will would just like well now okay ok right yeah uh um go going gonna get got one some more all "
            "그 이 저 것 거 수 좀 더 네 예 자 뭐 그래서 그리고 그런데 근데 하는 있는 있습니다 합니다 됩니다 이제 그냥 어 음".split())


def loudness(samples, rate: int = 16000):
    """Per HOP: loudness in dB."""
    import numpy as np
    hop, width = int(rate * HOP), 1024
    count = max(1, len(samples) // hop)
    total = np.concatenate([[0.0], np.cumsum(np.concatenate([samples, np.zeros(width)]).astype(np.float64) ** 2)])
    at = np.arange(count) * hop
    return 10 * np.log10((total[at + width] - total[at]) / width + 1e-10)


def loudness_and_pitch(samples, rate: int = 16000):
    """Per HOP: loudness in dB and voice pitch in semitones (nan where there is no voice)."""
    import numpy as np
    hop, width = int(rate * HOP), 1024
    padded = np.concatenate([samples, np.zeros(width, dtype=samples.dtype)])
    count = max(1, len(samples) // hop)
    db, pitch = np.empty(count), np.full(count, np.nan)
    window = np.hanning(width)
    base = np.fft.irfft(np.abs(np.fft.rfft(window, 2 * width)) ** 2)[:width]
    lo, hi = rate // 400, rate // 70                     # voices lie between 70 and 400 Hz
    for a in range(0, count, 4000):
        idx = np.arange(a, min(count, a + 4000))
        block = padded[idx[:, None] * hop + np.arange(width)]
        db[idx] = 10 * np.log10((block ** 2).mean(axis=1) + 1e-10)
        block = (block - block.mean(axis=1, keepdims=True)) * window
        corr = np.fft.irfft(np.abs(np.fft.rfft(block, 2 * width)) ** 2)[:, :hi + 2]
        corr = corr / (corr[:, :1] + 1e-12) / (base[:hi + 2] / base[0])
        part = corr[:, lo:hi]
        # the first peak nearly as high as the highest, so half the pitch is not taken for it
        top = part.max(axis=1)
        good = (part >= 0.9 * top[:, None]) & (part >= corr[:, lo - 1:hi - 1]) & (part >= corr[:, lo + 1:hi + 1])
        lag = lo + good.argmax(axis=1)
        voiced = (top > 0.5) & good.any(axis=1)
        pitch[idx[voiced]] = 12 * np.log2(rate / lag[voiced] / 100.0)
    return db, pitch


def _spread(values, floor: float) -> float:
    import numpy as np
    return max(floor, 1.48 * float(np.median(np.abs(values - np.median(values)))))


def measure(segments: list, samples, base: float) -> list:
    """What sets each caption line apart from the speech around it, one dict per line."""
    import numpy as np
    db, pitch = loudness_and_pitch(samples)
    speech = db > np.percentile(db, 95) - 25
    rows = []
    for k, seg in enumerate(segments):
        end = seg["t"] + max(seg.get("d") or 0, 0.3)
        if k + 1 < len(segments):
            end = min(end, max(segments[k + 1]["t"], seg["t"] + 0.3))
        a, b = int((seg["t"] - base) / HOP), int((end - base) / HOP)
        a, b = max(0, a), min(len(db), max(b, a + 1))
        on = speech[a:b]
        voice = pitch[a:b][on]
        voice = voice[~np.isnan(voice)]
        text = seg["text"].replace("(?)", "")
        size = len(re.sub(r"[\W_]", "", text))
        rows.append({"t": seg["t"], "end": end, "text": text, "seg": seg, "a": a, "b": b,
                     "loud": float(np.percentile(db[a:b][on], 75)) if on.sum() >= 10 else np.nan,
                     "high": float(np.percentile(voice, 85)) if len(voice) >= 10 else np.nan,
                     "pace": size / max(0.3, on.sum() * HOP) if size >= 8 and on.sum() >= 25 else np.nan,
                     "pause": 0.0})
        before = speech[max(0, a - 250):a + 10][::-1]
        first = int(np.argmax(before[10:])) if before[10:].any() else len(before[10:])
        rows[-1]["pause"] = first * HOP if a > 0 else 0.0
    for key, floor in (("loud", 1.0), ("high", 1.0), ("pace", 1.0)):
        values = np.array([r[key] for r in rows], dtype=float)
        times = np.array([r["t"] for r in rows])
        for r in rows:
            near = values[(np.abs(times - r["t"]) <= AROUND) & ~np.isnan(values)]
            r[key + "_by"] = 0.0 if np.isnan(r[key]) or len(near) < 4 else r[key] - float(np.median(near))
            r[key + "_z"] = 0.0 if np.isnan(r[key]) or len(near) < 4 else r[key + "_by"] / _spread(near, floor)
            if key == "pace" and r[key + "_by"]:
                r["slower"] = -r[key + "_by"] / float(np.median(near))
    return rows


def said_again(rows: list) -> None:
    """Adds "twice": content words said three times or more within one line."""
    for r in rows:
        words = [_bare(x) for x in r["text"].split()]
        r["twice"] = sorted({w for w in words if words.count(w) >= 3 and w not in _STOP
                             and len(w) > (3 if w.isascii() else 1)})


def drop_habits(rows: list) -> None:
    """Adds "cues": the telling phrases of each line. One that turns up all the time
    ("basically" in every other line) is a habit of the speaker and tells nothing."""
    for r in rows:
        r["cues"] = [m.group(0) for pattern in CUES for m in pattern.finditer(r["text"])]
    said = [c.casefold() for r in rows for c in set(r["cues"])]
    habits = {c for c in said if said.count(c) >= 4 and said.count(c) > 0.05 * len(rows)}
    for r in rows:
        r["cues"] = [c for c in r["cues"] if c.casefold() not in habits]


def score(row: dict) -> None:
    """Adds "said" (the speaker marks the line in words), "voice" (how much it stands out by
    sound; each measure counts up to a cap, so no single one decides) and "why"."""
    def up(z, cap=2.5):
        return min(max(z, 0.0), cap)
    cues = row["cues"]
    row["voice"] = up(row["loud_z"]) + up(row["high_z"])
    row["said"] = bool(cues)
    why = []
    if row["loud_z"] >= 0.7:
        why.append(f"louder by {row['loud_by']:.0f} dB")
    if row["high_z"] >= 0.7:
        why.append(f"higher by {row['high_by']:.0f} semitones")
    if row["pace_z"] <= -0.7:
        why.append(f"{row['slower'] * 100:.0f}% slower")
    if row["pause"] >= 0.7:
        why.append(f"after a {row['pause']:.1f} s pause")
    if cues:
        why.append("says " + ", ".join(f'"{c}"' for c in dict.fromkeys(cues)))
    if row["twice"]:
        why.append("repeats " + ", ".join(row["twice"][:3]))
    row["why"] = why


def draw_map(rows: list, listed: list, chapters: list, start: float, end: float, title: str, out: Path) -> None:
    """The time line: a bar per line as high as it stands out by sound; listed lines are
    numbered, and those marked in words are blue."""
    from PIL import Image, ImageDraw
    ink, soft, grid, axis = (25, 25, 25), (102, 102, 102), (231, 231, 231), (194, 194, 194)
    quiet, loud, said = (212, 212, 212), (102, 102, 102), (37, 125, 224)
    width, left, plot = 1400, 40, 200
    font, small = _font(20), _font(17)
    drawable = font_covers(font, title + "".join(r["text"] for r in listed) + "".join(c["title"] for c in chapters))
    top, row_h = 78 + (24 if chapters else 0), 30
    image = Image.new("RGB", (width, top + plot + 58 + row_h * len(listed) + 20), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    scale = (width - 2 * left) / max(1e-9, end - start)
    at = lambda t: left + (t - start) * scale  # noqa: E731
    draw.text((left, 16), "Emphasis map", fill=ink, font=_font(24))
    x = left
    for color, name in ((said, "says it matters"), (loud, "stands out by voice"), (quiet, "other lines")):
        draw.rectangle([x, 51, x + 13, 64], fill=color)
        draw.text((x + 20, 46), name, fill=soft, font=small)
        x += 44 + int(draw.textlength(name, font=small))
    draw.text((x, 46), "bar height: louder and higher than the minute around" + (f"  |  {title[:60]}" if drawable else ""),
              fill=soft, font=small)
    peak = max([r["voice"] for r in rows] + [1.0])
    base = top + plot
    step = next(s for s in (10, 30, 60, 120, 300, 600, 1200, 3600) if (end - start) / s <= 13 or s == 3600)
    mark = (int(start) // step + (1 if start % step else 0)) * step
    while mark <= end:
        draw.line([at(mark), top + 12, at(mark), base], fill=grid)
        draw.text((at(mark), base + 8), fmt_ts(mark), fill=soft, font=small, anchor="ma")
        mark += step
    for c in chapters if drawable else []:
        if start <= c["t"] < end:
            later = min([o["t"] for o in chapters if o["t"] > c["t"]] + [end])
            name, _ = wrap_text(c["title"], small, max(10, int((later - c["t"]) * scale) - 14), 1)
            draw.line([at(c["t"]), top - 24, at(c["t"]), base], fill=axis)
            draw.text((at(c["t"]) + 5, top - 24), name[0] if name else "", fill=soft, font=small)
    numbers = {id(r): n for n, r in enumerate(listed, start=1)}
    tops = []
    free = {}                                            # where the last number went, so that two do not overlap
    for r in rows:
        x0, x1 = at(max(start, r["t"])), at(min(end, r["end"]))
        high = max((plot - 54) * max(0.0, r["voice"]) / peak, 5 if id(r) in numbers else 0)
        if high >= 1:
            draw.rectangle([x0, base - high, max(x0 + 1, x1 - 2), base - 1],
                           fill=quiet if id(r) not in numbers else said if r["said"] else loud)
        if id(r) in numbers:
            tops.append((r, (x0 + x1) / 2, base - high - 4))
    for r, x, y in tops:                                 # over all bars, on a patch of white
        if free and x - free["x"] < 22 and abs(y - free["y"]) < 18:
            y = free["y"] - 18
        free = {"x": x, "y": y}
        box = draw.textbbox((x, y), str(numbers[id(r)]), font=small, anchor="mb")
        draw.rectangle([box[0] - 2, box[1] - 1, box[2] + 2, box[3] + 1], fill=(255, 255, 255))
        draw.text((x, y), str(numbers[id(r)]), fill=ink, font=small, anchor="mb")
    draw.line([left, base, width - left, base], fill=axis)
    for n, r in enumerate(listed, start=1):
        y = base + 46 + (n - 1) * row_h
        draw.rectangle([left - 14, y + 4, left - 8, y + 20], fill=said if r["said"] else loud)
        draw.text((left, y), f"{n}", fill=ink, font=font)
        draw.text((left + 34, y), fmt_ts(r["t"]), fill=soft, font=font)
        text = wrap_text(r["text"], font, width - 2 * left - 110, 1)[0] if drawable else ["; ".join(r["why"])]
        draw.text((left + 110, y), text[0] if text else "", fill=ink, font=font)
    out.parent.mkdir(parents=True, exist_ok=True)
    image.save(out)


def cmd_emphasis(args) -> int:
    bundle = Path(args.dir)
    manifest = load(bundle)
    segments = _segments(bundle, manifest)
    if not segments:
        raise YtFramesError("there are no captions to attach the emphasis to; run vf_bundle.py transcribe first")
    audio = manifest.get("audio") or {}
    if not audio.get("available"):
        raise YtFramesError("this bundle has no sound (" + (audio.get("reason") or "it was made by an older ytframes") + ")")
    if audio.get("file") not in AUDIO_NAMES or not _is_audio(bundle / audio["file"]):
        raise YtFramesError("the sound file is missing from this folder or is not an audio file")
    try:
        import numpy  # noqa: F401
    except ImportError:
        raise YtFramesError("numpy is needed: pip install numpy") from None
    base = float(audio["start"])
    rows = measure(segments, decode_audio(bundle / audio["file"], 0.0, None), base)
    said_again(rows)
    drop_habits(rows)
    for r in rows:
        score(r)
    total, smp = len(rows), manifest["sampling"]
    start = parse_ts(args.start) if args.start else smp["start"]
    end = parse_ts(args.end) if args.end else smp["end"]
    rows = [r for r in rows if start - 1e-6 <= r["t"] <= end + 1e-6]       # measured against all, then cut
    if end <= start or not rows:
        raise YtFramesError("there are no caption lines in that span")
    marked, voiced = [r for r in rows if r["said"]], []
    for r in sorted(rows, key=lambda r: -r["voice"]):
        if len(voiced) < args.max and r["voice"] >= 1.5 and not r["said"] \
                and all(abs(r["t"] - p["t"]) >= args.apart for p in voiced):
            voiced.append(r)
    voiced.sort(key=lambda r: r["t"])
    listed = sorted(marked + voiced, key=lambda r: r["t"])
    numbers = {id(r): n for n, r in enumerate(listed, start=1)}
    print(f"{total} lines measured" + (f", {len(rows)} in this span" if len(rows) < total else "")
          + "; numbers are those on the map")

    def show(r):
        fr = frame_at(manifest, r["t"])
        more = f"  (+{fr['skipped_changes']} changes not shown after it: use still)" if fr.get("skipped_changes") else ""
        print(f" {numbers[id(r)]:>2}  {fmt_ts(r['t'])}  frame #{fr['n']:03d} sheet {fr['sheet']}{more}")
        k = next(i for i, x in enumerate(rows) if x is r)
        after = rows[k + 1]["text"] if k + 1 < len(rows) else ""
        print(f"      {r['text']}" + (f" | {after}" if after else "") + f"\n      {'; '.join(r['why'])}")

    print(f"SAYS IT MATTERS  {len(marked)} line(s) with a phrase that marks them")
    for r in marked:
        show(r)
    print(f"STANDS OUT BY VOICE  the {len(voiced)} strongest others; this says how it was said, not that it matters")
    for r in voiced:
        show(r)
    set_font(args.font)
    out = Path(args.out) if args.out else bundle / "emphasis.png"
    draw_map(rows, listed, manifest["source"].get("chapters") or [], start, end,
             str(manifest["source"].get("title") or ""), out)
    print(f"map: {out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="vf_focus", description="Where the speaker points, and what they stress.")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("point", help='what "this" and "here" point at')
    a.add_argument("dir")
    a.add_argument("start", nargs="?", default=None)
    a.add_argument("end", nargs="?", default=None)
    a.add_argument("--max", type=int, default=9, help="how many pictures to draw, nine to a sheet (default 9)")
    a.add_argument("--font", default=None)
    a.add_argument("-o", "--out", default=None)
    a.set_defaults(func=cmd_point)
    a = sub.add_parser("emphasis", help="the lines the speaker stresses, with a map")
    a.add_argument("dir")
    a.add_argument("start", nargs="?", default=None)
    a.add_argument("end", nargs="?", default=None)
    a.add_argument("--max", type=int, default=10, help="how many lines that stand out by voice to list (default 10)")
    a.add_argument("--apart", type=float, default=12.0, help="least seconds between two of them (default 12)")
    a.add_argument("--font", default=None)
    a.add_argument("-o", "--out", default=None)
    a.set_defaults(func=cmd_emphasis)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if getattr(args, "max", 1) < 1:
            raise YtFramesError("--max must be at least 1")
        return args.func(args)
    except YtFramesError as exc:
        print(f"vf_focus: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
