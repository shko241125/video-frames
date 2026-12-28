import json,subprocess,sys,os
S=__import__("os").path.dirname(__import__("os").path.abspath(__file__))+"/../../skills/video-frames/scripts/vf_study.py"
base=dict(id="x",q="질문",a="정답입니다",t="1:25",source="said",quote="acquiring the license can be costly")
def t(label,d="real/bf",**k):
    i={**base,**k}; i={a:b for a,b in i.items() if b is not None}; json.dump([i],open("st/n.json","w"),ensure_ascii=False)
    if os.path.exists("st/n_study.json"): os.remove("st/n_study.json")
    r=subprocess.run([sys.executable,"-I",S,"add","st/n_study.json",d,"st/n.json"],capture_output=True,text=True); print(f"{label:22} exit {r.returncode} |",(r.stdout+r.stderr).strip().replace("\n"," / ")[:330], "| file" if os.path.exists("st/n_study.json") else "")
t("ok"); t("invented quote",quote="the license costs two thousand dollars"); t("right words wrong time",t="9:00"); t("meaning flip",t="6:05",quote="so they should work fine")
t("negation removed 2",t="8:10",quote="Python interface to PHaRLAP that is dependent on the MATLAB environment")
t("spelling from screen",t="1:35",quote="PyLap provides an alternative to MATLAB"); t("no quote",quote=None); t("outside",t="20:00"); t("bad id",id="../a"); t("typo field",qoute="x"); t("explain no points",kind="explain"); t("bool segment",segment=True); t("t junk",t="abc"); t("t null+list",t=[1]); t("end",end="1:24"); t("own answer",q="정답입니다 맞나요?"); t("not a dict-ish q",q=5)
t("line captions only","real/bl"); t("no captions, said","bo",t="0:05"); t("no captions, shown","bo",t="0:05",source="shown",quote=None)
