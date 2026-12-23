#!/usr/bin/env python3
import json,sys,os,csv,statistics as st
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
from common import pct
D=os.path.join(os.path.dirname(os.path.abspath(__file__)),"raw")
R=[json.loads(l) for l in open(os.path.join(D,"bench_records.jsonl"))]
def ms(x): return None if x is None else round(x*1000,1)
rows=[]; 
for mode in dict.fromkeys(r["mode"] for r in R):
    for conc in sorted({r["conc"] for r in R if r["mode"]==mode}):
        pr=[r for r in R if r["mode"]==mode and r["conc"]==conc and not r["page"].startswith("__") and "wall" in r]
        b=[r for r in R if r["mode"]==mode and r["conc"]==conc and r["page"]=="__batch__"]
        su=[r for r in R if r["mode"]==mode and r["conc"]==conc and r["page"]=="__startup__"]
        td=[r for r in R if r["mode"]==mode and r["conc"]==conc and r["page"]=="__teardown__"]
        if not pr and not su: continue
        w=[r["wall"] for r in pr]; ok=sum(1 for r in pr if r.get("ok")); 
        d=dict(mode=mode,conc=conc,n=len(pr),correct=f"{ok}/{len(pr)}" if mode not in("startup_obscura_version","startup_obscura_blank","startup_chrome_blank") else "",
          wall_ms_p50=ms(pct(w,.5)),wall_ms_p95=ms(pct(w,.95)),wall_ms_min=ms(min(w)) if w else None)
        nv=[r["nav"] for r in pr if "nav" in r]; ex=[r["extract"] for r in pr if "extract" in r]
        if nv: d.update(nav_ms_p50=ms(pct(nv,.5)),extract_ms_p50=ms(pct(ex,.5)))
        cp=[r["cpu"] for r in pr if r.get("cpu") is not None]
        if cp: d["cpu_ms_per_load_p50"]=ms(pct(cp,.5))
        mr=[r["maxrss"] for r in pr if r.get("maxrss")]
        if mr: d["maxrss_single_proc_MB_p50"]=round(pct(mr,.5)/1024,1)
        pk=[r["pss"] for r in pr if r.get("pss")]; rk=[r["rss"] for r in pr if r.get("rss")]
        if pk: d["tree_pss_MB_peak_p50"]=round(pct(pk,.5)/1024,1); d["tree_rss_MB_peak_p50"]=round(pct(rk,.5)/1024,1); d["procs_peak"]=max(r.get("nproc",0) for r in pr)
        if b:
            x=b[0]; d.update(batch_wall_s=round(x["wall"],3),batch_jobs=x.get("jobs"),batch_peak_rss_MB=round(x["rss"]/1024,1) if x.get("rss") else None,batch_peak_pss_MB=round(x["pss"]/1024,1) if x.get("pss") else None,batch_peak_procs=x.get("nproc"))
            if x.get("cpu") is not None: d["batch_cpu_s"]=round(x["cpu"],2)
            if "idle_before_pss" in x: d.update(idle_before_pss_MB=round(x["idle_before_pss"]/1024,1),idle_after_pss_MB=round(x["idle_after_pss"]/1024,1),idle_before_rss_MB=round(x["idle_before_rss"]/1024,1))
        if su: d["server_ready_ms"]=ms(su[0]["wall"])
        if td: d["orphans_after_sigterm"]=td[0].get("orphans_after_sigterm")
        sc=[r for r in pr if r.get("shot_ok") is not None]
        if sc: d["screenshots_ok"]=f"{sum(1 for r in sc if r['shot_ok'])}/{len(sc)}"; 
        ss=[r["shot_s"] for r in pr if "shot_s" in r]
        if ss: d["screenshot_ms_p50"]=ms(pct(ss,.5))
        rows.append(d)
keys=[]; [keys.append(k) for r in rows for k in r if k not in keys]
with open(os.path.join(D,"summary.csv"),"w",newline="") as f:
    w=csv.DictWriter(f,fieldnames=keys); w.writeheader(); w.writerows(rows)
json.dump(rows,open(os.path.join(D,"summary.json"),"w"),indent=1)
# failures
fails=[(r["mode"],r["conc"],r["page"],r.get("detail","")[:140]) for r in R if r.get("ok") is False]
json.dump(fails,open(os.path.join(D,"failures.json"),"w"),indent=1)
for r in rows: print(json.dumps(r))
print("FAILS",len(fails)); [print(f) for f in fails[:12]]
