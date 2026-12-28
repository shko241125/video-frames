import sys,pickle,time,tempfile,shutil; from pathlib import Path
sys.dont_write_bytecode=True
sys.path.insert(0,__import__("os").path.dirname(__import__("os").path.abspath(__file__))+"/../../skills/video-frames/scripts"); import ytframes as Y
n=sys.argv[1]; d=None; t0=time.time()
if n=="fullV": b,F=pickle.load(open("fullV.pkl","rb"))
elif n in("econW","emf","qmf","ct"): F=sorted(Path("raw",n).glob("*.jpg")); b=pickle.load(open(("" if n=="ct" else "full_")+n+".pkl","rb")); b=b if isinstance(b,dict) else b[0]
else: d=tempfile.mkdtemp(dir="."); F=[f["path"] for f in Y.extract_frames(Path("v",n+".mp4"),Path(d),1.0,480,0,None)]; b=Y.read_board((Y.board_picture(p) for p in F),1.0)
pickle.dump((b,[str(f) for f in F]),open(f'au_{n}.pkl','wb')) if d is None else None
import os
if os.environ.get("OLDRULE"):
    src=open(Y.__file__).read().replace("                        and u[b] - u[a + 1] <= u[a + 1] - u[a] + ends[b] - u[b] \\\n",""); assert src!=open(Y.__file__).read(); exec(compile(src,Y.__file__,"exec"),Y.__dict__); outname=n+"_old"
else: outname=n
t1=time.time(); P,l=Y.clean_pages(F,b,1.0); t2=time.time(); f=Y.is_faint(b["strokes"]); out=Path("cp",outname); shutil.rmtree(out,ignore_errors=True); out.mkdir(parents=True)
from PIL import Image,ImageDraw
T=[]
for p in P:
    im=Y.raise_ink(p["image"]) if f else p["image"]; Y.hatch(im,p["cells"]); im.save(out/f"{p['tick']:05d}.png"); q=im.convert("RGB").resize((480,270)); ImageDraw.Draw(q).text((3,2),f"{n} {p['tick']} u{p['unseen']}",fill=(255,0,0)); T.append(q)
o=Image.new("RGB",(1920,270*-(-len(T)//4)))
for k,q in enumerate(T): o.paste(q,(k%4*480,k//4*270))
o.save(f"cp/{outname}.jpg"); print(n,"read %.0fs pages %.0fs"%(t1-t0,t2-t1),"left out",l,[(p["since"],p["tick"],p["unseen"]) for p in P],flush=True)
import audit; audit.run(outname,b,F,P)
if d: shutil.rmtree(d)
