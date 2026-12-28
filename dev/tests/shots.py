"""Screenshots in, bundle out: is each picture at its own second, and only there?"""
import subprocess,sys,json,random,os,shutil; from PIL import Image,ImageDraw
Y=os.path.dirname(os.path.abspath(__file__))+"/../../skills/video-frames/scripts"; bad=0
for case,(times,extra) in enumerate([([5,42,90,130,900],[]),([0,1,2,3,30],[]),([7],[]),([0,60,61,200],["--start","30"]),([10,20,30],["--end","50"]),([10,20,30,40],["--end","25"]),(sorted(random.Random(4).sample(range(2000),230)),[])]):
    d=f"st/{case}"; shutil.rmtree(d,ignore_errors=True); os.makedirs(d+"/s"); col={}
    for k,t in enumerate(times):
        c=((k*67)%200+30,(k*101)%200+30,(k*31)%200+30); col[t]=c; im=Image.new("RGB",(401,301),"white"); ImageDraw.Draw(im).rectangle([50,50,350,250],fill=c); im.save(f"{d}/s/{t//60}-{t%60:02d}.png")
    r=subprocess.run([sys.executable,Y+"/ytframes.py",d+"/s","-o",d+"/o",*extra],capture_output=True,text=True)
    if r.returncode: print(case,r.stderr); bad+=1; continue
    m=json.load(open(d+"/o/bundle/manifest.json")) if os.path.exists(d+"/o/bundle/manifest.json") else None
    if m is None:
        subprocess.run([sys.executable,"-I",Y+"/vf_bundle.py","open",*[d+"/o/"+x for x in m or os.listdir(d+"/o") if x.endswith(".zip")],"--dest",d+"/u"],capture_output=True); m=json.load(open(d+"/u/manifest.json")); b=d+"/u/"
    else: b=d+"/o/bundle/"
    wrong=0
    for f in m["frames"]:
        want=col[max(t for t in times if t<=f["t"]+.01)]; got=Image.open(b+f["file"]).convert("RGB"); g=got.getpixel((got.width//2,got.height//2))
        wrong+=max(abs(x-y) for x,y in zip(want,g))>12
    a=m["sampling"]["start"]; e=m["sampling"]["end"]; expect=sum(a<=t<e for t in times)+(a not in times and a>times[0]); bad+=('--end' in extra and e!=float(extra[-1]))
    ok=wrong==0 and len(m["frames"])==expect; bad+=not ok
    print("case",case,"shots",len(times),"frames",len(m["frames"]),"expected",expect,"wrong picture",wrong,"range",a,e,"ok" if ok else "BAD")
sys.exit(bad>0)
