import subprocess,sys,os,json,shutil,re
from anki.collection import Collection, ImportAnkiPackageRequest, ImportAnkiPackageOptions
S=__import__("os").path.dirname(__import__("os").path.abspath(__file__))+"/../../skills/video-frames/scripts/vf_study.py"
shutil.rmtree("ac",ignore_errors=True); os.makedirs("ac"); col=Collection("ac/c.anki2")
def imp(p):
    r=col.import_anki_package(ImportAnkiPackageRequest(package_path=os.path.abspath(p),options=ImportAnkiPackageOptions(with_scheduling=False)))
    l=r.log; print(p,"new",len(l.new),"updated",len(l.updated),"dup",len(l.duplicate),"conflict",len(l.conflicting))
imp("st/deck.apkg"); ids=col.find_cards(""); print("cards",len(ids),"decks",[d.name for d in col.decks.all_names_and_ids()],"media",len(os.listdir("ac/c.media")))
c=col.get_card(col.find_cards("Id:q02")[0]); col.sched.set_due_date([c.id],"7"); before=col.get_card(c.id).due
# change a question and re-export: same card, new text, schedule kept
items=json.load(open("st/items.json")); items[1]["a"]="바뀐 답: "+items[1]["a"]; json.dump(items,open("st/items2.json","w"),ensure_ascii=False)
import time; time.sleep(1.1)
print(subprocess.run([sys.executable,"-I",S,"add","st/study.json","real/bf","st/items2.json"],capture_output=True,text=True).stdout.strip())
subprocess.run([sys.executable,"-I",S,"cards","st/study.json","real/bf","-o","st/deck2.apkg"],check=True,capture_output=True); imp("st/deck2.apkg")
c2=col.get_card(c.id); print("cards",len(col.find_cards("")),"answer updated","바뀐 답" in c2.note()["Answer"],"due kept",c2.due==before,"tags",c2.note().tags)
os.makedirs("html",exist_ok=True)
for cid in col.find_cards(""):
    k=col.get_card(cid); o=k.render_output(); n=k.note()["Id"]
    print(n,"sounds front",[t.filename for t in o.question_av_tags],"back",[t.filename for t in o.answer_av_tags])
    for side,t in (("f",o.question_text),("b",o.answer_text)):
        t=re.sub(r"\[anki:play:.*?\]",'<p style="font-size:14px;color:#888">▶ (소리)</p>',t).replace('src="','src="../ac/c.media/')
        for m in ("","nightMode"): open(f"html/{n}{side}{m}.html","w").write(f'<html><meta charset=utf-8><style>body{{margin:0}}</style>{k.css()}<body class="card {m}">{t}')
missing=[f for f in col.media.check().missing]; print("missing media",missing); col.close()
