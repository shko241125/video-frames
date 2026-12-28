#!/usr/bin/env python3
"""vf_study - questions, answers log and Anki cards for a video-frames bundle.

    vf_study.py add STUDY.json DIR ITEMS.json        check questions against the bundle and store them
    vf_study.py next STUDY.json [--count 1] [--segment N]
    vf_study.py grade STUDY.json ID SCORE [--note "what was missing"] [--retry]
    vf_study.py report STUDY.json
    vf_study.py cards STUDY.json DIR -o OUT.apkg [--asked | --weak]   (needs genanki)

STUDY.json is the learner's file: the questions, every graded answer and when.
Keep it with the bundle and a later session can carry on from it.

`add` refuses a question whose evidence is not in the bundle: a quote has to be
in the captions near the time given. It cannot tell whether the answer is right.
Everything taken from the video is escaped before it goes on a card.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import difflib
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ytframes import AUDIO_NAMES, YtFramesError, fmt_ts, parse_ts  # noqa: E402
from vf_bundle import UNSURE, _is_audio, _segments, board_shot, load, screen_at  # noqa: E402

SCHEMA = "video-frames-study/1"
KINDS = ("recall", "explain", "apply", "listen")
SOURCES = ("said", "shown", "both", "added")
IMAGE = ("back", "front", "board", "none")
NEAR = 20.0              # a quote is looked for this many seconds around the time given
SAME = 0.8               # likeness that still counts as the same words (spelling corrected from the screen)
CLIP_MIN, CLIP_MAX = 4.0, 15.0
SPACING = (0, 0, 1, 3)   # days until a question is due again after a score of 0, 1, 2, 3
MODEL_ID = 1735400921    # fixed, so that Anki recognises the note type of every deck made here


def now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0)


def read_json(path: Path, what: str):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        raise YtFramesError(f"{what} not found: {path}") from None
    except ValueError as exc:
        raise YtFramesError(f"{path} is not valid JSON: {exc}") from None


def load_study(path: Path) -> dict:
    study = read_json(path, "study file")
    if not isinstance(study, dict) or study.get("schema") != SCHEMA:
        raise YtFramesError(f"{path} is not a study file made by this tool")
    return study


def save_study(path: Path, study: dict) -> None:
    """Write beside the file, then swap: an interrupted write must not lose the log."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(study, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


# --------------------------------------------------------------------------- evidence

def plain(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.replace("(?)", "")).casefold()


_NEGATION = re.compile(r"\b(?:not|no|never|none|without|cannot|nor)\b|n['\u2019]t\b|안\s|못\s|못하|않|없|아니|아닌|말고", re.I)


def turns_meaning(ours: str, theirs: str) -> bool:
    """Whether two near-identical wordings differ in a negation or a number."""
    def key(text):
        return len(_NEGATION.findall(text + " ")), re.findall(r"\d+", text)
    return key(ours) != key(theirs)


def timed_words(segments: list) -> list:
    """[(seconds, text, line index, exact, probability)]. Captions without word times get
    their words spread evenly over the line, marked as not exact."""
    out = []
    for n, seg in enumerate(segments):
        if seg.get("w"):
            out += [(w[0], w[1], n, True, w[2] if len(w) > 2 else 1.0) for w in seg["w"]]
            continue
        words = seg["text"].split()
        following = segments[n + 1]["t"] if n + 1 < len(segments) else seg["t"] + (seg.get("d") or 3.0)
        span = max(0.1, min(seg.get("d") or 3.0, max(0.1, following - seg["t"])))
        out += [(seg["t"] + span * i / len(words), w, n, False, 1.0) for i, w in enumerate(words)]
    return sorted(out, key=lambda w: w[0])


def find_quote(words: list, quote: str, t: float):
    """(first, last, likeness) as indexes into words for the place nearest t that says the
    quote, exactly or nearly so; None when it is nowhere in the captions."""
    want = plain(quote)
    if not want:
        return None
    text, owner = "", []
    for i, w in enumerate(words):
        bare = plain(w[1])
        text += bare
        owner += [i] * len(bare)
    best, at = None, text.find(want)
    while at >= 0:
        first, last = owner[at], owner[at + len(want) - 1]
        if best is None or abs(words[first][0] - t) < abs(words[best[0]][0] - t):
            best = (first, last, 1.0)
        at = text.find(want, at + 1)
    if best:
        return best
    # The screen's spelling may have replaced a misheard word: accept close wording near t.
    near = [i for i, w in enumerate(words) if abs(w[0] - t) <= NEAR]
    count = len(quote.split())
    for k in range(len(near)):
        for size in {max(1, count - 1), count, count + 1}:
            span = near[k:k + size]
            if len(span) == size:
                same = difflib.SequenceMatcher(None, want, plain("".join(words[i][1] for i in span)),
                                               autojunk=False).ratio()
                if same >= SAME and (best is None or same > best[2]):
                    best = (span[0], span[-1], same)
    return best


def clip_span(words: list, segments: list, first: int, last: int, limits: tuple, kind: str) -> list:
    """The sound to play for a quote. It starts with the line the quote is in, so the reason
    before it is heard too, unless that gets long; a listening card plays the quote alone."""
    exact = words[first][3] and words[last][3]
    pad = 0.25 if exact else 0.8

    def end_of(i: int) -> float:
        spoken = words[i][0] + 1.0
        return min(spoken, words[i + 1][0]) if i + 1 < len(words) else spoken

    start, end = words[first][0], end_of(last)
    line = min(start, segments[words[first][2]]["t"])
    if kind != "listen" and end - line <= CLIP_MAX:
        start = line
    if end - start < CLIP_MIN:
        a, b = words[first][2], words[last][2]
        start = min(start, segments[a]["t"])
        end = max(end, max(end_of(i) for i, w in enumerate(words) if w[2] == b))
        if end - start > CLIP_MAX:
            start, end = words[first][0], end_of(last)
    return [round(max(limits[0], start - pad), 2), round(min(limits[1], end + pad), 2)]


def check_item(raw, manifest: dict, segments: list, words: list) -> tuple:
    """(clean item, warnings); raises with every problem found in it."""
    if not isinstance(raw, dict):
        raise YtFramesError("an item must be a JSON object")
    name = str(raw.get("id") or "")
    wrong, warn = [], []
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", name):
        wrong.append("id must be 1-40 letters, digits, - or _")
    unknown = sorted(set(raw) - {"id", "kind", "segment", "q", "a", "points", "t", "end", "quote", "source",
                                 "image", "tags"})
    if unknown:
        wrong.append(f"unknown field(s): {', '.join(unknown)}")
    kind, source = raw.get("kind", "recall"), raw.get("source")
    image = raw.get("image", "back")
    for value, allowed, label in ((kind, KINDS, "kind"), (source, SOURCES, "source"), (image, IMAGE, "image")):
        if value not in allowed:
            wrong.append(f"{label} must be one of {', '.join(allowed)}")
    q, a = str(raw.get("q") or "").strip(), str(raw.get("a") or "").strip()
    quote = str(raw.get("quote") or "").strip()
    if not q or not a:
        wrong.append("q and a must not be empty")
    points = raw.get("points") or []
    if not isinstance(points, list) or not all(isinstance(p, str) and p.strip() for p in points):
        wrong.append("points must be a list of texts")
        points = []
    if kind == "explain" and not points:
        wrong.append("an explain item needs points: what a full answer has to contain")
    segment = raw.get("segment", 1)
    if not isinstance(segment, int) or isinstance(segment, bool) or segment < 1:
        wrong.append("segment must be a whole number from 1")
    tags = raw.get("tags") or []
    if not isinstance(tags, list) or not all(isinstance(x, str) for x in tags):
        wrong.append("tags must be a list of texts")
        tags = []
    smp = manifest["sampling"]
    limits = (float(smp["start"]), float(smp["end"]))
    t = end = None
    try:
        t = parse_ts(raw["t"]) if raw.get("t") is not None else None
        end = parse_ts(raw["end"]) if raw.get("end") is not None else None
    except YtFramesError as exc:
        wrong.append(str(exc))
    else:
        if t is None:
            wrong.append("t is missing: the time in the video the question is about")
        elif not limits[0] <= t <= limits[1]:
            wrong.append(f"t {fmt_ts(t)} is outside the capture ({fmt_ts(limits[0])} - {fmt_ts(limits[1])})")
            t = None
        if t is not None and end is not None and not t < end <= t + 60:
            wrong.append("end must be later than t, by at most 60 seconds")
            end = None
    if source in ("said", "both") and not quote:
        wrong.append(f"source {source} needs a quote from the captions")
    if kind == "listen" and not quote:
        wrong.append("a listen item needs the quote that is played")
    clip = [t, end] if t is not None and end is not None else None
    if quote and t is not None:
        if not segments:
            wrong.append("there is a quote but the bundle has no captions (transcribe it first, or use source shown)")
        else:
            hit = find_quote(words, quote, t)
            if hit is None:
                wrong.append(f"the quote is not in the captions near {fmt_ts(t)}: {quote!r}")
            elif abs(words[hit[0]][0] - t) > NEAR:
                wrong.append(f"the quote is said at {fmt_ts(words[hit[0]][0])}, not near {fmt_ts(t)}")
            else:
                first, last, same = hit
                if same < 1:
                    heard = " ".join(w[1] for w in words[first:last + 1])
                    if turns_meaning(quote, heard):
                        warn.append(f"MEANING: a negation or number differs from the captions, which have: {heard!r}. "
                                    "Settle which is right (slide, transcript.txt, transcribe that span without --terms) "
                                    "before you use this item")
                    else:
                        warn.append(f"quote differs from the captions, which have: {heard!r}. "
                                    "Fine if you corrected it from the screen")
                unsure = [w[1] for w in words[first:last + 1] if w[4] < UNSURE]
                if unsure:
                    warn.append(f"low-confidence word(s) in the quote: {', '.join(unsure)}")
                if clip is None:
                    clip = clip_span(words, segments, first, last, limits, kind)
                if not words[first][3]:
                    warn.append("the captions have no word times, so the sound clip is approximate")
    if clip and clip[1] - clip[0] > CLIP_MAX:
        warn.append(f"the clip is {clip[1] - clip[0]:.0f} s long; a card is easier to review with a shorter quote")
    if a and q and len(plain(a)) >= 4 and plain(a) in plain(q):
        warn.append("the question contains its own answer")
    if wrong:
        raise YtFramesError("; ".join(wrong))
    item = {"id": name, "kind": kind, "segment": segment, "q": q, "a": a, "points": [p.strip() for p in points],
            "t": round(t, 2), "clip": clip, "quote": quote, "source": source, "image": image,
            "tags": [re.sub(r"\s+", "-", x.strip()) for x in tags if x.strip()]}
    return item, warn


# --------------------------------------------------------------------------- log

def attempts(study: dict, name: str) -> list:
    """The graded first tries. A second try after a hint is logged but decides nothing: with
    the hint still fresh it says little about what will be remembered."""
    return [e for e in study["log"] if e["id"] == name and not e.get("retry")]


def repaired(study: dict, name: str) -> bool:
    """Whether the last miss was put right after a hint."""
    last = [e for e in study["log"] if e["id"] == name][-1:]
    return bool(last and last[0].get("retry") and last[0]["score"] >= 2)


def standing(study: dict, name: str) -> dict:
    """How a question stands: tries, last score, whether it was ever missed, when it is due."""
    tries = attempts(study, name)
    if not tries:
        return {"tries": 0, "last": None, "missed": False, "due": None}
    run = 0
    for e in reversed(tries):
        if e["score"] < 2:
            break
        run += 1
    days = SPACING[tries[-1]["score"]] * 2 ** max(0, run - 1)
    return {"tries": len(tries), "last": tries[-1]["score"], "missed": any(e["score"] < 2 for e in tries),
            "due": _dt.datetime.fromisoformat(tries[-1]["at"]) + _dt.timedelta(days=days)}


def queue(study: dict, segment=None, at=None) -> tuple:
    """(questions to ask now, missed ones asked just now). The first list is in the best
    order: missed ones once two others came between, then new ones in the video's order,
    then older ones that are due."""
    at = at or now()
    recent = [e["id"] for e in study["log"] if not e.get("retry")][-2:]
    again, new, due, just = [], [], [], []
    for item in sorted(study["items"], key=lambda i: (i["segment"], i["t"])):
        if segment is not None and item["segment"] != segment:
            continue
        s = standing(study, item["id"])
        if not s["tries"]:
            new.append(item)
        elif s["last"] < 2:
            (just if item["id"] in recent else again).append(item)
        elif s["due"] <= at:
            due.append(item)
    return again + new + due, just


def video_link(study: dict, t: float) -> str:
    """A link that opens the video at t; only for YouTube, whose URL form is known."""
    v = study["video"]
    if v.get("kind") == "youtube" and re.fullmatch(r"[A-Za-z0-9_-]{6,20}", v.get("id") or ""):
        return f"https://www.youtube.com/watch?v={v['id']}&t={int(t)}s"
    return ""


def item_lines(study: dict, item: dict) -> list:
    s = standing(study, item["id"])
    past = "new" if not s["tries"] else f"asked {s['tries']}x, last score {s['last']}"
    out = [f"{item['id']}  [{item['kind']}, segment {item['segment']}, {fmt_ts(item['t'])}, source {item['source']}; {past}]",
           f"  Q: {item['q']}", f"  A (do not show before the answer): {item['a']}"]
    out += [f"    - {p}" for p in item["points"]]
    if item["quote"]:
        out.append(f"  quote: {item['quote']}")
    if item["clip"]:
        out.append(f"  to replay: clip DIR {item['clip'][0]:g} {item['clip'][1]:g}")
    link = video_link(study, item["t"])
    if link:
        out.append(f"  link: {link}")
    notes = [e["note"] for e in attempts(study, item["id"]) if e.get("note")]
    if notes:
        out.append(f"  missed before: {notes[-1]}")
    return out


def cmd_add(args) -> int:
    path, bundle = Path(args.study), Path(args.dir)
    manifest = load(bundle)
    src = manifest["source"]
    # a bundle is recognised by its video; the same talk captured twice is the same study
    video = {"id": str(src.get("id") or ""), "kind": src.get("kind"), "title": src.get("title") or src.get("id"),
             "channel": src.get("channel"), "url": src.get("url")}
    if path.exists():
        study = load_study(path)
        if study["video"]["id"] != video["id"]:
            raise YtFramesError(f"{path} belongs to another video ({study['video']['title']!r}); use a new study file")
    else:
        study = {"schema": SCHEMA, "video": video, "items": [], "log": []}
    data = read_json(Path(args.items), "items file")
    raw_items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(raw_items, list) or not raw_items:
        raise YtFramesError('the items file must be a JSON list of questions, or {"items": [...]}')
    segments = _segments(bundle, manifest)
    words = timed_words(segments)
    good, bad, seen = [], 0, set()
    for n, raw in enumerate(raw_items, start=1):
        name = str(raw.get("id") if isinstance(raw, dict) else "") or f"item {n}"
        try:
            item, warn = check_item(raw, manifest, segments, words)
            if name in seen:
                raise YtFramesError("this id is used twice")
            seen.add(name)
        except YtFramesError as exc:
            bad += 1
            print(f"REFUSED {name}: {exc}")
            continue
        good.append(item)
        for w in warn:
            print(f"check   {name}: {w}")
    if bad:
        print(f"nothing was stored: correct the {bad} refused item(s) and run add again")
        return 1
    old = {i["id"]: i for i in study["items"]}
    replaced = 0
    for item in good:
        before = old.get(item["id"])
        # the uid ties a question to its Anki note, so an edited question updates its card
        item["uid"] = before["uid"] if before else uuid.uuid4().hex
        replaced += before is not None
        old[item["id"]] = item
    study["items"] = list(old.values())
    save_study(path, study)
    print(f"{len(good)} item(s) stored in {path}" + (f", {replaced} of them replacing an earlier version" if replaced else "")
          + f"; {len(study['items'])} in all")
    return 0


def cmd_next(args) -> int:
    study = load_study(Path(args.study))
    items, just = queue(study, args.segment)
    if not items and just:
        if args.segment is not None and any(queue(study)):
            elsewhere = [i for i in queue(study)[0] if i["segment"] != args.segment]
            if elsewhere:
                print(f"segment {args.segment} is done for now: {', '.join(i['id'] for i in just)} was missed a moment ago "
                      "and comes back later. Go on with another segment (next without --segment gives the question)")
                return 0
        items, just = just, []                           # nothing else is left to put in between
    if not items:
        waiting = [s["due"] for s in (standing(study, i["id"]) for i in study["items"]) if s["due"]]
        print("nothing to ask now" + (f"; the next question is due {min(waiting):%Y-%m-%d}" if waiting else ""))
        return 0
    print(f"{len(items)} question(s) to ask" + (f" in segment {args.segment}" if args.segment else "")
          + (f"; {len(just)} missed a moment ago will come back later" if just else ""))
    for item in items[:args.count]:
        print("\n".join(item_lines(study, item)))
    return 0


def cmd_grade(args) -> int:
    path = Path(args.study)
    study = load_study(path)
    if args.id not in {i["id"] for i in study["items"]}:
        raise YtFramesError(f"there is no question {args.id!r}")
    entry = {"id": args.id, "score": args.score, "at": now().isoformat(), "note": args.note.strip()}
    if args.retry:
        if not attempts(study, args.id):
            raise YtFramesError(f"{args.id} has no first try yet; grade that without --retry")
        entry["retry"] = True
    study["log"].append(entry)
    save_study(path, study)
    if args.retry:
        print(f"{args.id}: second try stored; the first score still counts, so the question comes back later")
        return 0
    s = standing(study, args.id)
    print(f"{args.id}: score {args.score} stored (try {s['tries']}); "
          + ("ask it again after two other questions" if args.score < 2 else f"due again {s['due']:%Y-%m-%d}"))
    print(f"{sum(map(len, queue(study)))} question(s) still waiting")
    return 0


def cmd_report(args) -> int:
    study = load_study(Path(args.study))
    states = [(i, standing(study, i["id"])) for i in study["items"]]
    asked = [(i, s) for i, s in states if s["tries"]]
    first = [attempts(study, i["id"])[0]["score"] for i, _ in asked]
    print(f"{study['video']['title']}: {len(states)} questions, {len(asked)} asked")
    if asked:
        print(f"right (2 or 3) at the first try: {sum(x >= 2 for x in first)} of {len(asked)}; "
              f"when last asked: {sum(s['last'] >= 2 for _, s in asked)} of {len(asked)}")
        fixed = [i["id"] for i, s in asked if s["last"] < 2 and repaired(study, i["id"])]
        if fixed:
            print(f"put right after a hint, still to be asked again: {', '.join(fixed)}")
    unasked = [i for i, s in states if not s["tries"]]
    if unasked:
        print(f"never asked: {', '.join(i['id'] + ' ' + fmt_ts(i['t']) for i in unasked)}")
    for seg in sorted({i["segment"] for i in study["items"]}):
        rows = [(i, s) for i, s in asked if i["segment"] == seg]
        total = sum(i["segment"] == seg for i in study["items"])
        print(f"  segment {seg}: {sum(s['last'] >= 2 for _, s in rows)} right now, {len(rows)} asked, {total} questions")
    weak = [(i, s) for i, s in asked if s["missed"]]
    if weak:
        print("missed at least once:")
    for i, s in weak:
        notes = [e["note"] for e in attempts(study, i["id"]) if e.get("note")]
        print(f"  {i['id']} {fmt_ts(i['t'])} {' > '.join(str(e['score']) for e in attempts(study, i['id']))}  {i['q']}"
              + (f"  | {notes[-1]}" if notes else ""))
    return 0


# --------------------------------------------------------------------------- cards

CSS = """
.card { font-family: system-ui, "Apple SD Gothic Neo", "Noto Sans KR", sans-serif; font-size: 20px;
  line-height: 1.55; color: #1d2430; background: #fff; text-align: left; max-width: 720px; margin: 0 auto; padding: 16px;
  word-break: keep-all; overflow-wrap: anywhere; }
.q { font-size: 22px; font-weight: 600; }
.a { margin: 14px 0; }
ul { padding-left: 1.2em; margin: 8px 0; }
img { max-width: 100%; height: auto; border-radius: 6px; margin: 12px 0; }
.quote { border-left: 3px solid #b9c2cf; padding-left: 12px; color: #465061; }
.mine { background: #fff3d6; color: #4a3500; border-radius: 6px; padding: 8px 12px; margin: 12px 0; }
.src { font-size: 15px; color: #5b6675; margin-top: 14px; }
.nightMode.card, .night_mode .card { color: #e6e9ee; background: #1f2329; }
.nightMode .quote, .night_mode .quote, .nightMode .src, .night_mode .src { color: #aab4c2; }
.nightMode .mine, .night_mode .mine { background: #4a3a12; color: #ffe9b0; }
"""
FRONT = """<div class="q">{{Question}}</div>{{FrontImage}}{{FrontAudio}}"""
BACK = """{{FrontSide}}<hr id="answer"><div class="a">{{Answer}}</div>{{Points}}
{{#Mistake}}<div class="mine">{{Mistake}}</div>{{/Mistake}}
{{BackImage}}{{#Quote}}<div class="quote">{{Quote}}</div>{{/Quote}}{{BackAudio}}
<div class="src">{{Source}}</div>"""
FIELDS = ["Id", "Question", "Answer", "Points", "Mistake", "Quote", "FrontImage", "BackImage", "FrontAudio",
          "BackAudio", "Source"]
LABELS = {
    "ko": {"mistake": "전에 놓친 점", "added": "영상에 없는 보충 내용", "at": "영상"},
    "en": {"mistake": "Missed before", "added": "Added: not from the video", "at": "Video"},
}


def safe(text: str) -> str:
    """Text as Anki shows it, never as markup: [sound:...] and [latex] are commands to Anki.
    \\( ... \\) stays usable for formulas."""
    return (html.escape(text).replace("[", "&#91;").replace("{{", "&#123;&#123;").replace("\n", "<br>"))


def cut_audio(sound: Path, begin: float, end: float, out: Path) -> bool:
    """MP3, because every Anki app plays it."""
    cmd = [shutil.which("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
           "-f", "ogg" if sound.suffix == ".opus" else "mov", "-protocol_whitelist", "file",
           "-ss", f"{max(0.0, begin):.3f}", "-i", str(sound), "-map", "0:a:0", "-vn", "-t", f"{end - begin:.3f}",
           "-map_metadata", "-1", "-ac", "1", "-ar", "24000", "-c:a", "libmp3lame", "-b:a", "48k", str(out)]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    return proc.returncode == 0 and out.is_file() and out.stat().st_size > 0


def cmd_cards(args) -> int:
    try:
        import genanki
    except ImportError:
        raise YtFramesError("the genanki package is needed: pip install genanki") from None
    study, bundle = load_study(Path(args.study)), Path(args.dir)
    manifest = load(bundle)
    if str(manifest["source"].get("id") or "") != study["video"]["id"]:
        raise YtFramesError("this bundle is not the video of the study file")
    items = sorted(study["items"], key=lambda i: (i["segment"], i["t"]))
    if args.weak:
        items = [i for i in items if standing(study, i["id"])["missed"]]
    if args.asked:
        items = [i for i in items if standing(study, i["id"])["tries"]]
    if not items:
        raise YtFramesError("no questions to export" + (": none was missed so far" if args.weak else
                                                        ": none was asked so far" if args.asked else ""))
    label = LABELS[args.lang]
    entry = manifest.get("audio") or {}
    sound = bundle / entry["file"] if entry.get("available") and entry.get("file") in AUDIO_NAMES else None
    why_silent = "" if sound else "the bundle has no sound"
    if sound and not (sound.is_file() and _is_audio(sound)):
        sound, why_silent = None, "the sound file is missing or damaged"
    if sound and not shutil.which("ffmpeg"):
        sound, why_silent = None, "ffmpeg was not found"
    title = args.deck or str(study["video"]["title"])
    deck_id = int(hashlib.sha256(("deck:" + study["video"]["id"]).encode()).hexdigest()[:8], 16) | 1 << 30
    deck = genanki.Deck(deck_id, title.replace("::", " - "))
    model = genanki.Model(MODEL_ID, "video-frames card", fields=[{"name": f} for f in FIELDS],
                          templates=[{"name": "Card", "qfmt": FRONT, "afmt": BACK}], css=CSS)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="vf_cards_") as tmp:
        media, mute = [], []
        for item in items:
            stem = f"vf_{item['uid'][:16]}"
            picture = audio = ""
            if item["image"] != "none":
                shot = Path(tmp) / f"{stem}.jpg"
                if (item["image"] == "board" and board_shot(bundle, manifest, item["t"], shot)) \
                        or screen_at(bundle, manifest, item["t"], shot):
                    media.append(str(shot))
                    picture = f'<img src="{shot.name}">'
            if item["clip"] and sound:
                cut = Path(tmp) / f"{stem}.mp3"
                base = float(entry["start"])
                if cut_audio(sound, item["clip"][0] - base, item["clip"][1] - base, cut):
                    media.append(str(cut))
                    audio = f"[sound:{cut.name}]"
            if item["clip"] and not audio:
                mute.append(item["id"])
            if item["kind"] == "listen" and not audio:
                raise YtFramesError(f"{item['id']} is a listening card but its sound could not be cut"
                                    + (f" ({why_silent})" if why_silent else ""))
            notes = [e["note"] for e in attempts(study, item["id"]) if e.get("note") and e["score"] < 3]
            when = fmt_ts(item["t"])
            link = video_link(study, item["t"])
            where = f'{label["at"]} ' + (f'<a href="{html.escape(link)}">{when}</a>' if link else when)
            if item["source"] == "added":
                where += f" · {label['added']}"
            tags = ["video-frames", f"segment-{item['segment']}"] + item["tags"]
            if standing(study, item["id"])["missed"]:
                tags.append("weak")
            listen = item["kind"] == "listen"
            deck.add_note(genanki.Note(model=model, guid=item["uid"], tags=[re.sub(r"\s+", "-", x) for x in tags], fields=[
                item["id"], safe(item["q"]), safe(item["a"]),
                "<ul>" + "".join(f"<li>{safe(p)}</li>" for p in item["points"]) + "</ul>" if item["points"] else "",
                f"{label['mistake']}: {safe(notes[-1])}" if notes else "", safe(item["quote"]),
                picture if item["image"] == "front" else "", picture if item["image"] in ("back", "board") else "",
                audio if listen else "", "" if listen else audio, where]))
        package = genanki.Package(deck)
        package.media_files = media
        package.write_to_file(str(out))
    pictures = sum(m.endswith(".jpg") for m in media)
    print(f"{out}  ({len(items)} cards, {pictures} pictures, {len(media) - pictures} sound clips, "
          f"{out.stat().st_size / 1048576:.1f} MB)")
    unasked = [i["id"] for i in items if not standing(study, i["id"])["tries"]]
    if unasked and len(unasked) < len(items):
        print(f"note: {len(unasked)} card(s) were never asked in the session ({', '.join(unasked[:10])}): tell the user, "
              "or export with --asked")
    if mute:
        print(f"note: no sound on {', '.join(mute[:10])}" + (f" ({why_silent})" if why_silent else ""))
    print("importing it again after a change updates the same cards; frames and sound belong to the video's owner, "
          "so the deck is for the learner's own study")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="vf_study", description="Questions, answers log and Anki cards for a video-frames bundle.")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", help="check questions against the bundle and store them")
    a.add_argument("study")
    a.add_argument("dir")
    a.add_argument("items")
    a.set_defaults(func=cmd_add)
    a = sub.add_parser("next", help="the question(s) to ask now")
    a.add_argument("study")
    a.add_argument("--count", type=int, default=1)
    a.add_argument("--segment", type=int, default=None)
    a.set_defaults(func=cmd_next)
    a = sub.add_parser("grade", help="store one graded answer")
    a.add_argument("study")
    a.add_argument("id")
    a.add_argument("score", type=int, choices=[0, 1, 2, 3],
                   help="0 no idea, 1 core missing or wrong, 2 right with gaps, 3 complete")
    a.add_argument("--note", default="", help="what was missing or wrong, in the learner's language; shown on the card")
    a.add_argument("--retry", action="store_true", help="a second try after a hint: kept in the log, does not change the score")
    a.set_defaults(func=cmd_grade)
    a = sub.add_parser("report", help="how the learner stands")
    a.add_argument("study")
    a.set_defaults(func=cmd_report)
    a = sub.add_parser("cards", help="write an Anki deck with pictures and sound")
    a.add_argument("study")
    a.add_argument("dir")
    a.add_argument("-o", "--out", required=True)
    a.add_argument("--asked", action="store_true", help="only questions that were asked, e.g. when the session stopped early")
    a.add_argument("--weak", action="store_true", help="only questions missed at least once")
    a.add_argument("--deck", default=None, help="deck name (default: the video's title, which can be a mere file name)")
    a.add_argument("--lang", choices=sorted(LABELS), default="ko", help="language of the card's own labels")
    a.set_defaults(func=cmd_cards)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except YtFramesError as exc:
        print(f"vf_study: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
