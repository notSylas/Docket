"""Minimal raw CDP client over websockets (sync wrapper on asyncio loop)."""
import asyncio, json, time, urllib.request, websockets

class CDP:
    def __init__(self, url): self.url=url; self.id=0; self.pending={}; self.events=[]; self.waiters=[]
    async def connect(self):
        self.ws=await websockets.connect(self.url, max_size=64*1024*1024, ping_interval=None)
        self.task=asyncio.create_task(self._reader())
    async def _reader(self):
        try:
            async for m in self.ws:
                d=json.loads(m)
                if "id" in d and d["id"] in self.pending: self.pending.pop(d["id"]).set_result(d)
                else:
                    self.events.append(d)
                    for w in list(self.waiters):
                        if w[0]==d.get("method") and (w[2] is None or d.get("sessionId")==w[2]): w[1].set_result(d); self.waiters.remove(w)
        except Exception: pass
    async def send(self, method, params=None, session=None, timeout=30):
        self.id+=1; i=self.id; msg={"id":i,"method":method,"params":params or {}}
        if session: msg["sessionId"]=session
        fut=asyncio.get_event_loop().create_future(); self.pending[i]=fut
        await self.ws.send(json.dumps(msg))
        d=await asyncio.wait_for(fut, timeout)
        if "error" in d: raise RuntimeError(f"{method}: {d['error']}")
        return d.get("result",{})
    def wait_event(self, method, session=None):
        fut=asyncio.get_event_loop().create_future(); self.waiters.append((method,fut,session)); return fut
    async def close(self):
        try: await self.ws.close()
        except Exception: pass

def http_json(url, timeout=5):
    return json.load(urllib.request.urlopen(url, timeout=timeout))

async def new_page(c, url="about:blank"):
    r=await c.send("Target.createTarget",{"url":url}); tid=r["targetId"]
    a=await c.send("Target.attachToTarget",{"targetId":tid,"flatten":True}); return tid,a["sessionId"]

async def navigate_extract(c, session, page, base, ready_js, timeout=15):
    """Navigate, wait until page-specific readiness predicate holds, then pull outerHTML. Returns (nav_s, extract_s, html)."""
    t0=time.perf_counter()
    await c.send("Page.navigate",{"url":f"{base}/{page}.html"},session,timeout=timeout)
    deadline=t0+timeout
    while True:
        r=await c.send("Runtime.evaluate",{"expression":f"(()=>{{try{{return !!({ready_js})}}catch(e){{return false}}}})()","returnByValue":True},session,timeout=timeout)
        if r.get("result",{}).get("value") is True: break
        if time.perf_counter()>deadline: break
        await asyncio.sleep(0.005)
    t1=time.perf_counter()
    r=await c.send("Runtime.evaluate",{"expression":"document.documentElement.outerHTML","returnByValue":True},session,timeout=timeout)
    t2=time.perf_counter()
    return t1-t0, t2-t1, r["result"]["value"]
