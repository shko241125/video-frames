import sys,glob,time,pickle,math
from pose import *
OK,LEAST=.2,15
def corners(m): return [at(m,x,y) for x,y in ((0,0),(W,0),(0,H),(W,H),(W/2,H/2))]
def far(a,b): return max(math.dist(p,q) for p,q in zip(corners(a),corners(b)))
def still(key,view,reach=2):
    p=matches(key,None,view,I,(reach,reach),32)
    if len(p)<8: return None
    def med(e):
        e.sort(); t=sum(w for _,w in e)/2
        for d,w in e:
            t-=w
            if t<=0: return d
    return max(med([(abs(x-u),wu) for x,y,u,v,wu,wv in p]),med([(abs(y-v),wv) for x,y,u,v,wu,wv in p]))
class Map:
    def __init__(s): s.keys=[]; s.cur=None; s.stat=dict(still=0,reg=0,fail=0,tries=0)
    def add(s,i,m,v): s.keys.append(dict(t=i,m=m,e=v)); s.cur=len(s.keys)-1; return m
    def place(s,i,v,log=False,most=4):
        K=s.keys
        if not K: return s.add(i,I,v)
        if s.cur is not None:
            q=still(K[s.cur]["e"],v)
            if q is not None and q<.35:
                yes,n=agree(K[s.cur]["e"],v,I)
                if yes>=max(LEAST,.12*n): s.stat["still"]+=1; K[s.cur]["e"]=v; return K[s.cur]["m"]
        s.stat["reg"]+=1; best=(None,0,0); tried=[]
        order=sorted(range(len(K)),key=lambda k:(k!=s.cur,abs(K[k]["t"]-i)))
        for k in order:
            if any(far(K[k]["m"],K[q]["m"])<100 for q in tried): continue
            tried.append(k); s.stat["tries"]+=1; m,yes,sh=register(K[k]["e"],v)
            if m and yes>=LEAST and sh>=OK and yes*sh>best[1]*best[2]: best=(m,yes,sh); at_key=k
            if best[1]>=40 or len(tried)==most: break
        if best[0] is None: s.stat["fail"]+=1; return None
        m=norm(mul(K[at_key]["m"],best[0])); near=sorted(range(len(K)),key=lambda q:far(K[q]["m"],m))[:3]; P=[]; used=0
        for q in dict.fromkeys(near+[at_key]):
            r=norm(mul(inv(K[q]["m"]),m)); yes,n=agree(K[q]["e"],v,r)
            if yes<LEAST or yes<.25*n: continue
            used+=1
            for x,y,u,w,wu,ww in matches(K[q]["e"],None,v,r,(3,3)): U,V=at(K[q]["m"],u,w); P.append((x,y,U,V,wu,ww))
        m2,g=fit(P,m,8,1.5) if len(P)>=20 else (m,0)
        if far(K[near[0]]["m"],m2)<.7: s.cur=near[0]; K[s.cur]["e"]=v; m2=K[s.cur]["m"]; new=False
        else: s.add(i,m2,v); new=True
        if log: print(i,"key",K[at_key]["t"],"agree",best[1],"%.2f"%best[2],"joint",used,"fit %.2f"%g,"x %.0f y %.0f s %.3f"%(at(m2,W/2,H/2)[0]-W/2,at(m2,W/2,H/2)[1]-H/2,m2[4]),"new" if new else "",flush=True)
        return m2
def track(F,log=False):
    M=Map(); poses=[M.place(i,edges(f),log) for i,f in enumerate(F)]
    for turn in range(3):            # what found no neighbour: against what was seen later
        todo=[i for i,p in enumerate(poses) if p is None]; found=0; M.cur=None
        for i in todo:
            p=M.place(i,edges(F[i]),log,3)
            if p: poses[i]=p; found+=1
        if not found: break
    return poses,M.keys,M.stat
if __name__=="__main__":
    n=sys.argv[1]; F=sorted(glob.glob(f"../b9/raw/{n}/*.jpg"))[int(sys.argv[2]):int(sys.argv[3])]; t=time.time()
    P,K,s=track(F,len(sys.argv)>4); print(n,s,"keys",len(K),"%.0fs"%(time.time()-t),"none",[i for i,p in enumerate(P) if p is None]); pickle.dump((P,[(k["t"],k["m"]) for k in K]),open(f"pose_{n}_{sys.argv[2]}.pkl","wb"))
