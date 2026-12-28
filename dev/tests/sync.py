import json,wave,numpy as np,sys
x=np.frombuffer(wave.open("speech.wav").readframes(10**9),dtype=np.int16).astype(float)/32768
e=np.sqrt(np.convolve(x**2,np.ones(800)/800,"same"))
ref=json.load(open("ref.json"))
on=[]
for r in ref:
    a=int(r["t"]*16000); b=int((r["t"]+r["d"])*16000); th=e[a:b].max()*.1; on.append((a+np.argmax(e[a:b]>th))/16000)
for f in ("out_large-v3-turbo_True.json","out_large-v3-turbo_False.json"):
    W=[w for s in json.load(open(f)) for w in s[3]]
    print(f)
    for o in on:
        w=min((w for w in W if w[1]>o),key=lambda w:w[0])
        print(f"onset {o:6.2f}  word {w[0]:6.2f}-{w[1]:6.2f} err {w[0]-o:+.2f} end-0.? {w[2]}")
sys.path.insert(0,__import__("os").path.dirname(__import__("os").path.abspath(__file__))+"/../../skills/video-frames/scripts"); from vf_bundle import snap_to_sound
for f in ("out_large-v3-turbo_True.json","out_large-v3-turbo_False.json","out_small_True.json"):
    S=[{"w":[[w[0],w[2],w[0]] for w in s[3]],"ends":[w[1] for w in s[3]]} for s in json.load(open(f))]
    raw=[s["w"][0][0] for s in S]; snap_to_sound(S,x.astype(np.float32)); new=[s["w"][0][0] for s in S]
    B=[r["t"] for r in ref]; import bisect
    # true sentence of each line: the clip holding its second word
    def wrong(st,pad=0): return sum(bisect.bisect(B,a+pad)!=bisect.bisect(B,s["w"][min(1,len(s["w"])-1)][2]) for a,s in zip(st,S))
    W=[w for s in S for w in s["w"]]
    print(f,"lines on wrong slide: before",wrong(raw),"after",wrong(new,.25),"of",len(S),"| moved",sum(w[0]!=w[2] for w in W),"/",len(W),"ordered",all(a[0]<=b[0] for a,b in zip(W,W[1:])))
    print("  onset err before",[round(min((a-o for a in raw),key=abs),1) for o in on]); print("  after           ",[round(min((a-o for a in new),key=abs),1) for o in on])
