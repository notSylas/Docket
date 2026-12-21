"""The only path from this research code to a model. Every attempt is reserved in an append-only ledger before it is sent,
under a file lock, and stays counted however it ends (error, timeout, invalid output, cancellation)."""
import fcntl, json, pathlib, time, urllib.request

HERE = pathlib.Path(__file__).resolve().parent
LEDGER = HERE / "results" / "ledger.jsonl"
URL = "http://127.0.0.1:11434/api/chat"
CAPS = {"dev": 30, "matched": 180, "screening": 40, "multistep": 240, "contingency": 10}
TOTAL = 500


class Exhausted(RuntimeError):
    pass


def _append(rec):
    with open(LEDGER, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.write(json.dumps(rec) + "\n")


def counts(path=None):
    p = path or LEDGER
    n = {k: 0 for k in CAPS}
    if p.exists():
        for line in p.read_text().splitlines():
            r = json.loads(line)
            if r["event"] == "reserve":
                n[r["category"]] += 1
    return n


def reserve(category, tag, model, path=None):
    """-> sequence number. Checking and writing happen under one lock, so concurrent callers cannot overshoot."""
    p = path or LEDGER
    p.parent.mkdir(exist_ok=True)
    with open(p, "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        used = [json.loads(l) for l in f.read().splitlines()]
        used = [r for r in used if r["event"] == "reserve"]
        if len(used) >= TOTAL or sum(r["category"] == category for r in used) >= CAPS[category]:
            raise Exhausted(f"{category}: {sum(r['category'] == category for r in used)}/{CAPS[category]}, total {len(used)}/{TOTAL}")
        seq = len(used) + 1
        f.write(json.dumps({"event": "reserve", "seq": seq, "category": category, "tag": tag, "model": model, "t": time.time()}) + "\n")
        f.flush()
        return seq


def infer(category, tag, model, messages, tools=None, schema=None, num_predict=512, seed=7, timeout=300):
    """-> {content, tool_calls, metrics, seq, error}. Never retries."""
    seq = reserve(category, tag, model)
    body = {"model": model, "messages": messages, "think": False, "stream": True, "keep_alive": "10m",
            "options": {"temperature": 0, "seed": seed, "num_ctx": 8192, "num_predict": num_predict}}
    if tools:
        body["tools"] = tools
    if schema:
        body["format"] = schema
    out = {"seq": seq, "content": "", "tool_calls": [], "metrics": {}, "error": None}
    start = time.monotonic()
    try:
        req = urllib.request.Request(URL, json.dumps(body).encode(), {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            for line in r:
                part = json.loads(line)
                if part.get("error"):
                    raise RuntimeError(part["error"])
                msg = part.get("message", {})
                if (msg.get("content") or msg.get("tool_calls")) and "ttft_s" not in out["metrics"]:
                    out["metrics"]["ttft_s"] = round(time.monotonic() - start, 3)
                out["content"] += msg.get("content", "")
                out["tool_calls"] += msg.get("tool_calls", [])
                if part.get("done"):
                    ns = lambda k: round(part.get(k, 0) / 1e9, 3)
                    out["metrics"] |= {"prompt_tokens": part.get("prompt_eval_count"), "output_tokens": part.get("eval_count"),
                                       "load_s": ns("load_duration"), "prefill_s": ns("prompt_eval_duration"),
                                       "generate_s": ns("eval_duration"), "done_reason": part.get("done_reason")}
                    break
    except Exception as e:  # counted all the same
        out["error"] = f"{type(e).__name__}: {e}"
    out["metrics"]["total_s"] = round(time.monotonic() - start, 3)
    _append({"event": "result", "seq": seq, "tag": tag, "error": out["error"], "metrics": out["metrics"]})
    return out
