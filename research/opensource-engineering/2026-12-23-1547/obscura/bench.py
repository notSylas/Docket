#!/usr/bin/env python3
"""Benchmark harness. Only loads http://127.0.0.1:18080 (synthetic corpus). Fresh temp profile for Chrome.
usage: bench.py --obscura BIN [--chrome /usr/bin/google-chrome] [--reps 5] [--out DIR] [--modes a,b,..]"""
import argparse, asyncio, json, os, shutil, signal, subprocess, sys, tempfile, threading, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
import psutil
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import *
from cdp import *

ap=argparse.ArgumentParser(); ap.add_argument("--obscura",required=True); ap.add_argument("--chrome",default="/usr/bin/google-chrome")
ap.add_argument("--reps",type=int,default=5); ap.add_argument("--out",default=os.path.join(os.path.dirname(os.path.abspath(__file__)),"raw"))
ap.add_argument("--modes",default="http,obscura_cli_html,obscura_cli_md,obscura_cli_render,chrome_cold,obscura_cdp,chrome_cdp")
ap.add_argument("--conc",default="1,4"); A=ap.parse_args()
os.makedirs(A.out,exist_ok=True)
TMP=tempfile.mkdtemp(prefix="obscura-bench-")
LIVE=set(); LIVE_LOCK=threading.Lock()
def live(): 
    with LIVE_LOCK: return list(LIVE)

CHROME_FLAGS=["--headless=new","--disable-gpu","--no-first-run","--no-default-browser-check","--disable-background-networking",
  "--disable-component-update","--disable-sync","--disable-extensions","--disable-breakpad","--mute-audio"]

def run_oneshot(cmd, timeout=60):
    """Run cmd, return (wall, cpu_s, rss_peak_kb, pss_peak_kb, nprocs_peak, stdout, rc). Samples the tree while running."""
    t0=time.perf_counter()
    p=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,start_new_session=True)
    with LIVE_LOCK: LIVE.add(p.pid)
    s=Sampler(lambda:[p.pid],0.002); s.start()
    out=[]; th=threading.Thread(target=lambda:out.append(p.stdout.read())); th.start()
    try:
        _,status,ru=os.wait4(p.pid,0) if False else (None,None,None)
        # use communicate-free wait with rusage
        pid,status,ru=os.wait4(p.pid,0)
    except Exception: ru=None; status=-1
    wall=time.perf_counter()-t0; th.join(); s.finish()
    with LIVE_LOCK: LIVE.discard(p.pid)
    try: os.killpg(p.pid,signal.SIGKILL)   # sweep stragglers of the group; counted below
    except Exception: pass
    cpu=(ru.ru_utime+ru.ru_stime) if ru else None; maxrss=ru.ru_maxrss if ru else None
    rc=os.waitstatus_to_exitcode(status) if status is not None and status!=-1 else -1
    return dict(wall=wall,cpu=cpu,maxrss=maxrss,rss=s.peak_rss,pss=s.peak_pss,nproc=s.peak_n,out=(out[0].decode("utf8","replace") if out else ""),rc=rc)

def md_cells(md):
    rows=[]
    for l in md.splitlines():
        l=l.strip()
        if l.startswith("|") and l.endswith("|"):
            cells=[c.strip() for c in l.strip("|").split("|")]
            if all(set(c)<=set("-: ") for c in cells): continue
            rows.append(cells)
    return rows
def check_md(page, md):
    t=TRUTH[page]
    if "tables" in t: return (md_cells(md)==t["tables"][0], f"cells {md_cells(md)}")
    if "li" in t: 
        ok=all(x in md for x in t["li"]); return (ok, "li missing" if not ok else "")
    if "fields" in t: return (True,"n/a")
    if t.get("compat_all_true"):
        import re; m=re.search(r"\{.*\}",md,re.S)
        try:
            r=json.loads(m.group(0)); f=[k for k,v in r.items() if v is not True]; return (len(r)>=20 and not f, f"fails {f}")
        except Exception: return (False,"compat unparsable")
    return (True,"")

REC=[]
def rec(**k): REC.append(k); return k

# ------------- one-shot modes
def cmd_for(mode,page,shot=None):
    url=f"{BASE}/{page}.html"
    if mode=="obscura_cli_html": return [A.obscura,"--allow-private-network","fetch","--quiet","--dump","html",url]
    if mode=="obscura_cli_md": return [A.obscura,"--allow-private-network","fetch","--quiet","--dump","markdown",url]
    if mode=="obscura_cli_render": return [A.obscura,"--allow-private-network","fetch","--quiet","--dump","html","--screenshot",shot,url]
    if mode=="chrome_cold":
        prof=tempfile.mkdtemp(prefix="bench-chrome-profile-",dir=TMP)
        extra=["--virtual-time-budget=2000"] if page in("fetch_json","js_compat") else []
        return [A.chrome,*CHROME_FLAGS,f"--user-data-dir={prof}",*extra,"--dump-dom",url], prof
    if mode=="http": return None
def oneshot_job(mode,conc,page,rep):
    if mode=="http":
        t0=time.perf_counter(); b=urllib.request.urlopen(f"{BASE}/{page}.html",timeout=10).read().decode(); w=time.perf_counter()-t0
        ok,d=check(page,b); return rec(mode=mode,conc=conc,page=page,rep=rep,wall=w,cpu=None,rss=None,pss=None,nproc=1,ok=ok,detail=d[:200])
    shot=os.path.join(TMP,f"s-{page}-{rep}-{threading.get_ident()}.png") if mode=="obscura_cli_render" else None
    c=cmd_for(mode,page,shot); prof=None
    if isinstance(c,tuple): c,prof=c
    r=run_oneshot(c)
    if mode=="obscura_cli_md": ok,d=check_md(page,r["out"])
    else: ok,d=check(page,r["out"])
    extra={}
    if shot: 
        try:
            from PIL import Image; im=Image.open(shot); extra=dict(shot_ok=True,shot_size=list(im.size),shot_colors=len(im.convert("RGB").getcolors(1<<20) or [])); os.unlink(shot)
        except Exception as e: extra=dict(shot_ok=False,shot_err=str(e)[:80])
    if prof: shutil.rmtree(prof,ignore_errors=True)
    return rec(mode=mode,conc=conc,page=page,rep=rep,wall=r["wall"],cpu=r["cpu"],rss=r["rss"],pss=r["pss"],maxrss=r["maxrss"],nproc=r["nproc"],rc=r["rc"],ok=(ok if mode!="obscura_cli_render" else bool(extra.get("shot_ok") and extra.get("shot_colors",0)>3)),checked_dom=(mode!="obscura_cli_render"),detail=d[:200],**extra)

def run_oneshot_mode(mode,conc):
    jobs=[(p,r) for r in range(A.reps) for p in PAGES]
    # whole-batch sampler (sum over concurrently live trees) and wall
    s=Sampler(live,0.01); s.start(); t0=time.perf_counter()
    with ThreadPoolExecutor(conc) as ex: list(ex.map(lambda j: oneshot_job(mode,conc,*j),jobs))
    wall=time.perf_counter()-t0; s.finish()
    rec(mode=mode,conc=conc,page="__batch__",rep=0,wall=wall,jobs=len(jobs),rss=s.peak_rss,pss=s.peak_pss,nproc=s.peak_n)

def startup(mode):
    """Startup: time for a trivial one-shot (about:blank for chrome; --version and a tiny local page for obscura)."""
    for i in range(A.reps):
        if mode=="obscura":
            r=run_oneshot([A.obscura,"--version"]); rec(mode="startup_obscura_version",conc=1,page="--version",rep=i,wall=r["wall"],rss=r["rss"],pss=r["pss"],maxrss=r["maxrss"],cpu=r["cpu"])
            r=run_oneshot([A.obscura,"fetch","--quiet","--dump","html","about:blank"]); rec(mode="startup_obscura_blank",conc=1,page="about:blank",rep=i,wall=r["wall"],rss=r["rss"],pss=r["pss"],maxrss=r["maxrss"],cpu=r["cpu"],rc=r["rc"])
        else:
            prof=tempfile.mkdtemp(prefix="bench-chrome-profile-",dir=TMP)
            r=run_oneshot([A.chrome,*CHROME_FLAGS,f"--user-data-dir={prof}","--dump-dom","about:blank"]); shutil.rmtree(prof,ignore_errors=True)
            rec(mode="startup_chrome_blank",conc=1,page="about:blank",rep=i,wall=r["wall"],rss=r["rss"],pss=r["pss"],maxrss=r["maxrss"],cpu=r["cpu"],rc=r["rc"])

# ------------- persistent CDP modes
def launch_obscura_serve(port):
    p=subprocess.Popen([A.obscura,"--allow-private-network","serve","--port",str(port),"--quiet"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
    t0=time.perf_counter()
    while True:
        try: v=http_json(f"http://127.0.0.1:{port}/json/version",1); break
        except Exception: time.sleep(0.005)
        if time.perf_counter()-t0>20: raise RuntimeError("serve not up")
    return p, time.perf_counter()-t0, v["webSocketDebuggerUrl"]
def launch_chrome(port):
    prof=tempfile.mkdtemp(prefix="bench-chrome-profile-",dir=TMP)
    p=subprocess.Popen([A.chrome,*CHROME_FLAGS,f"--user-data-dir={prof}",f"--remote-debugging-port={port}","about:blank"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
    t0=time.perf_counter()
    while True:
        try: v=http_json(f"http://127.0.0.1:{port}/json/version",1); break
        except Exception: time.sleep(0.005)
        if time.perf_counter()-t0>30: raise RuntimeError("chrome not up")
    return p, time.perf_counter()-t0, v["webSocketDebuggerUrl"], prof

async def cdp_worker(ws_url, jobs, mode, conc, shots):
    c=CDP(ws_url); await c.connect(); out=[]
    for page,rep in jobs:
        tid,sess=await new_page(c)
        try:
            nav,ext,html=await navigate_extract(c,sess,page,BASE,READY[page])
            ok,d=check(page,html)
            r=dict(mode=mode,conc=conc,page=page,rep=rep,nav=nav,extract=ext,wall=nav+ext,ok=ok,detail=d[:200])
            if shots and page in("static_table","js_table"):
                t0=time.perf_counter()
                try:
                    sh=await c.send("Page.captureScreenshot",{"format":"png"},sess,timeout=30)
                    import base64,io; from PIL import Image
                    raw=base64.b64decode(sh["data"]); im=Image.open(io.BytesIO(raw)); 
                    r.update(shot_s=time.perf_counter()-t0,shot_ok=True,shot_size=list(im.size),shot_colors=len(im.convert("RGB").getcolors(1<<20) or []))
                except Exception as e: r.update(shot_ok=False,shot_err=str(e)[:100],shot_s=time.perf_counter()-t0)
        except Exception as e:
            r=dict(mode=mode,conc=conc,page=page,rep=rep,ok=False,detail="EXC "+str(e)[:150])
        out.append(r)
        try: await c.send("Target.closeTarget",{"targetId":tid},timeout=10)
        except Exception: pass
    await c.close(); return out

def run_cdp_mode(mode,conc,port):
    if mode=="obscura_cdp": p,startup_s,ws=launch_obscura_serve(port); prof=None
    else: p,startup_s,ws,prof=launch_chrome(port)
    time.sleep(1.5); idle=tree_mem(p.pid); cpu0=tree_cpu_s(p.pid)
    rec(mode=mode,conc=conc,page="__startup__",rep=0,wall=startup_s,rss=idle[0],pss=idle[1],nproc=idle[2])
    jobs=[(pg,r) for r in range(A.reps) for pg in PAGES]
    # warm-up one load (not recorded) so caches exist; first-load cost recorded separately
    chunks=[jobs[i::conc] for i in range(conc)]
    s=Sampler(lambda:[p.pid],0.01); s.start(); t0=time.perf_counter()
    async def main(): return await asyncio.gather(*[cdp_worker(ws,ch,mode,conc,conc==1) for ch in chunks])
    res=asyncio.run(main()); wall=time.perf_counter()-t0; s.finish()
    for ch in res:
        for r in ch: rec(**r)
    cpu=tree_cpu_s(p.pid)-cpu0; time.sleep(1.0); after=tree_mem(p.pid)
    rec(mode=mode,conc=conc,page="__batch__",rep=0,wall=wall,jobs=len(jobs),cpu=cpu,rss=s.peak_rss,pss=s.peak_pss,nproc=s.peak_n,idle_after_rss=after[0],idle_after_pss=after[1],idle_before_rss=idle[0],idle_before_pss=idle[1])
    # teardown + orphan check
    pids=[p.pid]+[c.pid for c in psutil.Process(p.pid).children(recursive=True)]
    p.terminate()
    try: p.wait(5)
    except Exception: p.kill()
    time.sleep(0.8); left=[x for x in pids if psutil.pid_exists(x) and psutil.Process(x).status()!=psutil.STATUS_ZOMBIE]
    if left: 
        for x in left:
            try: os.kill(x,signal.SIGKILL)
            except Exception: pass
    rec(mode=mode,conc=conc,page="__teardown__",rep=0,orphans_after_sigterm=len(left),procs_in_tree=len(pids))
    if prof: shutil.rmtree(prof,ignore_errors=True)

def main():
    modes=A.modes.split(","); concs=[int(x) for x in A.conc.split(",")]
    if "startup" in modes: startup("obscura"); startup("chrome")
    for conc in concs:
        for m in modes:
            if m in("http","obscura_cli_html","obscura_cli_md","obscura_cli_render","chrome_cold"): run_oneshot_mode(m,conc); print("done",m,conc,flush=True)
            elif m in("obscura_cdp","chrome_cdp"): run_cdp_mode(m,conc,19222 if m=="obscura_cdp" else 19333); print("done",m,conc,flush=True)
    outp=os.path.join(A.out,"bench_records_%s.jsonl"%("_".join(modes)[:40]))
    with open(outp,"w") as f:
        for r in REC: f.write(json.dumps(r)+"\n")
    print("wrote",outp,len(REC))
try: main()
finally: shutil.rmtree(TMP,ignore_errors=True)
