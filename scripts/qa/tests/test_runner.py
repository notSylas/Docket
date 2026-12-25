"""The orchestration and the gates must not turn a failed, crashed, stale or partial run into success. Each test plants
one such defect in stand-in suites and checks the runner's exit status; the report and the verdict rules are the real ones."""
import contextlib, importlib.util, io, json, os, pathlib, sys, tempfile, unittest
from unittest import mock
import xml.etree.ElementTree as ET

QA = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(QA), str(QA / "report")]
import verdicts as V  # noqa: E402


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, QA / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


run = load("qa_run", "run.py")
CORE = ["engineering", "intelligence", "security"]
STUB = """import json, os, pathlib, signal, sys
out = pathlib.Path(sys.argv[sys.argv.index("--out") + 1]) / {name!r}
mode = {mode!r}
if mode == "crash": raise RuntimeError("boom")
if mode == "killed": os.kill(os.getpid(), signal.SIGKILL)
if mode == "silent": raise SystemExit(0)
out.mkdir(parents=True, exist_ok=True)
if mode == "garbled": (out / "results.json").write_text("{{"); raise SystemExit(0)
cases = [dict(id="c-" + mode, title="t", status=mode, evidence="scripted-model", detail="", artifacts=[])]
identity = json.loads((out.parent / "run.json").read_text())["candidate"]
(out / "results.json").write_text(json.dumps(dict(suite={name!r}, commit=identity["commit"], candidate=identity,
    cases=cases, checklist=[], metrics=[])))
raise SystemExit(1 if mode == "FAIL" else 0)
"""


class Harness(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = pathlib.Path(tmp.name)
        self.out = self.tmp / "run"
        (self.tmp / "qa/suites").mkdir(parents=True)
        os.symlink(QA / "report.py", self.tmp / "qa/report.py")

    def go(self, modes, *args):
        for name, mode in modes.items():
            (self.tmp / "qa/suites" / f"{name}.py").write_text(STUB.format(name=name, mode=mode))
        with mock.patch.object(run, "HERE", self.tmp / "qa"), mock.patch.dict(os.environ, QA_RUN=str(self.out)), \
                contextlib.redirect_stdout(io.StringIO()):
            return run.main([*args, *modes])

    def core(self, *args, **changed):
        return self.go({**{n: "PASS" for n in CORE}, **changed}, "--profile", "core", *args)


class Orchestration(Harness):
    def test_clean_core_run_passes_the_strict_gate(self):
        self.assertEqual(self.core("--strict"), 0)

    def test_report_failure_is_propagated(self):
        for code in (1, 7):
            (self.tmp / "qa/report.py").unlink()
            (self.tmp / "qa/report.py").write_text(f"raise SystemExit({code})\n")
            self.assertEqual(self.core(), code)

    def test_report_crash_silence_and_absence_are_failures(self):
        for body, want in (("raise RuntimeError\n", 1), ("pass\n", 2), (None, 2)):
            (self.tmp / "qa/report.py").unlink(missing_ok=True)
            if body:
                (self.tmp / "qa/report.py").write_text(body)
            self.assertEqual(self.core(), want, body)

    def test_suite_that_fails_crashes_is_killed_or_writes_nothing(self):
        for mode, want in (("FAIL", 1), ("crash", 1), ("killed", 2), ("silent", 2), ("garbled", 2)):
            self.assertEqual(self.core(security=mode), want, mode)

    def test_a_missing_suite_is_a_failure(self):
        with mock.patch.object(run, "HERE", self.tmp / "qa"), mock.patch.dict(os.environ, QA_RUN=str(self.out)), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run.main(["security"]), 2)

    def test_results_of_an_earlier_run_do_not_stand_in_for_a_crashed_suite(self):
        self.assertEqual(self.core("--strict"), 0)
        self.assertEqual(self.core("--strict", security="crash"), 3)  # crash is 1, the gate's 3 ranks above it
        self.assertFalse((self.out / "security/results.json").exists())
        self.assertIn("security", json.loads((self.out / "results.json").read_text())["not_run"])

    def test_strict_gate_rejects_blocked_skipped_partial_and_unknown(self):
        for mode in ("BLOCKED", "SKIP"):
            self.assertEqual(self.core(security=mode), 0, "informational run: nothing failed")
            self.assertEqual(self.core("--strict", security=mode), 3, mode)
        self.assertEqual(self.core(security="ERROR"), 2)
        self.out = self.tmp / "partial"
        self.assertEqual(self.go({"security": "PASS"}, "--profile", "core", "--strict"), 3)

    def test_unreadable_results_are_a_junit_failure_not_a_skip(self):
        self.core(security="garbled")
        suite = next(s for s in ET.parse(self.out / "junit.xml").getroot() if s.get("name") == "security")
        self.assertEqual(suite.get("failures"), "1")


class Scope(Harness):
    def data(self):
        return json.loads((self.out / "results.json").read_text())

    def test_optional_areas_are_excluded_never_passed(self):
        self.assertEqual(self.core("--strict"), 0)
        data = self.data()
        verdicts = {v["suite"]: v["verdict"] for v in data["verdicts"]}
        for name in ("voice", "computer", "browser", "desktop", "package"):
            self.assertEqual(verdicts[name], "EXCLUDED", name)
        self.assertEqual({r["status"] for r in data["checklist"]}, {"EXCLUDED"})
        self.assertEqual(data["core_scope"], "PASS")
        self.assertEqual(verdicts["independent"], "BLOCKED")

    def test_excluded_suites_are_not_run_and_their_old_passes_are_not_counted(self):
        self.go({"voice": "PASS"})
        self.go({**{n: "PASS" for n in CORE}, "voice": "FAIL"}, "--profile", "core")  # the voice stub must not run
        data = self.data()
        self.assertIn("voice", data["excluded"])
        self.assertNotIn("voice", data["suites"])
        self.assertEqual(data["overall"], "PASS")

    def test_full_profile_keeps_separate_verdicts(self):
        self.assertEqual(self.go({**{n: "PASS" for n in CORE}, "voice": "FAIL"}), 1)
        data = self.data()
        self.assertEqual((data["core_scope"], data["overall"]), ("PASS", "FAIL"))
        self.assertIn("passes by evidence: 1 scripted-model", data["verdicts"][0]["reason"])

    def test_optional_security_cases(self):
        def verdict(status, cid):
            suites = {n: {"cases": [{"id": "a", "status": "PASS", "evidence": "deterministic"}]} for n in CORE}
            suites["security"]["cases"].append({"id": cid, "status": status, "evidence": "deterministic"})
            kept, _ = V.apply_profile(suites, "core")
            return V.core_scope(V.verdicts(kept, [], "core"), kept)
        self.assertEqual(verdict("FAIL", "SEC-browser-rules"), "FAIL", "a security failure is never excluded")
        self.assertEqual(verdict("BLOCKED", "SEC-browser-sandbox"), "PASS")
        self.assertEqual(verdict("BLOCKED", "SEC-kernel-authz"), "INCOMPLETE")

    def test_skips_inside_a_passing_case_are_shown(self):
        cases = [{"id": "a", "status": "PASS", "evidence": "deterministic", "detail": "90 passed, 5 skipped"}]
        self.assertIn("5 test(s) skipped", V.suite_verdict({"cases": cases})[1])


class SuiteHonesty(unittest.TestCase):
    def test_a_test_group_with_skips_is_not_passed(self):
        sys.path.insert(0, str(QA / "intelligence"))
        import pytests
        self.assertEqual(pytests.status(dict(passed=3, failed=0, skipped=1, missing=[])), "BLOCKED")

    def test_engineering_does_not_pass_a_command_that_ran_no_test(self):
        source = (QA / "suites/engineering.py").read_text()
        start = source.index("def run(case_id")
        body = source[start:source.index('\ncargo = ["cargo"', start)]
        import re, subprocess, time
        cases = []
        with tempfile.TemporaryDirectory() as tmp:
            suite = type("S", (), {"dir": pathlib.Path(tmp), "cases": cases,
                                   "case": lambda self, i, t, status, *a: cases.append({"status": status})})()
            space = dict(suite=suite, env=dict(os.environ), ROOT=pathlib.Path(tmp), pathlib=pathlib, subprocess=subprocess,
                         time=time, re=re, shutil=__import__("shutil"), counts=__import__("qalib").counts)
            exec(body, space)
            with contextlib.redirect_stdout(io.StringIO()):
                space["run"]("nothing", "t", [sys.executable, "-c", "pass"])
                space["run"]("all-skipped", "t", [sys.executable, "-c", "print('Ran 2 tests in 0s\\n\\nOK (skipped=2)')"])
                space["run"]("ran", "t", [sys.executable, "-c", "print('Ran 2 tests in 0s\\n\\nOK')"])
        self.assertEqual([c["status"] for c in cases], ["BLOCKED", "BLOCKED", "PASS"])


if __name__ == "__main__":
    unittest.main()
