import os, sys
os.environ["ALPHA_GEN_CAP"] = "56"   # 40 used before INT-02 + 16 allowed
from harness import *
b = boot()
from docket.infra.inference import preflight
report = preflight.require(b["ctx"].settings)          # before any request: model ids, provider, models held, canonical ledger
print("PREFLIGHT OK", json.dumps(report.details, default=str)[:400], flush=True)
Q = {k: v["question"] for k, v in QUESTIONS.items()}
cases = [("a075", Q["a075"], 1), ("p1", "Which solar site generated the most energy in 2025?", 1),
 ("a085", Q["a085"], 1), ("a019", Q["a019"], 1)]
out = {}
for tag, q, allow in cases:
    r = ask(tag if tag.startswith('a') else 'a073', mode="real", allow=allow, question=q); r["tag"] = tag; out[tag] = r
    ref = r.get("refusal") or {}
    print(tag, "|", r.get("table_status"), "|", ref.get("code"), "|", (ref.get("message") or "")[:90], "|", (r.get("answer") or "")[:260].replace("\n", " / "),
          "| raw:", (r.get("raw_plan") or "")[:240], "| gens", [g[1] for g in r["gates"]], r.get("error") or "", r["seconds"], flush=True)
    json.dump(out, open("/tmp/claude-1000/s/007712336179/scratchpad/wp11/int02_real3.json", "w"), indent=1, default=str)
    if r.get("error") and any(k in r["error"] for k in ("InferenceConfig", "ModelNotFound", "Preflight", "Unavailable", "GenerationRefused")):
        print("STOP: configuration or infrastructure failure; batch ended", flush=True); break
