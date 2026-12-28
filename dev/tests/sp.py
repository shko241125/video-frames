import sys; sys.path.insert(0,__import__("os").path.dirname(__import__("os").path.abspath(__file__))+"/../../skills/video-frames/scripts"); import vf_bundle as v
from types import SimpleNamespace as N
def seg(ws): return v.asr_segment(N(start=ws[0][1],end=ws[-1][2],text="",words=[N(word=a,start=b,end=c,probability=p) for a,b,c,p in ws]))
out=v.split_lines([seg([(" front",0,.3,.9),("-facing",.3,.6,.9),(" tool.",.6,1,.2),(" Next",1.1,1.5,.9)]),seg([("今日",2,2.3,.9),("は",2.3,2.5,.9),("。",2.5,2.6,.9)]),seg([(" a",i,i+.5,.9) for i in range(10,45)])])
print([(s["t"],s["d"],s["text"][:30]) for s in out]); assert out[0]["text"]=="front-facing tool.(?)" and out[2]["text"]=="今日は。" and max(s["d"] for s in out)<=10.5
