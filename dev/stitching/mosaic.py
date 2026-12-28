import pickle,glob,sys,math; from pose import *; from track import corners
n,off=sys.argv[1],0; P,K=pickle.load(open(f"pose_{n}_0.pkl","rb")); F=sorted(glob.glob(f"../b9/raw/{n}/*.jpg"))
xs=[c for t,m in K for c in corners(m)[:4]]; print("reach x %.0f..%.0f y %.0f..%.0f"%(min(x for x,_ in xs),max(x for x,_ in xs),min(y for _,y in xs),max(y for _,y in xs)))
X0,Y0=-260,-60; S=(1300,400); shift=[1,0,-X0,0,1,-Y0,0,0,1]
def wide(t):
    im=Image.open(F[t]).convert("RGB").resize((W,H),Image.BOX); m=mul(shift,P[t]); return warp(im,m,S,(0,0,0)),warp(Image.new("L",(W,H),255),m,S,0)
rows=[]
for a in map(int,sys.argv[2:]):
    out=Image.new("RGB",S); k=0
    for t in range(a,a+240,8):
        if t<len(P) and P[t]: im,ma=wide(t); k+=1; out.paste(im,(0,0),ma.point(lambda v:v*90//255 if k>1 else v))
        
    rows.append(out)
o=Image.new("RGB",(S[0],S[1]*len(rows)))
for i,r in enumerate(rows): o.paste(r,(0,i*S[1]))
o.save(f"mos_{n}.jpg")
