import os, sys
os.environ["ALPHA_GEN_CAP"] = "41"   # 33 used before INT-01B + 8 allowed
from harness import *
b = boot()
from docket.infra.inference import preflight
report = preflight.require(b["ctx"].settings)          # before any request: model ids, provider, models held, canonical ledger
print("PREFLIGHT OK", json.dumps(report.details, default=str)[:400], flush=True)
Q = {k: v["question"] for k, v in QUESTIONS.items()}
cases = [("a019", Q["a019"], 1), ("a058", Q["a058"], 1), ("a049", Q["a049"], 1), ("a053", Q["a053"], 2),
         ("a059r", "By what percentage did Meridian's total revenue change from 2024 to 2023?", 1),
         ("a018n", "How much energy did Dunmore Flats generate in June?", 1)]
out = {}
for tag, q, allow in cases:
    r = ask(tag[:4], mode="real", allow=allow, question=q); r["tag"] = tag; out[tag] = r
    ref = r.get("refusal") or {}
    print(tag, "|", r.get("table_status"), "|", ref.get("code"), "|", (ref.get("message") or "")[:90], "|", (r.get("answer") or "")[:260].replace("\n", " / "),
          "| raw:", (r.get("raw_plan") or "")[:240], "| gens", [g[1] for g in r["gates"]], r.get("error") or "", r["seconds"], flush=True)
    json.dump(out, open("/tmp/claude-1000/s/007712336179/scratchpad/wp11/stage_int2.json", "w"), indent=1, default=str)
    if r.get("error") and any(k in r["error"] for k in ("InferenceConfig", "ModelNotFound", "Preflight", "Unavailable", "GenerationRefused")):
        print("STOP: configuration or infrastructure failure; batch ended", flush=True); break
