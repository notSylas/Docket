import sys, os, argparse, dataclasses, json
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
os.environ["DIR01_CASES"] = sys.argv[1]
import run_experiment as R
from docket.intelligence.tables import candidates as C
P = C.A2P; rep = dataclasses.replace
C.LOO_rowscan = rep(P, row_scan=False); C.LOO_affinity = rep(P, doc_affinity=False); C.LOO_instr = rep(P, instruction_words=False)
C.LOO_construction = rep(P, construction_fixes=False); C.LOO_repr = rep(P, year_propagation=False, aliases=False, qualifiers=False, captions=False)
for v in ("LOO_rowscan", "LOO_affinity", "LOO_instr", "LOO_construction", "LOO_repr"):
    out = f"{sys.argv[3]}/{sys.argv[1][:-5]}_{v}.jsonl"
    if os.path.exists(out): os.remove(out)
    R.cmd_replay(argparse.Namespace(work=sys.argv[2], out=out, variant=v, limit=32))
