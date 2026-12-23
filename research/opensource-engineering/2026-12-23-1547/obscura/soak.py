#!/usr/bin/env python3
"""Memory-growth soak: N sequential page loads (6 corpus pages round-robin, new target per load, closed after) on one persistent process. Records tree PSS every 50 loads."""
import asyncio, json, os, subprocess, sys, tempfile, time, shutil
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cdp import *; from common import *
O=sys.argv[1]; N=int(sys.argv[2]) if len(sys.argv)>2 else 600
async def run(kind):
    if kind=="obscura":
        p=subprocess.Popen([O,"--allow-private-network","serve","--port","19451"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True); port=19451; prof=None
    else:
        prof=tempfile.mkdtemp(prefix="bench-chrome-profile-")
        p=subprocess.Popen(["/usr/bin/google-chrome","--headless=new","--disable-gpu","--no-first-run","--disable-background-networking",f"--user-data-dir={prof}","--remote-debugging-port=19452","about:blank"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True); port=19452
    for _ in range(600):
        try: ws=http_json(f"http://127.0.0.1:{port}/json/version",1)["webSocketDebuggerUrl"]; break
        except Exception: time.sleep(0.02)
    time.sleep(1); c=CDP(ws); await c.connect(); pts=[]; lat=[]; bad=0
    pts.append((0,)+tree_mem(p.pid)[:2])
    for i in range(1,N+1):
        pg=PAGES[i%len(PAGES)]; tid,s=await new_page(c)
        nav,ext,html=await navigate_extract(c,s,pg,BASE,READY[pg]); lat.append(nav+ext)
        if not check(pg,html)[0]: bad+=1
        await c.send("Target.closeTarget",{"targetId":tid})
        if i%100==0: time.sleep(0.3); pts.append((i,)+tree_mem(p.pid)[:2])
    await c.close(); p.terminate()
    try: p.wait(5)
    except Exception: p.kill()
    if prof: shutil.rmtree(prof,ignore_errors=True)
    q=lambda xs,f:sorted(xs)[int(f*(len(xs)-1))]
    return {"loads":N,"incorrect":bad,"pss_rss_kb_at_loads":[{"loads":a,"rss_kb":b,"pss_kb":cc} for a,b,cc in pts],"lat_ms_first100_p50":round(q(lat[:100],.5)*1000,2),"lat_ms_last100_p50":round(q(lat[-100:],.5)*1000,2)}
out={}
for k in ("obscura","chrome"): out[k]=asyncio.run(run(k))
print(json.dumps(out,indent=1))
