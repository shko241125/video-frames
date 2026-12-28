#!/usr/bin/env python3
"""vf_library - one searchable file of everything the videos so far said and showed.

    vf_library.py add LIB.json DIR [--notes NOTES.json] [--ocr eng+kor] [--study STUDY.json] [--title T]
    vf_library.py list LIB.json
    vf_library.py find LIB.json "words" ["the same thing in other words" ...] [--video ID | --except ID] [--max 8]
    vf_library.py concepts LIB.json ["name"]
    vf_library.py new LIB.json ID
    vf_library.py remove LIB.json ID

LIB.json is the user's own file. It keeps, for each video, the words with their times (and
who said them), the text read from the screen, the concepts you noted with the evidence
for each, and how the learner did on questions about them. It holds no pictures and no
sound: to look at a moment again, open that video's bundle or its link.

find looks for words, not for meaning: give it several wordings, in every language the
videos use. new lists which concepts of one video other videos explained before.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import difflib
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ytframes import YtFramesError, fmt_ts, parse_ts  # noqa: E402
from vf_bundle import _segments, load, read_speakers, said_in_korean, speaker_label  # noqa: E402
from vf_study import find_quote, load_study, read_json, save_study, standing, timed_words, turns_meaning  # noqa: E402

SCHEMA = "video-library/1"
MAX_LIBRARY = 200 * 1024 * 1024
PASSAGE = 25.0                   # seconds of speech searched as one piece, so that a sentence cut in two is found
OCR_SURE = 60                    # tesseract's confidence, 0-100, below which a word is dropped
ORIGIN = {"said": "said", "read": "on screen", "ocr": "on screen, read by machine", "concept": "your note",
          "asked": "a question the user answered"}
_STOP = set("the a an and or of to in on for is are was were be it its that this these those we you i he she they so but "
            "with as at by from have has had do does did not no if then what which who when how why can will about "
            "what's one up get got make made really much many like thing things very just more most some any all out into than "
            "also there here now 그 이 저 것 수 등 및 또는 그리고 무엇 어떻게 왜 대한 대해 하는 있는 이란".split())
_PARTICLE = re.compile(r"(?<=[가-힣]{2})(?:으로|에서|에게|까지|부터|이란|처럼|보다|은|는|이|가|을|를|의|에|로|와|과|도|만|란)$")


# ------------------------------------------------------------------------ file

def load_library(path: Path, new: bool = False) -> dict:
    if not path.exists() and new:
        return {"schema": SCHEMA, "videos": {}}
    if path.exists() and path.stat().st_size > MAX_LIBRARY:
        raise YtFramesError(f"{path} is too large to be a library")
    lib = read_json(path, "library")
    if not isinstance(lib, dict) or lib.get("schema") != SCHEMA or not isinstance(lib.get("videos"), dict):
        raise YtFramesError(f"{path} is not a library made by this tool")
    try:
        for v in lib["videos"].values():
            v["title"], v["id"], v["kind"], v["added"]  # noqa: B018
            v["said"] = [[float(t), None if who is None else str(who), str(x)] for t, who, x in v["said"]]
            v["screen"] = [[float(t), str(how), str(x)] for t, how, x in v["screen"]]
            for c in v["concepts"]:
                c["t"] = float(c["t"])
                c["name"], c["what"], [str(a) for a in c["aliases"]]  # noqa: B018
            v["study"] = [[float(t), str(q), int(s), int(n)] for t, q, s, n in v["study"]]
    except (KeyError, TypeError, ValueError):
        raise YtFramesError(f"{path} is damaged; use an earlier copy") from None
    return lib


def video_key(src: dict, smp: dict) -> str:
    """The video's own id, with the part when only a part was captured."""
    name = str(src.get("id") or "video")
    if src.get("kind") != "youtube":
        name = f"{re.sub(r'[^0-9A-Za-z가-힣_-]+', '-', name)[:40]}-{int(src.get('duration') or smp['end'])}s"
    whole = not smp["start"] and (not src.get("duration") or smp["end"] >= src["duration"] - 2)
    return name if whole else f"{name}@{int(smp['start'])}-{int(smp['end'])}"


def link(video: dict, t: float) -> str:
    if video["kind"] == "youtube" and re.fullmatch(r"[A-Za-z0-9_-]{6,20}", str(video["id"])):
        return f"  https://www.youtube.com/watch?v={video['id']}&t={int(t)}s"
    return ""


def pick(lib: dict, name: str) -> str:
    if name in lib["videos"]:
        return name
    hits = [k for k, v in lib["videos"].items() if k.startswith(name) or name.casefold() in str(v["title"]).casefold()]
    if len(hits) != 1:
        raise YtFramesError(f"{'no video' if not hits else 'more than one video'} matches {name!r}; see `list`")
    return hits[0]


# ------------------------------------------------------------- text and matching

def norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("(?)", "").casefold()
    return re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", re.sub(r"(?<=\d) ,(?=\d{3})", ",", text))   # 3,000 is one number


def tight(text: str) -> str:
    return re.sub(r"[\W_]+", "", norm(text))


def is_korean(text: str) -> bool:
    return bool(re.search(r"[가-힣]", text))


def letters_of(word: str) -> str:
    """Korean syllables taken apart, so that one wrong letter is one difference."""
    return unicodedata.normalize("NFD", word)


def terms_of(wording: str) -> list:
    out = []
    for w in re.findall(r"\w+", norm(wording)):
        base = _PARTICLE.sub("", w) if is_korean(w) else w
        if w not in _STOP and base not in _STOP and (len(base) > 1 or not base.isascii() or base.isdigit()):
            out.append(base)
    # one syllable ("약", "별") is part of too many other words to be told apart when there is more to go by
    out = [w for w in out if len(w) > 1 or w.isdigit()] or out
    return list(dict.fromkeys(out)) or re.findall(r"\w+", norm(wording))


def matcher(term: str):
    """A test for one term: Korean words carry endings, English ones -s, -ed or -ing."""
    if is_korean(term):
        return re.compile(re.escape(term))
    if len(term) >= 5 and term.isalpha():
        stem = re.sub(r"(?:ies|ing|ed|es|s|e|y)$", "", term)
        if len(stem) >= 4:
            return re.compile(rf"\b{re.escape(stem)}(?:s|es|ed|e|ing|ings|er|ers|y|ies|ied|ion|ions|or|ors)?\b")
    return re.compile(rf"\b{re.escape(term)}s?\b")


def pieces(lib: dict, only=None, but=None) -> list:
    """Everything searchable: {video, t, how, text, who, low (normalised)}."""
    out = []
    for key, v in lib["videos"].items():
        if (only and key != only) or key == but:
            continue
        said = v["said"]
        for i, (t, _, _) in enumerate(said):
            group = [x for x in said[i:i + 12] if x[0] <= t + PASSAGE]
            out.append({"video": key, "t": t, "how": "said", "rows": group, "text": " ".join(x[2] for x in group)})
        out += [{"video": key, "t": t, "how": how, "text": text} for t, how, text in v["screen"]]
        out += [{"video": key, "t": c["t"], "how": "concept", "text": f"{c['name']}: {c['what']}",
                 "more": " ".join(c["aliases"])} for c in v["concepts"]]
        out += [{"video": key, "t": t, "how": "asked", "text": q} for t, q, _, _ in v["study"]]
    for p in out:
        p["low"] = norm(p["text"] + " " + p.get("more", ""))
    return out


def other_script(term: str, vocabulary: dict, sure: bool = False) -> list:
    """The same word written in the other script: Feature and its Korean spelling."""
    return sorted(w for w in vocabulary if is_korean(w) != is_korean(term)
                  and said_in_korean(*((w, term) if is_korean(w) else (term, w)), sure=sure))[:5]


def alike(term: str, vocabulary: dict) -> list:
    """Words of the library spelled nearly like a term that is nowhere in it."""
    other = other_script(term, vocabulary)
    if other or len(letters_of(term)) < 5:
        return other
    size = len(letters_of(term))
    same = [w for w in vocabulary if is_korean(w) == is_korean(term) and abs(len(letters_of(w)) - size) <= 3]
    close = difflib.get_close_matches(letters_of(term), {letters_of(w): 1 for w in same}, n=3, cutoff=0.8)
    like = [difflib.SequenceMatcher(None, letters_of(term), w).ratio() for w in close]
    return [unicodedata.normalize("NFC", w) for w, x in zip(close, like) if x >= max(like) - 0.03]


def search(found: list, wordings: list) -> tuple:
    """(hits by falling score, {term: spellings tried instead}, {term: its spellings in the other script}). A piece is as good as the
    wording that fits it best: the share of that wording's terms in it, rare terms counting more."""
    vocabulary = {_PARTICLE.sub("", w) if is_korean(w) else w: 1 for p in found for w in re.findall(r"\w+", p["low"])}
    instead, both, hits = {}, {}, {}                     # instead: {term: []} when nothing is even close
    for wording in wordings:
        weights, tests, lost = [], [], 0
        for term in terms_of(wording):
            test = matcher(term)
            where = {i for i, p in enumerate(found) if test.search(p["low"])}
            factor = 1.0
            if not where:
                close = instead[term] = alike(term, vocabulary)
                if close:
                    where = {i for i, p in enumerate(found) if any(re.search(re.escape(c), p["low"]) for c in close)}
                    factor = 0.7
            else:
                both[term] = other_script(term, vocabulary, sure=True)
                for w in both[term]:
                    where |= {i for i, p in enumerate(found) if w in p["low"]}
            if where:
                weights.append(math.log(1 + len(found) / (1 + len(where))))
                tests.append((where, factor))
            else:
                lost += 1
        total = sum(weights)
        if not total:
            continue
        part = (len(tests) / (len(tests) + lost)) ** 0.5  # a wording with unknown words is a weaker one
        run = tight(wording)
        for i in set().union(*(w for w, _ in tests)):
            share = sum(weight * f for weight, (where, f) in zip(weights, tests) if i in where) / total
            score = share ** 2 * part * (1.0 if len(tests) > 1 else 0.8)
            if len(run) >= 4 and run in re.sub(r"[\W_]+", "", found[i]["low"]):
                score += 0.5                             # the very phrase, also when spaced differently
            hits[i] = max(hits.get(i, 0.0), score)
        if len(run) >= 4 and is_korean(run):
            for i, p in enumerate(found):
                if i not in hits and run in re.sub(r"[\W_]+", "", p["low"]):
                    hits[i] = 1.0
    every = [matcher(t) for w in wordings for t in terms_of(w)] + [re.compile(re.escape(x)) for v in both.values() for x in v]
    ranked = [(score + (0.2 if found[i]["how"] == "concept" else 0.0)
               + 0.03 * min(5, sum(len(m.findall(found[i]["low"])) for m in every)), i)
              for i, score in hits.items() if score >= max(0.25, 0.4 * max(hits.values()))]
    return sorted(ranked, key=lambda h: (-h[0], h[1])), instead, both


# ------------------------------------------------------------------------- add

def read_screens(bundle: Path, manifest: dict, langs: str) -> list:
    """[[t, 'ocr', text]] for each line that a kept frame shows and the six before it did not."""
    from PIL import Image
    exe = shutil.which("tesseract")
    if not exe:
        raise YtFramesError("--ocr needs tesseract (apt-get install tesseract-ocr tesseract-ocr-kor). In your own sandbox "
                            "you may install it; on the user's computer ask first, or leave --ocr out")
    if not re.fullmatch(r"[a-z_]{3,12}(?:\+[a-z_]{3,12})*", langs, re.I):
        raise YtFramesError(f"--ocr wants tesseract language codes such as eng+kor, not {langs!r}")
    have = subprocess.run([exe, "--list-langs"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
    lacking = [x for x in langs.split("+") if x not in have.stdout.decode("utf-8", "replace").split()]
    if lacking:
        raise YtFramesError(f"tesseract has no data for {', '.join(lacking)} (apt-get install tesseract-ocr-{lacking[0]})")

    def one(fr):
        with Image.open(bundle / fr["file"]) as im:
            gray = im.convert("L")
            if gray.height < 1000:
                gray = gray.resize((gray.width * 2, gray.height * 2), Image.LANCZOS)
            data = io.BytesIO()
            gray.save(data, "PNG")
        proc = subprocess.run([exe, "-", "-", "-l", langs, "--psm", "11", "tsv"], input=data.getvalue(),
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False,
                              env={**os.environ, "OMP_THREAD_LIMIT": "1"})
        lines = {}
        for row in proc.stdout.decode("utf-8", "replace").splitlines()[1:]:
            c = row.split("\t")
            if len(c) == 12 and c[11].strip() and float(c[10]) >= OCR_SURE:
                lines.setdefault(tuple(c[1:5]), []).append(c[11].strip())
        texts = [" ".join(x) for x in lines.values()]
        return [x for x in texts if len(re.sub(r"[\W\d_]", "", x)) >= 3]

    frames = [f for f in manifest["frames"] if f.get("file") and (bundle / f["file"]).is_file()]
    with ThreadPoolExecutor(max(1, os.cpu_count() or 1)) as pool:
        read = list(pool.map(one, frames))
    out, shown = [], []                                  # shown: the lines of the last few frames
    for fr, lines in zip(frames, read):
        keys = [tight(x) for x in lines]
        before = [k for x in shown[-6:] for k in x]
        for line, key in zip(lines, keys):
            if key and key not in before and not difflib.get_close_matches(key, before, n=1, cutoff=0.85):
                out.append([fr["t"], "ocr", line])
        shown.append(keys)
    return out


def check_notes(notes, manifest: dict, segments: list) -> tuple:
    """(clean notes, problems, warnings). A concept needs evidence, like a study question."""
    wrong, warn = [], []
    if not isinstance(notes, dict) or set(notes) - {"summary", "concepts", "screen"}:
        raise YtFramesError('the notes file must be {"summary": "...", "concepts": [...], "screen": [...]}')
    smp = manifest["sampling"]
    words = timed_words(segments)

    def when(raw, label):
        try:
            t = parse_ts(raw["t"])
        except (KeyError, YtFramesError):
            wrong.append(f"{label}: t is missing or not a time")
            return None
        if not smp["start"] <= t <= smp["end"]:
            wrong.append(f"{label}: {fmt_ts(t)} is outside the capture")
            return None
        return t

    concepts, seen = [], set()
    for n, raw in enumerate(notes.get("concepts") or [], start=1):
        name = " ".join(str(raw.get("name") or "").split()) if isinstance(raw, dict) else ""
        label = f"concept {name or n}"
        if not name or not str(raw.get("what") or "").strip():
            wrong.append(f"{label}: needs a name and what the video says about it")
            continue
        if set(raw) - {"name", "aliases", "what", "t", "quote", "shown"}:
            wrong.append(f"{label}: unknown field(s) {', '.join(sorted(set(raw) - {'name', 'aliases', 'what', 't', 'quote', 'shown'}))}")
        if tight(name) in seen:
            wrong.append(f"{label}: named twice")
        seen.add(tight(name))
        aliases = raw.get("aliases") or []
        if not isinstance(aliases, list) or not all(isinstance(a, str) and a.strip() for a in aliases):
            wrong.append(f"{label}: aliases must be a list of texts")
            aliases = []
        t = when(raw, label)
        quote = str(raw.get("quote") or "").strip()
        if not quote and raw.get("shown") is not True:
            wrong.append(f'{label}: give a quote from the captions, or "shown": true when only the screen shows it')
        if quote and t is not None:
            hit = find_quote(words, quote, t) if words else None
            if hit is None:
                wrong.append(f"{label}: the quote is not in the captions: {quote!r}")
            elif abs(words[hit[0]][0] - t) > 20:
                wrong.append(f"{label}: the quote is said at {fmt_ts(words[hit[0]][0])}, not near {fmt_ts(t)}")
            elif hit[2] < 1:
                heard = " ".join(w[1] for w in words[hit[0]:hit[1] + 1])
                warn.append(f"{label}: {'MEANING: a negation or number differs from' if turns_meaning(quote, heard) else 'the quote differs from'}"
                            f" the captions, which have {heard!r}")
        concepts.append({"name": name, "aliases": [" ".join(a.split()) for a in aliases],
                         "what": " ".join(str(raw["what"]).split()), "t": t, "quote": quote})
    screen = []
    for n, raw in enumerate(notes.get("screen") or [], start=1):
        text = " ".join(str(raw.get("text") or "").split()) if isinstance(raw, dict) else ""
        t = when(raw, f"screen {n}") if text else None
        if not text:
            wrong.append(f"screen {n}: needs t and text")
        elif t is not None:
            screen.append([t, "read", text])
    return {"summary": " ".join(str(notes.get("summary") or "").split()), "concepts": concepts, "screen": screen}, wrong, warn


def cmd_add(args) -> int:
    path, bundle = Path(args.library), Path(args.dir)
    lib = load_library(path, new=True)
    manifest = load(bundle)
    src, tr = manifest["source"], manifest["transcript"]
    key = video_key(src, manifest["sampling"])
    old = lib["videos"].get(key)
    segments = _segments(bundle, manifest)
    notes = {"summary": "", "concepts": [], "screen": []}
    if args.notes:
        notes, wrong, warn = check_notes(read_json(Path(args.notes), "notes file"), manifest, segments)
        for w in warn:
            print(f"check   {w}")
        if wrong:
            for w in wrong:
                print(f"REFUSED {w}")
            print("nothing was stored: correct these and run add again")
            return 1
    who = read_speakers(bundle)
    if who["turns"] and segments:
        from vf_sound import dialogue
        said = [[round(t, 1), speaker_label(who, k), x] for t, k, x in dialogue(segments, who["turns"], longest=160)]
    else:
        said = [[round(s["t"], 1), None, " ".join(s["text"].split())] for s in segments]
    ocr = read_screens(bundle, manifest, args.ocr) if args.ocr and args.ocr != "none" else []
    study = []
    if args.study:
        data = load_study(Path(args.study))
        if data["video"]["id"] != str(src.get("id") or ""):
            raise YtFramesError(f"{args.study} belongs to another video ({data['video']['title']!r})")
        for item in data["items"]:
            s = standing(data, item["id"])
            if s["tries"]:
                study.append([item["t"], f"{item['q']} {item['a']} {' '.join(item['tags'])}", s["last"], s["tries"]])
    kept = []
    if old:                                              # what this call does not bring stays as it was
        if not args.notes and (old["concepts"] or old["summary"]):
            notes = {"summary": old["summary"], "concepts": old["concepts"],
                     "screen": [x for x in old["screen"] if x[1] == "read"]}
            kept.append("notes")
        if not args.ocr and any(x[1] == "ocr" for x in old["screen"]):
            ocr = [x for x in old["screen"] if x[1] == "ocr"]
            kept.append("screen text")
        if not args.study and old["study"]:
            study = old["study"]
            kept.append("answers")
    title = args.title or (old or {}).get("title") or src.get("title") or key
    lib["videos"][key] = {
        "id": str(src.get("id") or ""), "kind": src.get("kind"), "title": str(title), "channel": src.get("channel"),
        "url": src.get("url"), "duration": src.get("duration"), "lang": tr.get("lang"), "words_from": tr.get("kind"),
        "added": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d"), "summary": notes["summary"], "said": said,
        "screen": sorted(ocr + notes["screen"], key=lambda x: x[0]), "concepts": notes["concepts"], "study": study}
    save_study(path, lib)
    print(f"{'replaced' if old else 'added'} {key}: {title!r}")
    print(f"  {len(said)} lines said, {len(ocr) + len(notes['screen'])} on screen, {len(notes['concepts'])} concepts, "
          f"{len(study)} answered questions" + (f"; kept from before: {', '.join(kept)}" if kept else ""))
    if not said:
        print("  nothing was said in this bundle's captions; transcribe it first if it has sound")
    print(f"{path}: {len(lib['videos'])} video(s), {path.stat().st_size / 1024:.0f} KB")
    return 0


# --------------------------------------------------------------------- reading

def cmd_list(args) -> int:
    lib = load_library(Path(args.library))
    for key, v in lib["videos"].items():
        length = fmt_ts(v["duration"]) if v.get("duration") else "?"
        print(f"{key}  {v['title']}  ({length}, {v.get('channel') or 'no channel'}, added {v['added']})")
        print(f"    {len(v['said'])} lines ({v.get('words_from') or 'no captions'}, {v.get('lang') or '?'}), {len(v['screen'])} on screen, "
              f"{len(v['concepts'])} concepts, {len(v['study'])} answered questions")
        if v.get("summary"):
            print(f"    {v['summary']}")
    print(f"{len(lib['videos'])} video(s)")
    return 0


def cmd_find(args) -> int:
    lib = load_library(Path(args.library))
    only = pick(lib, args.video) if args.video else None
    but = pick(lib, args.leave) if args.leave else None
    found = pieces(lib, only, but)
    if not any(terms_of(w) for w in args.words):
        raise YtFramesError("give at least one word to look for")
    ranked, instead, both = search(found, args.words)
    for term, close in instead.items():
        print(f"{term!r} is nowhere in {'this video' if only else 'the videos searched' if but else 'the library'}" + (f"; looked for {', '.join(repr(c) for c in close)} instead" if close else ""))
    tests = [matcher(t) for w in args.words for t in terms_of(w)]
    tests += [re.compile(re.escape(c)) for close in [*instead.values(), *both.values()] for c in close]
    if any(both.values()):
        print("also looked for " + "; ".join(f"{', '.join(v)} ({k})" for k, v in both.items() if v))
    chosen, used = {}, set()
    for _, i in ranked:
        p = found[i]
        rows = p.get("rows") or [[p["t"], None, p["text"]]]
        rows = [r for r in rows if any(x.search(norm(r[2])) for x in tests)] or rows[:1]
        rows = [r for r in rows if (p["video"], r[0], r[2]) not in used]    # passages overlap: a line is shown once
        if rows:
            used |= {(p["video"], r[0], r[2]) for r in rows}
            chosen.setdefault(p["video"], []).append((p["how"], rows))
    if not chosen:
        print("nothing found. Try other wordings, the other language, or a neighbouring word")
        return 0
    print(f"{sum(len(x) for x in chosen.values())} place(s) in {len(chosen)} of "
          f"{1 if only else len(lib['videos']) - bool(but)} video(s), best first")
    for key, hits in chosen.items():
        v = lib["videos"][key]
        print(f"\n{v['title']}  [{key}]" + (f"  {len(hits)} places, the best {args.max}; --max shows more" if len(hits) > args.max else ""))
        for how, rows in hits[:args.max]:
            for n, r in enumerate(rows):
                text = (f"{r[1]}: " if r[1] else "") + r[2]
                print(f"  {'  ' if n else ''}{fmt_ts(r[0])}  [{ORIGIN[how]}] {text[:300]}{'' if n else link(v, r[0])}")
        rest = sorted({fmt_ts(r[0]) for _, rows in hits[args.max:] for r in rows}, key=lambda x: [int(y) for y in x.rjust(8, '0').split(':')])
        if rest:
            print(f"  also at {', '.join(rest[:20])}" + (" ..." if len(rest) > 20 else ""))
    return 0


def keys_of(concept: dict) -> set:
    return {tight(x) for x in [concept["name"], *concept["aliases"]] if tight(x)}


def learned(video: dict, concept: dict) -> str:
    """How the learner did on questions about a concept: by its name, or asked at that very place."""
    names = [k for k in keys_of(concept) if len(k) >= 2]
    named = [s for _, q, s, _ in video["study"] if any(k in tight(q) for k in names)]
    scores = named or [s for t, _, s, _ in video["study"] if abs(t - concept["t"]) <= 15]
    if not scores:
        return "never asked about it"
    return f"last answers: {', '.join(str(s) for s in scores)} of 3" + ("  -> weak" if min(scores) < 2 else "  -> known")


def cmd_concepts(args) -> int:
    lib = load_library(Path(args.library))
    if not args.name:
        groups = []
        for key, v in lib["videos"].items():
            for c in v["concepts"]:
                same = next((g for g in groups if g["keys"] & keys_of(c)), None)
                if same is None:
                    same = {"keys": set(), "name": c["name"], "in": []}
                    groups.append(same)
                same["keys"] |= keys_of(c)
                same["in"].append(f"{v['title'][:40]} {fmt_ts(c['t'])}")
        for g in sorted(groups, key=lambda g: (-len(g["in"]), g["name"].casefold())):
            print(f"{g['name']}  ({len(g['in'])})  " + " | ".join(g["in"]))
        print(f"{len(groups)} concept(s)")
        return 0
    want = tight(args.name)
    exact = [(k, c) for k, v in lib["videos"].items() for c in v["concepts"] if want in keys_of(c)]
    names = set().union(*(keys_of(c) for _, c in exact)) if exact else {want}
    exact = [(k, c) for k, v in lib["videos"].items() for c in v["concepts"] if names & keys_of(c)]
    if not exact:
        near = sorted({c["name"] for v in lib["videos"].values() for c in v["concepts"]
                       if any(want in k or k in want or difflib.SequenceMatcher(None, want, k).ratio() >= 0.75
                              for k in keys_of(c))})
        print(f"no concept is called {args.name!r}" + (f"; close: {', '.join(near)}" if near else "; try find"))
        return 0
    for key, c in exact:
        v = lib["videos"][key]
        print(f"{c['name']}  in {v['title']}  [{key}]  {fmt_ts(c['t'])}{link(v, c['t'])}")
        if c["aliases"]:
            print(f"    also called: {', '.join(c['aliases'])}")
        print(f"    {c['what']}")
        if c.get("quote"):
            print(f"    \"{c['quote']}\"")
        print(f"    {learned(v, c)}")
    return 0


def cmd_new(args) -> int:
    lib = load_library(Path(args.library))
    key = pick(lib, args.video)
    mine = lib["videos"][key]
    if not mine["concepts"]:
        raise YtFramesError(f"{key} has no concepts yet: note them and run add with --notes")
    others = {k: v for k, v in lib["videos"].items() if k != key and v["id"] != mine["id"]}
    if not others:
        raise YtFramesError("the library holds no other video to compare with")
    pool = [(k, c) for k, v in others.items() for c in v["concepts"]]
    before, named, fresh = [], [], []
    for c in sorted(mine["concepts"], key=lambda c: c["t"]):
        keys = keys_of(c)
        same = [(k, o) for k, o in pool if keys & keys_of(o)]
        if same:
            before.append((c, same))
            continue
        # a short name inside other words means nothing, so it has to be a word of its own
        tests = [re.compile(rf"(?<!\w){re.escape(norm(n))}" + ("" if is_korean(n) else r"s?(?!\w)"))
                 for n in [c["name"], *c["aliases"]]]
        spots = [(k, t) for k, v in others.items()
                 for t, x in [(t, x) for t, _, x in v["said"]] + [(t, x) for t, _, x in v["screen"]]
                 if any(p.search(norm(x)) for p in tests)
                 or any(len(q) >= 6 and q in tight(x) for q in keys)]
        close = sorted({o["name"] for _, o in pool for a in keys for b in keys_of(o)
                        if min(len(a), len(b)) >= 3 and (a in b or b in a or
                                                         difflib.SequenceMatcher(None, a, b).ratio() >= 0.8)})
        (named if spots else fresh).append((c, spots, close))
    print(f"{mine['title']}  [{key}]: {len(mine['concepts'])} concepts against {len(others)} other video(s)")
    bare = [v["title"] for v in others.values() if not v["concepts"]]
    if bare:
        print(f"{len(bare)} of these have no concepts noted, so only their words were compared: {', '.join(bare)}")
    print(f"\nNEW  {len(fresh)}: the name is nowhere else in the library")
    for c, _, close in fresh:
        print(f"  {fmt_ts(c['t'])}  {c['name']}: {c['what']}" + (f"\n        perhaps the same as: {', '.join(close)}" if close else ""))
    print(f"\nONLY MENTIONED  {len(named)}: the name was said or shown elsewhere, not noted as explained")
    for c, spots, close in named:
        at = "; ".join(f"{lib['videos'][k]['title'][:40]} {fmt_ts(t)}" for k, t in spots[:3])
        print(f"  {fmt_ts(c['t'])}  {c['name']}: {c['what']}\n        {len(spots)}x: {at}"
              + (f"\n        perhaps the same as: {', '.join(close)}" if close else ""))
    print(f"\nEXPLAINED BEFORE  {len(before)}")
    for c, same in before:
        print(f"  {fmt_ts(c['t'])}  {c['name']}: {c['what']}")
        for k, o in same:
            print(f"        {lib['videos'][k]['title'][:60]} {fmt_ts(o['t'])}: {o['what']}  ({learned(lib['videos'][k], o)})"
                  f"{link(lib['videos'][k], o['t'])}")
    print("\nnames decide here, not meaning: check NEW for things that were explained before under another name")
    return 0


def cmd_remove(args) -> int:
    path = Path(args.library)
    lib = load_library(path)
    if args.video not in lib["videos"]:
        raise YtFramesError(f"no video has the id {args.video!r}; give it in full, as `list` prints it")
    title = lib["videos"].pop(args.video)["title"]
    save_study(path, lib)
    print(f"removed {args.video}: {title!r}; {len(lib['videos'])} video(s) left")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="vf_library", description="One searchable file of the videos so far.")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", help="put a bundle's words, screen text and your notes into the library")
    a.add_argument("library")
    a.add_argument("dir")
    a.add_argument("--notes", help="JSON with summary, concepts and screen text")
    a.add_argument("--ocr", metavar="LANGS", help="read the kept frames with tesseract, e.g. eng or eng+kor; none drops what was read")
    a.add_argument("--study", help="the video's study file: takes over how the learner did")
    a.add_argument("--title", help="a better title than the bundle's")
    a.set_defaults(func=cmd_add)
    a = sub.add_parser("list", help="the videos in the library")
    a.add_argument("library")
    a.set_defaults(func=cmd_list)
    a = sub.add_parser("find", help="search all videos; several wordings are alternatives")
    a.add_argument("library")
    a.add_argument("words", nargs="+")
    a.add_argument("--video", help="only this one")
    a.add_argument("--except", dest="leave", metavar="ID", help="all but this one")
    a.add_argument("--max", type=int, default=5, help="places per video (default 5)")
    a.set_defaults(func=cmd_find)
    a = sub.add_parser("concepts", help="all concepts, or every explanation of one")
    a.add_argument("library")
    a.add_argument("name", nargs="?")
    a.set_defaults(func=cmd_concepts)
    a = sub.add_parser("new", help="what a video explains that the others did not")
    a.add_argument("library")
    a.add_argument("video")
    a.set_defaults(func=cmd_new)
    a = sub.add_parser("remove", help="take a video out")
    a.add_argument("library")
    a.add_argument("video")
    a.set_defaults(func=cmd_remove)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if getattr(args, "max", 1) < 1:
            raise YtFramesError("--max must be at least 1")
        return args.func(args)
    except YtFramesError as exc:
        print(f"vf_library: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
