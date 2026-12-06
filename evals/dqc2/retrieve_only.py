"""Print what retrieval alone returns for a question (no generative call)."""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import devsetup
h = devsetup.setup(sys.argv[1])
spec = {q["id"]: q for q in json.loads((HERE.parent / "dqc1" / "spec.json").read_text())["questions"]}
ctx, _ = h.make_context()
svc = h.build_services(ctx, ["dqc1"])["dqc1"]
q = spec[sys.argv[2]]["question"]
out = svc._hybrid(q, None, None)
for i, r in enumerate(out, 1):
    ev = ctx.resolver.resolve(r.chunk_id)
    t = ev.text
    print(i, ev.source_display_name.rsplit("/", 1)[-1][:40], len(t), "MARK" if "crossed out" in t else "", "|", t[:70].replace("\n", " "))
