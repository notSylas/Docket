"""Settings, the local model, the outbound audit log."""
import datetime, fcntl, json, os, pathlib, threading, time, tomllib, http.client, urllib.parse

ROOT = pathlib.Path(__file__).resolve().parents[1]
CONFIG = tomllib.loads((ROOT / "kivon/kivon.toml").read_text())
# The launcher exports the configured answer model (env, else the saved settings); the file's name is only the fallback.
CONFIG["model"]["name"] = os.environ.get("DOCKET_GEN_MODEL") or CONFIG["model"]["name"]
AUDIT = ROOT / "data/kivon/outbound.jsonl"
_lock = threading.Lock()


class Cancelled(Exception):
    pass


def check(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled


def now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def audit(purpose: str, destination: str, sent: str):
    """Every request that can leave the machine is written here before it is made."""
    AUDIT.parent.mkdir(parents=True, exist_ok=True)
    with _lock, AUDIT.open("a") as f:
        f.write(json.dumps({"time": now(), "purpose": purpose, "destination": destination, "sent": sent}) + "\n")


def count_generation(source: str) -> None:
    """One line per model call in the launcher's shared log (the worker writes to the same file), refused beyond the cap.
    ALPHA_GEN_CAP unset means no cap; 0 means no call may be made."""
    log, cap = os.environ.get("ALPHA_GEN_LOG"), os.environ.get("ALPHA_GEN_CAP", "").strip()
    if not log:
        if cap == "0":
            raise RuntimeError("generation cap reached")
        return
    with open(log, "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        n = sum(1 for line in f if line.strip())
        if cap and n >= int(cap):
            raise RuntimeError("generation cap reached")
        f.write(json.dumps({"n": n + 1, "t": time.time(), "model": CONFIG["model"]["name"], "source": source}) + "\n")


def llm(messages, schema=None, cancel=None, num_predict=600) -> str:
    """The local Ollama model. Streams so that a cancel closes the request and stops generation."""
    u = urllib.parse.urlsplit(CONFIG["model"]["ollama_url"])
    body = {"model": CONFIG["model"]["name"], "messages": messages, "think": False, "stream": True,
            "options": {"temperature": 0, "num_predict": num_predict, "num_ctx": 8192}}
    if schema:
        body["format"] = schema
    count_generation("gateway-route" if schema else "gateway-reply")
    c = http.client.HTTPConnection(u.hostname, u.port, timeout=120)
    try:
        # Counted just above (whatever port is configured), so the environment's guard must not count it again.
        c.request("POST", "/api/chat", json.dumps(body), {"Content-Type": "application/json", "X-Docket-Counted": "1"})
        r = c.getresponse()
        if r.status != 200:
            raise RuntimeError(f"local model refused: {r.status}")
        out = []
        for line in r:
            check(cancel)
            part = json.loads(line)
            out.append(part.get("message", {}).get("content", ""))
            if part.get("done"):
                break
        return "".join(out).strip()
    finally:
        c.close()


def keep_warm(minutes: int, stop: threading.Event) -> threading.Thread:
    """Keeps the local model resident so the first spoken question is not a cold load (measured: Ollama unloads after 5 idle minutes).
    It sends an EMPTY request that loads or refreshes the model's residency; no prompt is run and no answer is produced. After the
    first load it refreshes only while the model is still loaded, so a model you unloaded on purpose is not pulled back in."""
    u = urllib.parse.urlsplit(CONFIG["model"]["ollama_url"])
    name = CONFIG["model"]["name"]

    def call(method, path, body=None):
        c = http.client.HTTPConnection(u.hostname, u.port, timeout=60)
        try:
            c.request(method, path, json.dumps(body) if body else None, {"Content-Type": "application/json"})
            r = c.getresponse()
            return r.status, json.loads(r.read() or b"{}")
        finally:
            c.close()

    def loop():
        first = True
        while not stop.is_set():
            try:
                loaded = first or any(m.get("name") == name for m in call("GET", "/api/ps")[1].get("models", []))
                if loaded:
                    call("POST", "/api/generate", {"model": name, "prompt": "", "keep_alive": f"{minutes}m"})
            except (OSError, ValueError):
                pass                                    # Ollama not running: nothing to keep warm
            first = False
            stop.wait(max(30, minutes * 60 / 3))

    t = threading.Thread(target=loop, name="keep-warm", daemon=True)
    t.start()
    return t
