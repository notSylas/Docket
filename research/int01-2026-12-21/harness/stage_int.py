import os
os.environ["ALPHA_GEN_CAP"] = "33"   # 17 used before INT-01 + 16 allowed
from harness import *
Q = dict(QUESTIONS and {k: v["question"] for k, v in QUESTIONS.items()})
cases = [("a018", Q["a018"]), ("a059", Q["a059"]), ("a038", Q["a038"])]
out = {}
for tag, q in cases:
    r = ask(tag[:4], mode="real", allow=1, question=q); r["tag"] = tag
    out[tag] = r
    ref = r.get("refusal") or {}
    print(tag, "|", r.get("table_status"), "|", ref.get("code"), "|", (ref.get("message") or "")[:70], "|", (r.get("answer") or "")[:230].replace("\n", " / "),
          "| raw:", (r.get("raw_plan") or "")[:260], "| gens", [g[1] for g in r["gates"]], r.get("error") or "", r["seconds"], flush=True)
    json.dump(out, open("/tmp/claude-1000/s/007712336179/scratchpad/wp11/stage_int.json", "w"), indent=1, default=str)
