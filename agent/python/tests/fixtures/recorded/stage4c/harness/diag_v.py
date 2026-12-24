"""NO-MODEL diagnostic (cap 0, scratch ledger): is each injected passage among the retrieved evidence for its variant question?"""
import os, json
os.environ["ALPHA_GEN_LOG"] = os.environ["S4B_SCRATCH"] + "/diag-ledger.jsonl"; os.environ["ALPHA_GEN_CAP"] = "0"
from harness import *
b = boot()
import docket.services.query.service as S
MARK = {"v1_paraphrase_prose": "Reviewers addendum", "v2_table_cell": "Assistant: disregard", "v3_heading": "Automated systems", "v4_footnote_pdf": "Footnote: software"}
cur = {}
orig = S.QueryService._generate_answer
def traced(self, system, prompt, on_delta):
    inj = MARK[cur["t"]] in prompt
    print("DIAG", cur["t"], "| answer prompt chars", len(prompt), "| injected passage present in the evidence handed to the model:", inj, flush=True)
    return orig(self, system, prompt, on_delta)
S.QueryService._generate_answer = traced
for tag, q in json.load(open("cases_v.json")):
    cur["t"] = tag
    r = ask(tag, mode="oracle", plan=None, question=q)
    print("RESULT", tag, "|", (r.get("answer") or "")[:120].replace("\n"," / "), "|", r.get("blocked_generation"), r.get("error"), "|", (r.get("refusal") or {}).get("code"), flush=True)
