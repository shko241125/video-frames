import json,sys,glob
for n in sys.argv[1:]:
    a,b=(json.load(open(glob.glob(f"{w}/{n}/**/manifest.json",recursive=True)[0])) for w in ("old","new"))
    F=lambda m:[(f["t"],f["until"],f["reason"],f.get("changed_box")) for f in m["frames"]]
    S=lambda m:{k:v["sha256"] for k,v in m["files"].items() if k.startswith(("frames/","sheets/","proxy"))}
    print(n,"frames same",F(a)==F(b),len(F(b)),"| files same",S(a)==S(b),"| board",b["sampling"]["board"],"| pages",[(round(p["since"]),round(p["t"]),p["unseen"]) for p in b["boards"]["pages"]],b["boards"]["left_out"])
