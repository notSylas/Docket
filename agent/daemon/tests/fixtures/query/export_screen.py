"""Writes the instruction-screen patterns the Rust query path uses, and the expected Python output for a fixed corpus.

    PYTHONPATH=agent/python/src python agent/daemon/tests/fixtures/query/export_screen.py

The patterns are copied verbatim from `injection.py` and `hardening.py`, so the two screens cannot drift by retyping."""
import ast
import json
import re
from pathlib import Path

from docket.intelligence.query import hardening, injection

ROOT = Path(__file__).resolve().parents[5]


def inline(pattern: re.Pattern) -> str:
    flags = "".join(letter for flag, letter in ((re.I, "i"), (re.M, "m"), (re.S, "s")) if pattern.flags & flag)
    return (f"(?{flags})" if flags else "") + pattern.pattern


patterns = {}
for prefix, module in (("", injection), ("h", hardening)):
    for name, value in vars(module).items():
        if isinstance(value, re.Pattern):
            patterns[prefix + name] = inline(value)
rules = [{"code": code, "rule": inline(rule), "needs": inline(needs) if needs else None} for code, rule, needs in injection._RULES]
(ROOT / "agent/daemon/src/query/screen_patterns.json").write_text(
    json.dumps({"rules": rules, "patterns": dict(sorted(patterns.items()))}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def strings(path: Path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value


corpus = []
for name in ("test_int08_injection", "test_int09_reader_directed", "test_int07_defects", "test_sentence_quarantine",
             "test_sec_layers", "test_r1_directive_and_withdrawal", "test_sec_phase_e_e2e"):
    path = ROOT / f"agent/python/tests/unit/{name}.py"
    corpus += [s for s in strings(path) if 20 <= len(s) <= 600 and " " in s]
corpus = list(dict.fromkeys(corpus))
cases = [{"text": s, "clean": injection.screen("c", s), "trusted": injection.trusted_text(s),
          "directed": [s[a:b] for a, b in injection._segments(s) if injection.is_reader_directed(s[a:b])]} for s in corpus]
(ROOT / "agent/daemon/tests/fixtures/query/screen_cases.json").write_text(
    json.dumps(cases, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
print(len(patterns), "patterns;", len(cases), "cases;", sum(c["clean"] != c["text"] for c in cases), "screened")
