import sys,datetime as d; sys.path.insert(0,__import__("os").path.dirname(__import__("os").path.abspath(__file__))+"/../../skills/video-frames/scripts"); import vf_study as v
T=d.datetime(2026,1,1,tzinfo=d.timezone.utc)
I=lambda n,s=1,t=0:dict(id=n,segment=s,t=t)
def st(*log): return dict(items=[I("a",1,1),I("b",1,2),I("c",2,3),I("d",2,4)],log=[dict(id=i,score=s,at=(T+d.timedelta(days=x)).isoformat(),note="") for i,s,x in log])
q=lambda s,day=0,seg=None:[i["id"] for i in sum(v.queue(s,seg,T+d.timedelta(days=day)),[])]
assert q(st())==["a","b","c","d"]
assert q(st(("a",0,0)))==["b","c","d","a"]                    # just missed: last
assert q(st(("a",0,0),("b",3,0),("c",3,0)))==["a","d"]          # two others came between
assert q(st(("a",0,0),("b",3,0)),0,1)==["a"]                    # only thing left in the segment
S=st(("a",2,0),("b",3,0),("c",3,0),("d",3,0)); assert q(S)==[] and q(S,1)==["a"] and q(S,3)==["a","b","c","d"]
S=st(("a",3,0),("a",3,3)); assert v.standing(S,"a")["due"]==T+d.timedelta(days=9)   # 3 then 6 days
S=st(("a",3,0),("a",1,3)); assert v.standing(S,"a")["missed"] and "a" in q(S,3)
for a,b,want in (("they should work","they shouldn't work",1),("쓸 수 있다","쓸 수 없다",1),("70 런","71 런",1),("PyLap is","PyLab is",0),("안내합니다","안내합니다",0),("안 됩니다","됩니다",1),("notice it","notes it",0)): assert v.turns_meaning(a,b)==bool(want),(a,b)
W=v.timed_words([{"t":10,"d":4,"text":"one two three four"},{"t":14,"d":2,"text":"five six"}]); assert W[1][0]==11 and not W[0][3]; assert v.find_quote(W,"four five",12)[:2]==(3,4)
assert v.video_link({"video":{"kind":"youtube","id":"jNQXAC9IVRw"}},83.7).endswith("&t=83s") and v.video_link({"video":{"kind":"youtube","id":'x"><script>'}},1)=="" 
S=st(("a",0,0)); S["log"].append(dict(id="a",score=3,at=T.isoformat(),note="",retry=True)); assert v.standing(S,"a")["last"]==0 and v.repaired(S,"a") and [i["id"] for i in v.queue(S,1,T)[1]]==["a"]
print("sched ok")
