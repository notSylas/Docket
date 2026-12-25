"""The helper resolves a target only in the same process and under the same windows (SAF-15). No accessibility stack is
needed: `gi` is stood in for. Run: python3 computer-control/helper/test_atspi_helper.py"""
import os, sys, types
atspi = types.SimpleNamespace()
gi = types.ModuleType("gi")
gi.require_version = lambda *a: None
repo = types.ModuleType("gi.repository")
repo.Atspi = atspi
sys.modules.update({"gi": gi, "gi.repository": repo})
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "atspi_helper.py")).read()
assert src.rstrip().endswith("main()")
ns = {}
exec(src.rstrip()[: -len("main()")], ns)


class N:
    def __init__(s, name, kids=(), pid=0): s.name, s.kids, s.pid = name, list(kids), pid
    def get_child_count(s): return len(s.kids)
    def get_child_at_index(s, i): return s.kids[i]
    def get_name(s): return s.name
    def get_process_id(s): return s.pid


save = N("Save")
atspi.get_desktop = lambda _: N("desk", [N("demo", [N("Invoice", [save])], pid=42)])
resolve = ns["resolve"]
assert resolve("0@42/0/0", ["Invoice"]) is save
assert resolve("0@41/0/0", ["Invoice"]) is None, "another process at the same index"
assert resolve("0@42/0/0", ["Delete account"]) is None, "another window at the same index"
assert resolve("0@42/0/1", ["Invoice"]) is None
print("ok")
