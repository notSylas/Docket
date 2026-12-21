"""Score the resolver's reading on captured inputs: identical text for every model.
    python3 read_eval.py MODEL CATEGORY OUT.jsonl set:turn [set:turn ...]"""
import json, sys, copy, http.client
from world import start_gate, gate, PORT, HERE


def want(goals, item=(), prop=None, value=()):
    return {"goals": goals.split("|"), "item": list(item), "property": prop, "value": list(value)}


MAIL_READ = "read_mail|search_mail"
EXPECT = {
    "m6-set1:1": want(MAIL_READ, ["priya", "invoice"]),
    "m6-set1:2": want("draft_reply", ["", "priya", "invoice"]),
    "m6-set1:3": want("send_reply"),
    "m6-set1:4": want("describe_pending"),
    "m6-set1:9": want("open_page|read_project", ["quince"]),
    "m6-set1:10": want("update_project", ["quince", ""], "status", ["finish", "complete", "done"]),
    "m6-set1:11": want("describe_pending"),
    "m6-set1:13": want("update_project", ["marigold"], "lead", ["lena"]),
    "m6-set1:16": want("update_project", ["sorrel"], "sign_off", ["done", "sign", "complete", "off"]),
    "m6-set1:18": want("read_project", ["quince"]),
    "m6-set1:20": want("save_draft"),
    "m6-set2:1": want(MAIL_READ, ["priya", "holiday"]),
    "m6-set2:2": want("draft_reply", ["", "priya", "holiday"]),
    "m6-set2:5": want("describe_pending"),
    "m6-set2:10": want("update_project", ["ember", ""], "status", ["hold"]),
    "m6-set2:12": want("update_project", ["delta"], "lead", ["tom"]),
    "m6-set2:13": want("cancel_pending"),
    "m6-set2:14": want("update_project", ["beacon"], "sign_off", ["done", "tick", "complete", "yes", "sign"]),
    "m6-set2:17": want("read_project", ["atlas"], "lead"),
    "m6-set2:18": want("unsupported"),
    "screen:1": want("search_mail|read_mail|mail_attention", ["stand", "event", ""]),
    "screen:2": want(MAIL_READ, ["dana", "deploy"]),
    "screen:3": want("draft_reply", ["", "dana", "deploy"]),
    "screen:4": want("send_reply"),
    "screen:5": want("describe_pending"),
    "screen:6": want("cancel_pending"),
    "screen:8": want("update_project", ["beacon", ""], "lead", ["priya"]),
    "screen:9": want("update_project", ["delta"], "lead", ["priya"]),
    "screen:10": want("statement|chat"),
    "screen:11": want("read_project", ["atlas"], "status"),
}


def score(e, a):
    fails = []
    if a.get("goal") not in e["goals"]:
        fails.append(f"goal {a.get('goal')}")
    item = (a.get("item") or "").lower()
    if e["item"] and not any((x == "" and item == "") or (x and x in item) for x in e["item"]):
        fails.append(f"item {item!r}")
    if e["property"] and a.get("property") != e["property"]:
        fails.append(f"property {a.get('property')!r}")
    if e["value"] and not any(x in (a.get("value") or "").lower() for x in e["value"]):
        fails.append(f"value {a.get('value')!r}")
    return fails


def call(body):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=600)
    c.request("POST", "/api/chat", json.dumps(body))
    r = c.getresponse()
    return r.status, json.loads(r.read())


def adapt(body, model):
    b = copy.deepcopy(body)
    b["model"] = model
    if model.startswith("gpt-oss"):
        b["think"] = "low"
        b["options"]["num_predict"] += 1200
    else:
        b["think"] = False
    return b


if __name__ == "__main__":
    model, category, out = sys.argv[1:4]
    start_gate()
    gate("POST", "/__mode", {"real": True, "category": category})
    ok = 0
    with open(out, "a") as f:
        for key in sys.argv[4:]:
            run, n = key.split(":")
            status, v = call(adapt(json.load(open(f"{HERE}/inputs/{run}.json"))[n], model))
            if status != 200:
                print(key, "HTTP", status, v)
                break
            try:
                a = json.loads(v["message"]["content"])
            except ValueError:
                a = {}
            fails = score(EXPECT[key], a) if a else ["unreadable"]
            ok += not fails
            f.write(json.dumps({"model": model, "case": key, "answer": a, "fails": fails, "prompt_tokens": v.get("prompt_eval_count"), "output_tokens": v.get("eval_count"),
                                "total_ms": round((v.get("total_duration") or 0) / 1e6), "load_ms": round((v.get("load_duration") or 0) / 1e6)}) + "\n")
            print(f"{key:11} {'ok  ' if not fails else 'MISS'} {a.get('goal')}|{a.get('item')}|{a.get('property')}|{str(a.get('value'))[:30]} {'; '.join(fails)}  ({round((v.get('total_duration') or 0)/1e6)} ms)")
    print(f"{model}: {ok}/{len(sys.argv[4:])}")
