"""Is every sampled moment in the bundle, and is it the exact frame of the original?
Compares each picture of proxy.mp4 with every frame of the video within 1.5 seconds of its time.
usage: python3 check_seconds.py BUNDLE_FOLDER VIDEO      (needs numpy and ffmpeg; constant frame rate)
A moment is listed when another frame fits clearly better. Look at those by eye: a still or repeating
picture, or a colour that the small proxy renders differently, can be listed although it is right."""
import json, pathlib, subprocess, sys
from fractions import Fraction
import numpy as np

W, H, MARGIN = 96, 54, 0.5              # MARGIN: grey levels of 255 by which another frame must fit better
bundle, video = pathlib.Path(sys.argv[1]), sys.argv[2]
smp = json.load(open(bundle / "manifest.json", encoding="utf-8"))["sampling"]
rate = Fraction(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate",
                                "-of", "csv=p=0", video], capture_output=True, text=True, check=True).stdout.strip().strip(","))


def reader(path):
    return subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(path), "-an", "-vf", f"scale={W}:{H}:flags=area,format=gray",
                             "-fps_mode", "passthrough", "-f", "rawvideo", "-"], stdout=subprocess.PIPE)


def pictures(proc):
    while len(b := proc.stdout.read(W * H)) == W * H:
        yield np.frombuffer(b, np.uint8).reshape(H, W).astype(np.float32)


proxy = list(pictures(reader(bundle / "proxy.mp4")))
at = [int((smp["start"] + i / smp["fps"]) * rate + Fraction(1, 1000)) for i in range(len(proxy))]    # frame on screen then
reach, near, listed, i, n = int(rate * 3 / 2), {}, [], 0, -1


def judge(i):
    fit = {j: float(np.abs(near[j] - proxy[i]).mean()) for j in near if abs(j - at[i]) <= reach}
    if at[i] not in fit:
        return listed.append((i, "no such frame in the video"))
    best = min(fit, key=fit.get)
    if fit[at[i]] > fit[best] + MARGIN:
        listed.append((i, f"{float((best - at[i]) / rate):+.2f} s fits better ({fit[best]:.1f} against {fit[at[i]]:.1f})"))


for n, pic in enumerate(pictures(reader(video))):
    near[n] = pic
    while i < len(proxy) and n >= at[i] + reach:
        judge(i); i += 1
        for j in [j for j in near if i < len(proxy) and j < at[i] - reach]:
            del near[j]
while i < len(proxy):
    judge(i); i += 1
print(f"{smp['sampled']} moments sampled, {len(proxy)} in the proxy, {n + 1} frames in the video")
print(f"{len(proxy) - len(listed)} are the exact frame, {len(listed)} to look at")
for i, why in listed[:40]:
    t = smp["start"] + i / smp["fps"]
    print(f"  {int(t // 60)}:{t % 60:04.1f}  {why}")
sys.exit(len(proxy) != smp["sampled"])
