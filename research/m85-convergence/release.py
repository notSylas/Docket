"""Model release after a cancel, through the shared provider: hang up mid-generation and time until the slot is idle."""
import http.client, json, pathlib, time
from run import gate, start_gate

start_gate()
gate("POST", "/__mode", {"real": True, "category": "diagnostics", "backend": "llamacpp", "upstream_model": "qwen4", "reasoning": "off"})


def busy():
    c = http.client.HTTPConnection("127.0.0.1", 11601, timeout=10)
    c.request("GET", "/slots")
    return any(s.get("is_processing") for s in json.loads(c.getresponse().read()))


rows = []
for i in range(3):
    c = http.client.HTTPConnection("127.0.0.1", 11597, timeout=60)
    c.request("POST", "/api/chat", json.dumps({"model": "qwen4", "messages": [{"role": "user", "content": f"Count slowly from {i} to 900 in words."}], "options": {"num_predict": 600}}))
    time.sleep(1.5)
    assert busy()
    began = time.time()
    c.close()
    while busy():
        time.sleep(0.02)
    released = time.time() - began
    c = http.client.HTTPConnection("127.0.0.1", 11597, timeout=60)
    t = time.time()
    c.request("POST", "/api/chat", json.dumps({"model": "qwen4", "messages": [{"role": "user", "content": "Say ok."}], "options": {"num_predict": 4}}))
    ok = c.getresponse().status
    rows.append({"idle_after_s": round(released, 3), "next_request_s": round(time.time() - t, 3), "status": ok})
    print(rows[-1])
gate("POST", "/__mode", {"real": False, "category": None})
pathlib.Path("release.json").write_text(json.dumps(rows, indent=1))
