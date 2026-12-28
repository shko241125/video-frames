"""A drawn board with a known truth: pages against the board as drawn without the person."""
import sys,random,math,tempfile; from pathlib import Path
sys.dont_write_bytecode=True
sys.path.insert(0,__import__("os").path.dirname(__import__("os").path.abspath(__file__))+"/../../skills/video-frames/scripts"); import ytframes as N
from PIL import Image,ImageDraw,ImageChops,ImageFilter
seed,kind=int(sys.argv[1]),sys.argv[2]; R=random.Random(seed); W,H=854,480; n=420
base,ink={"white":((205,212,206),(120,125,120)),"green":((45,105,75),(200,215,205)),"faint":((190,196,190),(160,166,160))}[kind]
bg=Image.new("RGB",(W,H),base); g=Image.linear_gradient("L").resize((W,H)).point(lambda v:v//10); bg=ImageChops.subtract(bg,Image.merge("RGB",(g,)*3))
f=N._font(22); ev=[]; t=5; slot=0; words=["y = ax + b","P(A|B) = 0.3","dQ/dP < 0","det A = ad-bc","E = mc^2","lim x>0","sum k=1..n","f(x) = e^x"]
while t<n-15:                                      # write in slots left to right; when full, wipe and go on
    if slot==12: ev+=[(t+c*2,"wipe",c) for c in range(4)]; slot=0; t+=12; continue
    ev.append((t,words[R.randrange(8)]+f" #{len(ev)}",slot)); slot+=1; t+=R.randint(8,22)
def truth(i):
    im=bg.copy(); d=ImageDraw.Draw(im)
    live=[]
    for a,w,s in ev:
        if a<=i: live=[z for z in live if z[1]%4!=s] if w=="wipe" else live+[(w,s)]
    for w,s in live: d.text((40+(s%4)*200,60+(s//4)*110),w,font=f,fill=ink)
    return im,live
tex=[Image.effect_noise((170,360),50).convert("RGB") for _ in range(4)]
body=Image.new("L",(170,360)); d=ImageDraw.Draw(body); d.ellipse((50,0,120,80),fill=255); d.rounded_rectangle((10,70,160,360),30,fill=255); body=body.filter(ImageFilter.GaussianBlur(1))
xs=[]; x=300; T=[]; tmp=Path(tempfile.mkdtemp(dir=".")); F=[]; hold=0
for i in range(n):
    im,_=truth(i)
    if hold: hold-=1; j=0
    else:
        x=max(-60,min(W-110,x+R.choice((-1,1))*R.randint(0,30)+(R.randint(-200,200) if R.random()<.05 else 0))); j=R.randrange(4)
        if R.random()<.04: hold=R.randint(5,25)     # stands still now and then
    xs.append(x); im.paste(ImageChops.multiply(tex[j],Image.new("RGB",tex[0].size,(90,70,60))),(x,130),body); p=tmp/f"{i:05d}.jpg"; im.save(p,quality=80); F.append(p)
b=N.read_board((N.board_picture(p) for p in F),1.0); P,l=N.clean_pages(F,b,1.0)
seen=set(); bad=[]
for q in P:
    tr,live=truth(q["tick"]); m=N.cell_mask(set(range(576))-set(q["cells"]),(W,H)); df=ImageChops.multiply(ImageChops.difference(q["image"],tr).convert("L"),m)
    s=0
    for w,s0 in live:
        X,Y0=40+(s0%4)*200,60+(s0//4)*110; box=(X-4,Y0-4,X+150,Y0+30); e=df.crop(box); lum=lambda c:.3*c[0]+.59*c[1]+.11*c[2]; h=e.histogram(); wrong=sum(h[int(abs(lum(base)-lum(ink))/2):])/(154*34)
        if wrong<0.01: seen.add(w)
        else: bad.append((q["tick"],w,round(wrong,3)))
    blocks=df.resize((32,18),Image.BOX).tobytes(); q["bl"]=sum(v>25 for v in blocks); q["mean"]=sum(blocks)/576
vis={}
for i in range(n):
    for w,s0 in truth(i)[1]:
        X,Y0=40+(s0%4)*200,60+(s0//4)*110
        if Y0<125 or X+155<xs[i]+5 or X-5>xs[i]+165: vis[w]=vis.get(w,0)+1
allw={w for w,v in vis.items() if v>=8}
print(kind,seed,"wipes",sum(w=="wipe" for _,w,_ in ev),"pages",[(q["tick"],q["unseen"],"blots",q["bl"],"mean %.1f"%q["mean"]) for q in P],"writing whole on a page %d/%d"%(len(seen&allw),len(allw)),"missing",sorted(allw-seen),"damaged",bad[:4])
import shutil
if P:
    o=Image.new("RGB",(W*2,H*min(4,len(P))))
    for k,q in enumerate(P[:4]): o.paste(q["image"],(0,k*H)); o.paste(truth(q["tick"])[0],(W,k*H))
    o.save(f"o2/syn_{kind}_{seed}.png")
shutil.rmtree(tmp)
