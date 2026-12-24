"""Real-model run, one attempt per question, kernel-alpha profile, real QueryService.ask. usage: run_real.py exposed|fixtures OUT.json
Ledger: canonical file, ALPHA_GEN_CAP=START+36 (START=76 for Stage 4b)."""
import os, sys
START = int(os.environ["S4B_START"])
os.environ["ALPHA_GEN_CAP"] = str(START + 36)
from harness import *
b = boot()
from docket.infra.inference import preflight
LEDGER = os.environ["ALPHA_GEN_LOG"]
def lines(): return sum(1 for l in open(LEDGER) if l.strip())
assert lines() >= START
report = preflight.require(b["ctx"].settings)
print("PREFLIGHT OK", json.dumps(report.details, default=str)[:300], flush=True)
which, outp = sys.argv[1], sys.argv[2]
if which == "exposed":
    cases = [(q, QUESTIONS[q]["question"]) for q in IDS]
else:
    cases = json.load(open(os.environ["S4_CASES"]))
out = {}
for tag, q in cases:
    if lines() - START >= 36:
        print("BUDGET REACHED; stopping", flush=True); break
    before = lines()
    r = ask(tag, mode="real", allow=3, question=q); r["tag"] = tag
    r["gens_ledger"] = lines() - before; r["ledger_range"] = [before + 1, lines()] if lines() > before else None
    out[tag] = r
    ref = r.get("refusal") or {}
    print(tag, "|", r.get("table_status"), "|", ref.get("code"), "|", r.get("answer_outcome"), "|", (r.get("answer") or "")[:200].replace("\n", " / "), "| gens", r["gens_ledger"], r.get("error") or r.get("blocked_generation") or "", r["seconds"], flush=True)
    json.dump(out, open(outp, "w"), indent=1, default=str)
    if r.get("error") and any(k in r["error"] for k in ("InferenceConfig", "ModelNotFound", "Preflight", "Unavailable", "GenerationRefused", "cap reached")):
        print("STOP: configuration or infrastructure failure; batch ended", flush=True); break
