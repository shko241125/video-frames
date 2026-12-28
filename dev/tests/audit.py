# independent of board_story: what a cell plainly showed for >=8 s shortly before each page's second must be on some page
import ytframes as Y, numpy as np; from PIL import Image,ImageDraw,ImageFilter
near=[[y*32+x for y in range(max(0,k//32-1),min(18,k//32+2)) for x in range(max(0,k%32-1),min(32,k%32+2))] for k in range(576)]
def ink(im):
    g=im.convert("L").resize((512,288)); f=lambda r:np.asarray(g.filter(ImageFilter.BoxBlur(r)),float); return np.pad(f(4)-(np.asarray(g,float)+f(1))/2,3)
def cut(v,k,dx=0,dy=0): y,x=k//32*16+3+dy,k%32*16+3+dx; return v[y:y+16,x:x+16]
def corr(a,b): a,b=a-a.mean(),b-b.mean(); return float((a*b).sum()/max(1e-6,np.sqrt((a*a).sum()*(b*b).sum())))
def like(raw,page,k): r=cut(raw,k); return max(corr(r,cut(page,k,dx,dy)) for dx in range(-2,3) for dy in range(-2,3))
def run(n,b,F,P,limit=.45):
    C=b["covered"]; faint=Y.is_faint(b["strokes"]); floor=1.6 if faint else 3.0; bad=[]; tiles=[]; cache={}; tested=0
    inks=[ink(p["image"]) for p in P]
    for j,p in enumerate(P):
        t=p["tick"]
        for k in range(576):
            if k in p["cells"]: continue
            i,r=t,0
            while i>max(0,p["since"]-1,t-240):
                r=r+1 if not any(C[i][m] for m in near[k]) else 0
                if r>=8: break
                i-=1
            if r<8: continue
            i+=4
            if i not in cache:
                if len(cache)>80: cache.clear()
                cache[i]=ink(Image.open(F[i]))
            s=np.sort(np.abs(cut(cache[i],k)),axis=None)[-14:].mean()     # its 14 strongest points
            if s<floor: continue
            tested+=1; c=like(cache[i],inks[j],k)
            if c<limit: c=max(like(cache[i],v,k) for v in inks)
            if c<limit: bad.append((t,k%32,k//32,i,round(c,2))); tiles.append((p["image"],F[i],k,t,i))
    print("AUDIT",n,"pages",len(P),"cells with strokes",tested,"on no page:",len(bad),bad[:16],flush=True)
    W=Image.new("RGB",(1280,120*20)); seen=[]
    for im,f,k,t,i in tiles:
        if any(t==a and abs(k%32-q%32)<4 and abs(k//32-q//32)<2 for a,q in seen) or len(seen)>=40: continue
        s=len(seen); seen.append((t,k))
        for h,src in enumerate((im,Image.open(f).convert("RGB"))):
            w,hh=src.size; cx,cy=(k%32+.5)/32*w,(k//32+.5)/18*hh; c=src.crop((int(cx-w/10),int(cy-hh/15),int(cx+w/10),int(cy+hh/15))).resize((318,118)); d=ImageDraw.Draw(c); d.text((2,2),f"{t} {'page' if h==0 else i}",fill=(255,0,0)); d.rectangle((134,46,184,72),outline=(255,160,0)); W.paste(c,(s%2*640+h*320,s//2*120))
    W.crop((0,0,1280,120*max(1,(len(seen)+1)//2))).save(f"cp/audit_{n}.jpg")
