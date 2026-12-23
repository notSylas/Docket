#!/usr/bin/env python3
"""MCP stdio test: initialize, tools/list, browser_navigate + browser_markdown on local synthetic page. Usage: mcp_test.py OBSCURA [--allow-private]"""
import subprocess, json, sys, time, os, signal
O=sys.argv[1]; allow="--allow-private" in sys.argv; slim="--slim" in sys.argv
cmd=[O]+(["--allow-private-network"] if allow else [])+["mcp"]+(["--slim"] if slim else [])
p=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,start_new_session=True)
_id=[0]
def call(method,params=None,notify=False):
    _id[0]+=1; m={"jsonrpc":"2.0","method":method,"params":params or {}}
    if not notify: m["id"]=_id[0]
    t0=time.perf_counter(); p.stdin.write(json.dumps(m)+"\n"); p.stdin.flush()
    if notify: return None,0
    line=p.stdout.readline(); return json.loads(line), time.perf_counter()-t0
out={"cmd":cmd}
t0=time.perf_counter(); r,dt=call("initialize",{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"bench","version":"0"}}); out["init_ms"]=round(dt*1000,1); out["server_info"]=r.get("result",{}).get("serverInfo"); out["protocol"]=r.get("result",{}).get("protocolVersion")
call("notifications/initialized",notify=True)
r,dt=call("tools/list"); tools=[t["name"] for t in r["result"]["tools"]]; out["tools"]=tools; out["n_tools"]=len(tools)
def tool(name,args):
    r,dt=call("tools/call",{"name":name,"arguments":args}); res=r.get("result") or {}
    txt="".join(c.get("text","") for c in res.get("content",[]) if c.get("type")=="text")
    return dict(ms=round(dt*1000,1),isError=res.get("isError",False),text=txt[:700],err=r.get("error"))
out["navigate_static_table"]=tool("browser_navigate",{"url":"http://127.0.0.1:18080/static_table.html"})
out["markdown"]=tool("browser_markdown",{})
out["navigate_js_table"]=tool("browser_navigate",{"url":"http://127.0.0.1:18080/js_table.html"})
out["markdown_js_table"]=tool("browser_markdown",{})
out["navigate_169"]=tool("browser_navigate",{"url":"http://169.254.169.254/latest/meta-data/"})
out["navigate_file"]=tool("browser_navigate",{"url":"file:///etc/hostname"})
out["evaluate_exposed"]=tool("browser_evaluate",{"expression":"document.title"})
out["get_cookies_exposed"]=tool("browser_get_cookies",{})
rss=sum(int(l.split()[1]) for l in open(f"/proc/{p.pid}/smaps_rollup") if l.startswith("Pss:")) if os.path.exists(f"/proc/{p.pid}/smaps_rollup") else None
out["pss_kb"]=rss
p.stdin.close(); 
try: p.wait(5); out["exit_on_stdin_close"]=p.returncode
except Exception: out["exit_on_stdin_close"]="hung"; os.killpg(p.pid,signal.SIGKILL)
out["stderr_head"]=p.stderr.read()[:300]
print(json.dumps(out,indent=1))
