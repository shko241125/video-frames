"""Score a transcription against a hand-made answer key, by characters.
key: lines "M:SS.s|text", in time order; "#skip" as text leaves out the time until the next line.
usage: python3 score.py KEY[,KEY2] transcript.json [--diff] [--loose] [--names FILE]
--loose does not count the same thing written another way: 세 가지 / 3가지, 1만 2천 / 12,000, 되어 / 돼, [음악].
--names: lines "form=other form", names that may be written either way (옵스큐라=obscura)."""
import argparse, difflib, json, re, unicodedata

ap = argparse.ArgumentParser()
ap.add_argument("key"); ap.add_argument("hyp"); ap.add_argument("--diff", action="store_true")
ap.add_argument("--loose", action="store_true"); ap.add_argument("--names")
a = ap.parse_args()


def secs(s):
    m, x = s.split(":")
    return int(m) * 60 + float(x)


key = []
for path in a.key.split(","):
    for line in open(path, encoding="utf-8"):
        if "|" in line:
            t, text = line.rstrip("\n").split("|", 1)
            key.append((secs(t), text))
skips = [(t, key[i + 1][0]) for i, (t, x) in enumerate(key) if x == "#skip"]
data = json.load(open(a.hyp, encoding="utf-8"))
segs = data["segments"] if isinstance(data, dict) else data
words = []
for s in segs:
    for w in s.get("w") or [[s["t"], s["text"]]]:
        words.append((float(w[0]), str(w[1])))
words = [w for w in words if not any(b - 0.3 <= w[0] < e - 0.3 for b, e in skips)]


def norm(s):
    s = unicodedata.normalize("NFC", s).lower().replace("(?)", "")
    return re.sub(r"[^0-9a-z가-힣%]", "", s)


ONES = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9}
TENS = {"열": 10, "스물": 20, "서른": 30, "마흔": 40, "쉰": 50, "예순": 60}
COUNTED = r"(?=번째|개|가지|곳|줄|시간|명|장)"
WORDS = {t + o: x + y for t, x in TENS.items() for o, y in [("", 0), *ONES.items()]} | ONES
NAMES = [l.strip().lower().split("=") for l in open(a.names, encoding="utf-8") if "=" in l] if a.names else []


def loose(s):
    """One way of writing for numbers and for the names given. Runs on both sides alike."""
    s = re.sub(r"[\[(]음악[\])]", "", s)
    s = re.sub(r"(\d)\.(\d)0(?!\d)", r"\1.\2", s)
    s = norm(s)
    for x, y in NAMES:
        s = s.replace(norm(y), norm(x))
    s = s.replace("되어", "돼").replace("chat", "챗")
    s = re.sub("(" + "|".join(sorted(WORDS, key=len, reverse=True)) + ")" + COUNTED, lambda m: str(WORDS[m[1]]), s)
    s = re.sub(r"(\d+)만(\d+)천", lambda m: str(int(m[1]) * 10000 + int(m[2]) * 1000), s)
    s = re.sub(r"(\d+)만(\d{4})", lambda m: str(int(m[1]) * 10000 + int(m[2])), s)
    return re.sub(r"(\d+)만", lambda m: str(int(m[1]) * 10000), s)


ref, rt = "", []
for t, x in key:
    if x != "#skip":
        n = norm(x); ref += n; rt += [t] * len(n)
hyp = "".join(norm(x) for _, x in words)
if a.loose:                                  # over the whole text: a number can cross a line break
    full = loose(" ".join(x for _, x in key if x != "#skip"))
    rt = [rt[min(len(rt) - 1, i * len(rt) // len(full))] for i in range(len(full))]
    ref, hyp = full, loose(" ".join(x for _, x in words))


def distance(p, t):                     # Myers / Hyyrö bit-parallel edit distance
    m = len(p); full = (1 << m) - 1; peq = {}
    for i, c in enumerate(p):
        peq[c] = peq.get(c, 0) | 1 << i
    pv, mv, score, top = full, 0, m, 1 << (m - 1)
    for c in t:
        eq = peq.get(c, 0); xv = eq | mv
        xh = (((eq & pv) + pv) ^ pv) | eq
        ph = mv | (~(xh | pv) & full); mh = pv & xh
        score += bool(ph & top) - bool(mh & top)
        ph = (ph << 1 | 1) & full; mh = mh << 1 & full
        pv = mh | (~(xv | ph) & full); mv = ph & xv
    return score


d = distance(ref, hyp)
print(f"key {len(ref)} characters, heard {len(hyp)}, edits {d}, CER {100 * d / len(ref):.2f}%")
if a.diff:
    for op, i, j, k, l in difflib.SequenceMatcher(None, ref, hyp, autojunk=False).get_opcodes():
        if op != "equal":
            t = rt[min(i, len(rt) - 1)]
            print(f"{int(t // 60)}:{int(t % 60):02d}  {ref[max(0, i - 6):i]}[{ref[i:j]}→{hyp[k:l]}]{ref[j:j + 5]}")
