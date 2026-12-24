"""The earlier computational oracle and its negative controls, optionally with period binding: oracle_run.py on|off (no model call)."""
import json, pathlib, runpy, sys
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path += [str(ROOT / "evals/dqc2"), str(ROOT / "backend/src")]
from docket.intelligence.tables import query as tq
if sys.argv[1] == "on":
    init = tq.TableQuery.__init__
    tq.TableQuery.__init__ = lambda self, *a, **k: init(self, *a, **{**k, "period_binding": True})
lib = str(ROOT / "voice-rd/data/dqc2lib")
for name in ("oracle_replay", "oracle_controls"):
    out = ROOT / f"voice-rd/results/{name}_{sys.argv[1]}.json"
    sys.argv[1:], mode = [lib, str(out)], sys.argv[1]
    try:
        runpy.run_path(str(ROOT / f"evals/dqc2/{name}.py"), run_name="__main__")
    finally:
        sys.argv[1:] = [mode]
