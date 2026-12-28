"""Collect the subtitles burned into a video into a few pictures, one row per subtitle with its time.
Read by eye they make the answer key for score.py. Read them before looking at the transcription.
usage: python3 make_bands.py VIDEO OUT_FOLDER --top 0.846 --height 0.083     (needs Pillow and ffmpeg)
--top and --height give the strip as parts of the picture height. Light lettering on a darker ground only.
The pictures show the video itself: keep them out of a public repository."""
import argparse, pathlib, subprocess
from PIL import Image, ImageChops, ImageDraw, ImageFont

ap = argparse.ArgumentParser()
ap.add_argument("video"); ap.add_argument("out", type=pathlib.Path)
ap.add_argument("--top", type=float, default=0.846); ap.add_argument("--height", type=float, default=0.083)
ap.add_argument("--rows", type=int, default=40, help="rows in one picture")
a = ap.parse_args()
FPS, LIGHT = 4, 205
w, h = map(int, subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                                "-of", "csv=p=0:s=x", a.video], capture_output=True, text=True, check=True).stdout.strip().strip("x").split("x"))
y, bh = round(h * a.top) // 2 * 2, max(2, round(h * a.height) // 2 * 2)
if y + bh > h:
    raise SystemExit(f"the strip ends below the picture ({y + bh} of {h} lines)")
W, H = 854, max(8, round(bh * 854 / w))
FEW = W * H // 228                      # fewer light dots than this: no subtitle


def ink(mask):
    return mask.histogram()[255]


def letters(im):
    return im.getchannel("G").point(lambda v: 255 if v > LIGHT else 0)


proc = subprocess.Popen(["ffmpeg", "-v", "error", "-i", a.video, "-an", "-vf",
                         f"fps={FPS}:round=down,crop={w}:{bh}:0:{y},scale={W}:{H},format=rgb24", "-f", "rawvideo", "-"], stdout=subprocess.PIPE)
rows, prev, n = [], None, 0
while len(b := proc.stdout.read(W * H * 3)) == W * H * 3:
    im = Image.frombytes("RGB", (W, H), b); m = letters(im)
    if prev is None or ink(ImageChops.difference(m, prev)) > 0.35 * max(FEW, min(ink(m), ink(prev))):
        rows.append([n / FPS, im, 1])
    else:
        rows[-1][2] += 1
        if rows[-1][2] == 3:
            rows[-1][1] = im            # a settled picture, after any fade
    prev = m; n += 1
rows = [r for r in rows if r[2] >= 2 and ink(letters(r[1])) > FEW]
a.out.mkdir(parents=True, exist_ok=True)
if any(a.out.glob("band_*.png")):
    raise SystemExit(f"{a.out} already holds band pictures; give a new folder")
font = ImageFont.load_default(16)
for k in range(0, len(rows), a.rows):
    part = rows[k:k + a.rows]
    out = Image.new("RGB", (W + 70, H * len(part)), "black"); d = ImageDraw.Draw(out)
    for i, (t, im, _) in enumerate(part):
        out.paste(im, (70, i * H)); d.text((4, i * H + H // 2 - 9), f"{int(t // 60)}:{t % 60:04.1f}", font=font, fill="yellow")
    out.save(a.out / f"band_{k // a.rows + 1:02d}.png")
print(f"{n} looks, {len(rows)} subtitles, {-(-len(rows) // a.rows)} pictures")
print("times:", " ".join(f"{r[0]:.2f}" for r in rows[:12]))
