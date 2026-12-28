import sys,json,zipfile,shutil,subprocess,os
from pathlib import Path
S=__import__("os").path.dirname(__import__("os").path.abspath(__file__))+"/../../skills/video-frames/scripts"; sys.path.insert(0,S)
import ytframes as y, vf_bundle as v
# json3 word times
j={"events":[{"tStartMs":1000,"dDurationMs":2000,"segs":[{"utf8":"structural"},{"utf8":" equations","tOffsetMs":480}]},{"tStartMs":3000,"aAppend":1,"segs":[{"utf8":"\n"}]},{"tStartMs":4000,"segs":[{"utf8":"manual line"}]}]}
out=y.parse_json3(json.dumps(j)); print(out); assert out[0]["w"]==[[1.0,"structural"],[1.48,"equations"]] and "w" not in out[1] and len(out)==2
# yt-dlp accepts the format string; picture-only and no-audio fallbacks pick correctly
import yt_dlp
ydl=yt_dlp.YoutubeDL({"quiet":True}); 
def pick(want,fmts):
    sel=ydl.build_format_selector(y.build_ydl_opts(Path("."),480,want)["format"])
    r=list(sel({"formats":fmts,"incomplete_formats":False,"has_merged_format":any(f["vcodec"]!="none"!=f["acodec"] for f in fmts)})); return r[0]["format_id"]
V=dict(format_id="v",vcodec="avc1",acodec="none",height=480,ext="mp4",url="x",protocol="https"); A=dict(format_id="a",vcodec="none",acodec="opus",ext="webm",url="x",protocol="https"); M=dict(format_id="m",vcodec="avc1",acodec="aac",height=360,ext="mp4",url="x",protocol="https")
print(pick(True,[A,V]),pick(False,[A,V]),pick(True,[V]),pick(True,[M]),pick(True,[M,A,V]))
# terms
Path("tt.txt").write_text("리만 텐서, Cartan # c\ncartan\n\nd\tω\n",encoding="utf-8"); print(v.read_terms(Path("tt.txt"))); print(v.fit_terms(["aa","bb","cc"],len,7))
# hostile archives: planted asr.json, fake audio
z=next(Path("o_talk").glob("*_vf.zip"))
def rebuild(name,edit):
    with zipfile.ZipFile(z) as i, zipfile.ZipFile(name,"w") as o:
        d={n:i.read(n) for n in i.namelist()}; edit(d)
        for n,b in d.items(): o.writestr(n,b)
def openit(n):
    shutil.rmtree("xx",ignore_errors=True); r=subprocess.run([sys.executable,"-I",S+"/vf_bundle.py","open",n,"--dest","xx"],capture_output=True,text=True); return r.returncode,(r.stderr.strip() or [l for l in r.stdout.splitlines() if "DAMAGED" in l or "MISSING" in l])
rebuild("bad1.zip",lambda d:d.update({"asr.json":b"{}"})); print(openit("bad1.zip"))
def fake(d):
    import hashlib
    b=b"#EXTM3U\nfile:///etc/passwd"; m=json.loads(d["manifest.json"]); m["files"]["audio.opus"].update(bytes=len(b),sha256=hashlib.sha256(b).hexdigest()); d["manifest.json"]=json.dumps(m).encode(); d["audio.opus"]=b
rebuild("bad2.zip",fake); print(openit("bad2.zip")); print(subprocess.run([sys.executable,"-I",S+"/vf_bundle.py","transcribe","xx"],capture_output=True,text=True).stderr)
