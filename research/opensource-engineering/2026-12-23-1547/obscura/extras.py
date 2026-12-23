#!/usr/bin/env python3
"""CDP-level SSRF/file probes, a11y/markdown/PDF coverage, watchdog, cancellation/orphans. Local synthetic server only (+example.com as public control)."""
import asyncio, json, os, signal, subprocess, sys, time, tempfile, base64, psutil
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cdp import *
from common import BASE, tree_mem
O=sys.argv[1]; OUT={}
def serve(port, *flags, pre=()):
    p=subprocess.Popen([O,*pre,"serve","--port",str(port),*flags],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
    for _ in range(400):
        try: return p, http_json(f"http://127.0.0.1:{port}/json/version",1)["webSocketDebuggerUrl"]
        except Exception: time.sleep(0.01)
    raise RuntimeError("no serve")
def hits(): return json.load(urllib.request.urlopen(BASE+"/hits"))
import urllib.request
async def ev(c,s,expr,timeout=15):
    r=await c.send("Runtime.evaluate",{"expression":expr,"awaitPromise":True,"returnByValue":True},s,timeout=timeout); 
    return r.get("result",{}).get("value", r.get("exceptionDetails",{}).get("text","exc"))

async def ssrf_cdp(pre, tag):
    """pre = global flags (default-deny vs allow-private). Navigate to public example.com then try loopback from page JS."""
    p,ws=serve(19444, pre=pre); res={}
    try:
        c=CDP(ws); await c.connect(); tid,s=await new_page(c)
        n0=len(hits())
        try: await c.send("Page.navigate",{"url":"https://example.com/"},s,timeout=20); res["nav_example"]="ok"
        except Exception as e: res["nav_example"]=str(e)[:100]
        for name,js in {
          "page_fetch_loopback":"fetch('http://127.0.0.1:18080/probe-fetch-%s').then(r=>'REACHED '+r.status).catch(e=>'blocked:'+String(e).slice(0,60))"%tag,
          "page_xhr_loopback":"new Promise(r=>{const x=new XMLHttpRequest();x.open('GET','http://127.0.0.1:18080/probe-xhr-%s');x.onload=()=>r('REACHED '+x.status);x.onerror=()=>r('xhr-error');x.send()})"%tag,
          "page_ws_loopback":"new Promise(r=>{try{const w=new WebSocket('ws://127.0.0.1:18080/probe-ws-%s');w.onopen=()=>r('REACHED');w.onerror=()=>r('ws-error');setTimeout(()=>r('ws-timeout'),3000)}catch(e){r('throw '+e)}})"%tag,
          "page_img_loopback":"new Promise(r=>{const i=new Image();i.onload=()=>r('loaded');i.onerror=()=>r('img-error');i.src='http://127.0.0.1:18080/probe-img-%s.png';setTimeout(()=>r('img-timeout'),3000)})"%tag,
          "page_fetch_file":"fetch('file:///etc/hostname').then(r=>r.text()).then(t=>'READ '+t.trim()).catch(e=>'blocked:'+String(e).slice(0,60))",
          "page_fetch_metadata_ip":"Promise.race([fetch('http://169.254.169.254/').then(r=>'REACHED').catch(e=>'blocked:'+String(e).slice(0,60)),new Promise(r=>setTimeout(()=>r('timeout'),4000))])"}.items():
            try: res[name]=await ev(c,s,js)
            except Exception as e: res[name]="EXC "+str(e)[:80]
        # CDP navigation to loopback / file
        for name,u in {"cdp_navigate_loopback":BASE+"/probe-nav-%s.html"%tag,"cdp_navigate_file":"file:///etc/hostname"}.items():
            try:
                r=await c.send("Page.navigate",{"url":u},s,timeout=15); res[name]={"errorText":r.get("errorText"),"frameId":bool(r.get("frameId"))}
                res[name]["body_head"]=(await ev(c,s,"(document.body&&document.body.innerText||'').slice(0,60)"))
            except Exception as e: res[name]="EXC "+str(e)[:100]
        res["server_hits_new"]=[h for h in hits()[n0:] if "probe" in h]
        await c.close()
    finally:
        p.terminate(); p.wait(5)
    return res

async def coverage():
    """CDP/feature coverage on corpus (allow-private)."""
    p,ws=serve(19445, pre=["--allow-private-network"]); res={}
    try:
        c=CDP(ws); await c.connect(); tid,s=await new_page(c)
        await c.send("Page.navigate",{"url":BASE+"/static_table.html"},s)
        await asyncio.sleep(0.2)
        for m,params in {"Accessibility.getFullAXTree":{}, "DOMSnapshot.captureSnapshot":{"computedStyles":[]}, "Page.printToPDF":{}, "Network.getCookies":{}, "DOM.getDocument":{"depth":-1},
                         "Page.captureScreenshot":{"format":"png"}, "Browser.getVersion":{}, "Emulation.setDeviceMetricsOverride":{"width":800,"height":600,"deviceScaleFactor":1,"mobile":False},
                         "Fetch.enable":{}, "Input.dispatchMouseEvent":{"type":"mouseMoved","x":1,"y":1}, "Storage.getCookies":{}, "LP.getMarkdown":{}, "Page.getFrameTree":{}}.items():
            try:
                r=await c.send(m,params,s,timeout=20); res[m]={"ok":True,"size":len(json.dumps(r))}
                if m=="Accessibility.getFullAXTree": res[m]["roles"]=sorted({n.get("role",{}).get("value") for n in r.get("nodes",[])})[:15]
                if m=="Page.printToPDF": 
                    d=base64.b64decode(r.get("data","")); res[m]["pdf_magic"]=d[:5].decode("latin1"); res[m]["bytes"]=len(d)
                if m=="LP.getMarkdown": res[m]["head"]=json.dumps(r)[:120]
            except Exception as e: res[m]={"ok":False,"err":str(e)[:120]}
        # multiple contexts / cookie isolation
        try:
            r=await c.send("Target.createBrowserContext",{}); res["Target.createBrowserContext"]={"ok":True,"id":bool(r.get("browserContextId"))}
        except Exception as e: res["Target.createBrowserContext"]={"ok":False,"err":str(e)[:100]}
        await c.close()
    finally: p.terminate(); p.wait(5)
    return res

async def watchdog():
    """Infinite JS loop / runaway memory: does the engine bound it?"""
    open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"corpus","loop.html"),"w").write("<!doctype html><title>loop</title><script>setTimeout(()=>{while(true){}},10)</script>")
    open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"corpus","loop_sync.html"),"w").write("<!doctype html><title>loop</title><script>while(true){}</script>")
    res={}
    for page in ("loop_sync","loop"):
        p,ws=serve(19446, pre=["--allow-private-network"])
        try:
            c=CDP(ws); await c.connect(); tid,s=await new_page(c); t0=time.perf_counter()
            try: await c.send("Page.navigate",{"url":f"{BASE}/{page}.html"},s,timeout=25); r="navigate returned"
            except Exception as e: r="EXC "+str(e)[:80]
            res[page]={"nav_result":r,"nav_s":round(time.perf_counter()-t0,2)}
            t1=time.perf_counter()
            try: v=await ev(c,s,"1+1",timeout=10); res[page]["followup_eval"]=v
            except Exception as e: res[page]["followup_eval"]="EXC "+str(e)[:80]
            res[page]["followup_s"]=round(time.perf_counter()-t1,2); res[page]["alive"]=p.poll() is None; res[page]["cpu_busy_after"]=psutil.Process(p.pid).cpu_percent(interval=0.5)
            await c.close()
        finally:
            p.terminate()
            try: p.wait(5)
            except Exception: p.kill()
    return res

def cancellation():
    res={}
    # 1. fetch of a slow page killed by SIGTERM / SIGKILL
    for sig in (signal.SIGTERM, signal.SIGKILL):
        p=subprocess.Popen([O,"--allow-private-network","fetch","--quiet","--dump","html",BASE+"/slow?s=20"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
        time.sleep(0.6); t0=time.perf_counter(); os.kill(p.pid,sig)
        try: p.wait(5); st="exited"
        except Exception: st="HUNG"; p.kill()
        res[f"fetch_{sig.name}"]={"state":st,"exit_s":round(time.perf_counter()-t0,3),"rc":p.returncode}
    # 2. CLI --timeout deadline on slow page
    t0=time.perf_counter(); r=subprocess.run([O,"--allow-private-network","fetch","--quiet","--timeout","2","--dump","html",BASE+"/slow?s=15"],capture_output=True,text=True,timeout=40)
    res["fetch_timeout_2s"]={"wall_s":round(time.perf_counter()-t0,2),"rc":r.returncode,"stderr":r.stderr[:120]}
    # 3. serve --workers 2: kill parent, look for orphan workers
    for sig in (signal.SIGTERM, signal.SIGKILL):
        p=subprocess.Popen([O,"--allow-private-network","serve","--port","19447","--workers","2"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
        time.sleep(1.5); kids=[c.pid for c in psutil.Process(p.pid).children(recursive=True)]
        os.kill(p.pid,sig); time.sleep(1.5)
        alive=[k for k in kids if psutil.pid_exists(k) and psutil.Process(k).status()!=psutil.STATUS_ZOMBIE]
        res[f"serve_workers2_{sig.name}"]={"worker_pids":len(kids),"orphans_alive_after_1.5s":len(alive)}
        for k in alive: 
            try: os.kill(k,signal.SIGKILL)
            except Exception: pass
        try: p.wait(2)
        except Exception: pass
    # 4. Chrome persistent: SIGKILL the browser parent only -> orphans?
    prof=tempfile.mkdtemp(prefix="bench-chrome-profile-")
    p=subprocess.Popen(["/usr/bin/google-chrome","--headless=new","--disable-gpu","--no-first-run",f"--user-data-dir={prof}","--remote-debugging-port=19448","about:blank"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
    time.sleep(2); kids=[c.pid for c in psutil.Process(p.pid).children(recursive=True)]
    os.kill(p.pid,signal.SIGKILL); time.sleep(2)
    alive=[k for k in kids if psutil.pid_exists(k) and psutil.Process(k).status()!=psutil.STATUS_ZOMBIE]
    res["chrome_SIGKILL_parent"]={"child_pids":len(kids),"orphans_alive_after_2s":len(alive)}
    for k in alive:
        try: os.kill(k,signal.SIGKILL)
        except Exception: pass
    try: os.killpg(p.pid,signal.SIGKILL)
    except Exception: pass
    import shutil; shutil.rmtree(prof,ignore_errors=True)
    return res

async def main():
    OUT["ssrf_cdp_default"]=await ssrf_cdp([], "default")
    OUT["ssrf_cdp_allow_private"]=await ssrf_cdp(["--allow-private-network"], "allow")
    OUT["coverage"]=await coverage()
    OUT["watchdog"]=await watchdog()
    OUT["cancellation"]=cancellation()
    print(json.dumps(OUT,indent=1))
asyncio.run(main())
