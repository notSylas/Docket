import asyncio,sys,time,subprocess,psutil,json
sys.path.insert(0,sys.argv[2]); from cdp import *
O=sys.argv[1]
async def main():
    p=subprocess.Popen([O,"--allow-private-network","serve","--port","19450"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    for _ in range(300):
        try: ws=http_json("http://127.0.0.1:19450/json/version",1)["webSocketDebuggerUrl"];break
        except Exception: time.sleep(0.01)
    c=CDP(ws); await c.connect(); tid,s=await new_page(c)
    # websocket stub check against closed port
    r=await c.send("Runtime.evaluate",{"expression":"new Promise(r=>{const w=new WebSocket('ws://127.0.0.1:1/x');w.onopen=()=>r('open');w.onerror=()=>r('error');w.onclose=()=>r('close');setTimeout(()=>r('timeout'),3000)})","awaitPromise":True,"returnByValue":True},s)
    print("ws to closed port 127.0.0.1:1 ->",r["result"].get("value"))
    await c.send("Page.navigate",{"url":"http://127.0.0.1:18080/loop_sync.html"},s)
    pr=psutil.Process(p.pid); t0=time.time()
    for i in range(8):
        await asyncio.sleep(5); print(f"t+{int(time.time()-t0)}s cpu%={pr.cpu_percent(interval=0.3)} threads={pr.num_threads()}")
    try:
        r=await c.send("Runtime.evaluate",{"expression":"1+1","returnByValue":True},s,timeout=10); print("eval after 40s:",r)
    except Exception as e: print("eval after 40s EXC",str(e)[:80])
    p.terminate(); p.wait(5)
asyncio.run(main())
