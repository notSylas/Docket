"""Shared helpers: process-tree RSS/PSS sampling, ground truth, HTML fact extraction."""
import os, re, threading, time, json, psutil
from html.parser import HTMLParser

BASE = "http://127.0.0.1:18080"
PAGES = ["static_table", "js_table", "form", "fetch_json", "article", "js_compat"]

TRUTH = {
  "static_table": {"tables": [[["Quarter","Revenue","Cost"],["Q1","1200","800"],["Q2","1500","950"],["Q3","1750","1100"],["Q4","2100","1300"]]], "h1": ["Quarterly Revenue"]},
  "js_table": {"tables": [[["Item","Qty","Price"],["bolt","120","0.25"],["nut","300","0.1"],["washer","75","0.05"],["gear","12","9.5"]]], "h1": ["Inventory"]},
  "form": {"fields": ["name","email","topic","msg","agree"], "h1": ["Contact"]},
  "fetch_json": {"li": ["A1:10.5","B2:20","C3:7.25"], "h1": ["Orders"]},
  "article": {"li": ["Speed","Privacy","Offline use"], "h1": ["Local-first software"], "h2": ["Benefits","Costs"]},
  "js_compat": {"compat_all_true": True},
}
READY = {  # JS predicate for 'page finished its own rendering'
  "static_table": "true", "article": "true", "form": "true",
  "js_table": "!!document.getElementById('inv')",
  "fetch_json": "document.body.getAttribute('data-done')==='1'",
  "js_compat": "document.body.getAttribute('data-done')==='1'",
}

class Facts(HTMLParser):
    def __init__(s):
        super().__init__(); s.tables=[]; s.cur=None; s.row=None; s.cell=None; s.li=[]; s.h={"h1":[],"h2":[]}
        s.fields=[]; s.stack=[]; s.pre=None; s.buf=""
    def handle_starttag(s,t,a):
        a=dict(a)
        if t=="table": s.cur=[]
        elif t=="tr" and s.cur is not None: s.row=[]
        elif t in("td","th") and s.row is not None: s.cell=""
        elif t in ("li","h1","h2"): s.stack.append(t); s.buf=""
        elif t in("input","select","textarea") and a.get("name"): s.fields.append(a["name"])
        elif t=="pre" and a.get("id")=="out": s.stack.append("pre"); s.buf=""
    def handle_endtag(s,t):
        if t in("td","th") and s.cell is not None and s.row is not None: s.row.append(s.cell.strip()); s.cell=None
        elif t=="tr" and s.row is not None and s.cur is not None:
            if s.row: s.cur.append(s.row)
            s.row=None
        elif t=="table" and s.cur is not None: s.tables.append(s.cur); s.cur=None
        elif t in("li","h1","h2","pre") and s.stack and s.stack[-1]==t:
            s.stack.pop(); txt=s.buf.strip()
            if t=="li": s.li.append(txt)
            elif t=="pre": s.pre=txt
            else: s.h[t].append(txt)
    def handle_data(s,d):
        if s.cell is not None: s.cell+=d
        if s.stack: s.buf+=d

def facts_from_html(html):
    f=Facts(); f.feed(html); return f

def check(page, html):
    """Return (ok, detail) comparing extracted facts to ground truth."""
    t=TRUTH[page]; f=facts_from_html(html); bad=[]
    if "tables" in t and f.tables!=t["tables"]: bad.append(f"tables got {f.tables}")
    if "li" in t and f.li!=t["li"]: bad.append(f"li got {f.li}")
    if "h1" in t and f.h["h1"]!=t["h1"]: bad.append(f"h1 got {f.h['h1']}")
    if "h2" in t and f.h["h2"]!=t["h2"]: bad.append(f"h2 got {f.h['h2']}")
    if "fields" in t and f.fields!=t["fields"]: bad.append(f"fields got {f.fields}")
    if t.get("compat_all_true"):
        try:
            r=json.loads(f.pre or "{}"); 
            fails=[k for k,v in r.items() if v is not True]
            if len(r)<20 or fails: bad.append(f"compat n={len(r)} fails={fails}")
        except Exception as e: bad.append(f"compat unparsable: {f.pre!r}")
    return (not bad, "; ".join(bad))

def compat_detail(html):
    f=facts_from_html(html)
    try: return json.loads(f.pre or "{}")
    except Exception: return {}

def pss_kb(pid):
    try:
        with open(f"/proc/{pid}/smaps_rollup") as fh:
            for l in fh:
                if l.startswith("Pss:"): return int(l.split()[1])
    except Exception: pass
    return 0

def tree_mem(root_pid):
    """(rss_kb, pss_kb, nprocs) for root and all descendants."""
    try: root=psutil.Process(root_pid); procs=[root]+root.children(recursive=True)
    except psutil.Error: return (0,0,0)
    rss=pss=n=0
    for p in procs:
        try: rss+=p.memory_info().rss//1024; pss+=pss_kb(p.pid); n+=1
        except psutil.Error: pass
    return rss,pss,n

class Sampler(threading.Thread):
    """Samples process-tree RSS/PSS for one or several root pids every `dt` s; records peak of the SUM."""
    def __init__(s, pids_fn, dt=0.01):
        super().__init__(daemon=True); s.f=pids_fn; s.dt=dt; s.stop=False; s.peak_rss=s.peak_pss=s.peak_n=0; s.samples=0
    def run(s):
        while not s.stop:
            rss=pss=n=0
            for pid in s.f():
                a,b,c=tree_mem(pid); rss+=a; pss+=b; n+=c
            s.peak_rss=max(s.peak_rss,rss); s.peak_pss=max(s.peak_pss,pss); s.peak_n=max(s.peak_n,n); s.samples+=1
            time.sleep(s.dt)
    def finish(s): s.stop=True; s.join(1)

def tree_cpu_s(pid):
    try:
        p=psutil.Process(pid); procs=[p]+p.children(recursive=True); t=0.0
        for q in procs:
            try: c=q.cpu_times(); t+=c.user+c.system+c.children_user+c.children_system
            except psutil.Error: pass
        return t
    except psutil.Error: return 0.0

def descendants_alive(names=("obscura","obscura-worker","chrome","google-chrome")):
    out=[]
    for p in psutil.process_iter(["pid","name","cmdline","ppid"]):
        try:
            if p.info["name"] in names or any("bench-chrome-profile" in c or "obscura-bench" in c for c in (p.info["cmdline"] or [])): out.append(p.info["pid"])
        except psutil.Error: pass
    return out

def pct(xs,q):
    xs=sorted(xs); 
    if not xs: return None
    i=min(len(xs)-1,int(round(q*(len(xs)-1)))); return xs[i]
