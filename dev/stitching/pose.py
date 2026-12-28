"""Camera poses with Pillow alone: a homography per tick, view (512x288) -> base view."""
import sys,time,math; sys.dont_write_bytecode=True
sys.path.insert(0,__import__("os").path.dirname(__import__("os").path.abspath(__file__))+"/../../skills/video-frames/scripts"); import ytframes as Y
from PIL import Image,ImageChops,ImageFilter
W,H=512,288
def mul(a,b): return [sum(a[3*i+k]*b[3*k+j] for k in range(3)) for i in range(3) for j in range(3)]
def norm(a): return [v/a[8] for v in a]
def inv(m):
    a,b,c,d,e,f,g,h,i=m; r=[e*i-f*h,c*h-b*i,b*f-c*e,f*g-d*i,a*i-c*g,c*d-a*f,d*h-e*g,b*g-a*h,a*e-b*d]; return norm(r)
def at(m,x,y): w=m[6]*x+m[7]*y+m[8]; return (m[0]*x+m[1]*y+m[2])/w,(m[3]*x+m[4]*y+m[5])/w
I=[1,0,0,0,1,0,0,0,1]
def edges(path_or_im):
    im=path_or_im
    if not isinstance(im,Image.Image):
        im=Image.open(im); im.draft("RGB",(W,H)); im=im.convert("RGB").resize((W,H),Image.BOX)
    g=im.convert("L"); return ImageChops.subtract(g.filter(ImageFilter.BoxBlur(1)),g.filter(ImageFilter.BoxBlur(6)),1/3,128)
def warp(im,m,size=None,fill=128):      # m: view -> target; picture of the target
    return im.transform(size or im.size,Image.PERSPECTIVE,inv(m)[:8],Image.BILINEAR,fillcolor=fill)
def surface(a,b,mask,reach,cell,step=1):
    """SAD per block for every shift of b against a; mask: where b is known. -> {(dx,dy): bytes}, grid"""
    w,h=a.size; grid=(w//cell,h//cell); out={}
    for dy in range(-reach[1],reach[1]+1,step):
        for dx in range(-reach[0],reach[0]+1,step):
            s=ImageChops.offset(b,dx,dy) if (dx or dy) else b
            out[dx,dy]=ImageChops.difference(a,s).resize(grid,Image.BOX,(0,0,grid[0]*cell,grid[1]*cell)).tobytes()
    return out,grid
def solve(A,b):
    n=len(b); M=[r[:]+[v] for r,v in zip(A,b)]
    for i in range(n):
        p=max(range(i,n),key=lambda r:abs(M[r][i])); 
        if abs(M[p][i])<1e-12: return None
        M[i],M[p]=M[p],M[i]
        for r in range(i+1,n):
            f=M[r][i]/M[i][i]
            if f:
                for c in range(i,n+1): M[r][c]-=f*M[i][c]
    x=[0]*n
    for i in range(n-1,-1,-1): x[i]=(M[i][n]-sum(M[i][c]*x[c] for c in range(i+1,n)))/M[i][i]
    return x
def fit(pairs,start,kind,scale=3.0,rounds=8):
    """pairs: (x,y,u,v,wu,wv): (x,y)->(u,v). Robust least squares: kind 2 shift,4,6 affine,8 homography. -> matrix, share of weight that fits, rms"""
    m=start
    for r in range(rounds):
        s=max(1.0,scale*(0.6**r)); A=[[0.0]*8 for _ in range(8)]; b=[0.0]*8; good=tot=err=0.0
        for x,y,u,v,wu,wv in pairs:
            px,py=at(m,x,y); d=m[6]*x+m[7]*y+1; X,Y_=x/256,y/256
            for w,t,p,row in ((wu,u,px,(X,Y_,1,0,0,0)),(wv,v,py,(0,0,0,X,Y_,1))):
                e=t-p; tot+=w; k=max(0.0,1-(e/(3*s))**2)**2*w
                if k<=0: continue
                good+=w*(abs(e)<1.0); err+=0
                f=[q/d*256 for q in row]+[-X*p/d,-Y_*p/d]
                for i in range(8):
                    if f[i]:
                        kf=k*f[i]; b[i]+=kf*e
                        Ai=A[i]
                        for j in range(8): Ai[j]+=kf*f[j]
        # stay near a plain shift where the matches do not say otherwise
        use={2:(2,5),6:(0,1,2,3,4,5),8:range(8)}[kind]; lam=(1e-3 if kind==8 else 1e-6)*max(1,A[2][2])
        S=[[A[i][j]+(lam if i==j else 0) for j in use] for i in use]; d=solve(S,[b[i] for i in use])
        if d is None: return m,0
        full=[0.0]*8
        for i,v in zip(use,d): full[i]=v
        dm=[full[0],full[1],full[2]*256,full[3],full[4],full[5]*256,full[6]/256,full[7]/256]
        m=[m[i]+dm[i] for i in range(8)]+[1.0]
        if max(abs(full[2]),abs(full[5]))*256<0.01 and r>3: break
    return m,good/max(tot,1e-9)
def matches(ref,refknown,view,m,reach,cell=16,level=1):
    """blocks of the warped view found in ref. pairs view point -> ref point"""
    w,h=ref.size; v=warp(view,m,ref.size); kn=warp(Image.new("L",view.size,255),m,ref.size,0)
    if refknown is not None: kn=ImageChops.darker(kn,refknown)
    sur,grid=surface(ref,v,None,reach,cell); n=grid[0]*grid[1]
    edge=kn.filter(ImageFilter.BoxBlur(reach[0]+1)).resize(grid,Image.BOX).tobytes()
    text=ImageChops.difference(ref,Image.new("L",ref.size,128)).resize(grid,Image.BOX).tobytes()
    back=inv(m); out=[]
    for k in range(n):
        if edge[k]<250 or text[k]<3: continue
        (dx,dy),low=min(((d,s[k]) for d,s in sur.items()),key=lambda z:(z[1],abs(z[0][0])+abs(z[0][1])))
        if abs(dx)==reach[0] or abs(dy)==reach[1] or low>0.75*text[k]+1: continue
        l,r=sur[dx-1,dy][k],sur[dx+1,dy][k]; u,d=sur[dx,dy-1][k],sur[dx,dy+1][k]
        cx,cy=l+r-2*low,u+d-2*low
        sx=(l-r)/(2*cx) if cx>0 else 0; sy=(u-d)/(2*cy) if cy>0 else 0
        X,Y_=(k%grid[0]+.5)*cell-.5,(k//grid[0]+.5)*cell-.5
        x,y=at(back,X-0,Y_-0); q=1/(1+low)
        # content at ref point P is found in warped view at P-(dx,dy)
        x,y=at(back,X-dx-sx,Y_-dy-sy); out.append((x,y,X,Y_,max(0,cx)*q,max(0,cy)*q))
    return out
def coarse(ref,view,m0=None,far=(46,12)):
    """shift between two pictures at an eighth, by blocks that agree; -> matrix"""
    s=(W//8,H//8); a,b=ref.resize(s,Image.BOX),view.resize(s,Image.BOX)
    st=(0,0) if m0 is None else (round(m0[2]/8),round(m0[5]/8)); best=[]
    for dy in range(-far[1],far[1]+1):
        for dx in range(-far[0],far[0]+1):
            ox,oy=st[0]+dx,st[1]+dy; bx=(max(0,ox),max(0,oy),min(s[0],s[0]+ox),min(s[1],s[1]+oy)); ww,hh=bx[2]-bx[0],bx[3]-bx[1]
            if ww<14 or hh<14: continue
            A=a.crop(bx); B=b.crop((bx[0]-ox,bx[1]-oy,bx[2]-ox,bx[3]-oy)); g=(ww//5,hh//5)
            d=sorted(ImageChops.difference(A,B).resize(g,Image.BOX).tobytes()); t=ImageChops.difference(A,Image.new("L",A.size,128)).resize(g,Image.BOX).tobytes(); q=len(d)*7//10
            best.append(((sum(d[:q])+2)/(sum(sorted(t)[:q])+6)*(1+4/len(d)),ox,oy))
    best.sort(); return best
def agree(ref,view,m,cell=16):
    """(blocks with strokes that look the same in both, blocks with strokes where both are known)"""
    v=warp(view,m,ref.size); kn=warp(Image.new("L",view.size,255),m,ref.size,0); g=(W//cell,H//cell)
    kn=kn.filter(ImageFilter.BoxBlur(3)).resize(g,Image.BOX).tobytes()
    plain=Image.new("L",ref.size,128); a=ImageChops.difference(ref,plain).resize(g,Image.BOX).tobytes(); b=ImageChops.difference(v,plain).resize(g,Image.BOX).tobytes()
    d=ImageChops.difference(ref,v).resize(g,Image.BOX).tobytes()
    yes=n=0
    for k in range(len(a)):
        if kn[k]<250 or max(a[k],b[k])<4: continue
        n+=1; yes+=d[k]<0.55*max(a[k],b[k])
    return yes,n
def shifts(ref,view,near=None,most=6):
    out=[]
    for q,x,y in coarse(ref,view):
        if all(abs(x-a)>2 or abs(y-b)>2 for a,b in out): out.append((x,y))
        if len(out)==most: break
    return [(x*8,y*8) for x,y in out]
def register(ref,view,m=None):
    """best of several starts -> (matrix, agreeing blocks, their share)"""
    starts=[m] if m else [[1,0,x,0,1,y,0,0,1] for x,y in shifts(ref,view)]; best=(None,0,0.0)
    for m in starts:
        for reach,kind,sc in (((9,9),2,6),((6,6),6,4),((4,4),8,2),((3,3),8,1.2)):
            p=matches(ref,None,view,m,reach)
            if len(p)<8: m=None; break
            m,_=fit(p,m,kind,sc)
            if not(.6<m[0]<1.6 and .6<m[4]<1.6 and abs(m[1])<.2 and abs(m[3])<.2 and abs(m[6])<.001 and abs(m[7])<.001): m=None; break
        if m is None: continue
        yes,n=agree(ref,view,m)
        if yes*yes/max(1,n)>best[1]*best[2]: best=(m,yes,yes/max(1,n))
        if yes>=40 and yes>=.6*n: break
    return best
if __name__=="__main__":
    import glob
    F=sorted(glob.glob("../b9/raw/qmf/*.jpg")); 
    for a,b in ((260,300),(300,327),(260,467),(353,467),(585,608),(642,663),(700,735),(900,1000),(663,700),(1100,1300),(0,268),(0,300),(0,100),(268,482),(260,521),(663,1300)):
        A,B=edges(F[a]),edges(F[b]); t1=time.time(); m,yes,sh=register(A,B); print(a,b,"agree",yes,"%.2f"%sh,m and [round(v,4) for v in m],"%.2fs"%(time.time()-t1))
