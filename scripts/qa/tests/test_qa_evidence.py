"""What counts as evidence: bound recorded answers, complete test runs, one candidate per run directory."""
import hashlib, importlib.util, json, os, pathlib, re, subprocess, sys, tempfile, unittest
from unittest import mock

QA = pathlib.Path(__file__).resolve().parents[1]
ROOT = QA.parents[1]
sys.path[:0] = [str(QA), str(QA / "intelligence")]
import grade  # noqa: E402
import pytests  # noqa: E402
import qalib  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Recorded(unittest.TestCase):  # EVAL-05
    def test_a_grade_holds_only_for_its_bytes_and_its_commit(self):
        row = {"id": "q", "answer": "31 March"}
        g = {"grade": "strict_correct", "why": "ok", "answer_sha256": hashlib.sha256(b"31 March").hexdigest()}
        self.assertEqual(grade.recorded_evidence(row, g, "abc", "abc")[0], "PASS")
        self.assertEqual(grade.recorded_evidence(row, g, "abc", "def")[0], "SKIP")
        self.assertEqual(grade.recorded_evidence(dict(row, answer="1 April"), g, "abc", "abc")[0], "BLOCKED")
        self.assertEqual(grade.recorded_evidence(row, None, "abc", "abc")[0], "BLOCKED")

    def test_every_checked_in_grade_is_bound_to_its_answer(self):
        for folder in sorted((QA / "intelligence").glob("recorded*/**/")):
            if not (folder / "grades.json").exists():
                continue
            rows = {r["id"]: r for r in map(json.loads, filter(str.strip, (folder / "results.jsonl").read_text().splitlines()))}
            for key, g in json.loads((folder / "grades.json").read_text()).items():
                self.assertEqual(g["answer_sha256"], hashlib.sha256((rows[key].get("answer") or "").encode()).hexdigest(), key)


class Groups(unittest.TestCase):  # EVAL-45, EVAL-50
    def run_group(self, body: dict):
        with tempfile.TemporaryDirectory() as tmp:
            worker = pathlib.Path(tmp) / "worker"
            (worker / "tests/unit").mkdir(parents=True)
            for name, text in body.items():
                (worker / "tests/unit" / name).write_text(text)
            (pathlib.Path(tmp) / "work").mkdir()
            with mock.patch.object(pytests, "WORKER", worker), mock.patch.object(pytests, "PYTHON", sys.executable):
                got = pytests.run({"g": sorted(body)}, pathlib.Path(tmp) / "work")["g"]
            return pytests.status(got), pytests.detail(got)

    def test_collection_errors_and_empty_files_are_not_passes(self):
        good = "def test_ok():\n    pass\n"
        self.assertEqual(self.run_group({"test_a.py": good})[0], "PASS")
        status, detail = self.run_group({"test_a.py": good, "test_b.py": "import no_such_module_here\n"})
        self.assertEqual(status, "FAIL", detail)
        self.assertEqual(self.run_group({"test_a.py": good, "test_b.py": "# nothing\n"})[0], "BLOCKED")

    def test_every_listed_unit_test_file_exists(self):
        source = (QA / "suites/intelligence.py").read_text()
        for name in re.findall(r'"(test_\w+\.py)"', source):
            self.assertTrue((ROOT / "agent/python/tests/unit" / name).is_file(), name)


class Candidate(unittest.TestCase):  # EVAL-51
    def test_a_run_directory_is_never_shared_between_candidates(self):
        run = load("qa_run", QA / "run.py")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"QA_RUN": tmp}):
            run.run_dir({"commit": "a", "changes_sha256": None}, "core")
            run.run_dir({"commit": "a", "changes_sha256": None}, "full")
            for other in ({"commit": "b", "changes_sha256": None}, {"commit": "a", "changes_sha256": "1"}):
                with self.assertRaises(SystemExit):
                    run.run_dir(other, "core")

    def test_the_report_refuses_suites_from_another_commit(self):
        report = load("qa_report2", QA / "report.py")
        head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        with tempfile.TemporaryDirectory() as tmp:
            run = pathlib.Path(tmp)
            for name, commit in (("engineering", head), ("performance", "0" * 40)):
                (run / name).mkdir()
                (run / name / "results.json").write_text(json.dumps(
                    {"suite": name, "commit": commit, "cases": [], "candidate": commit, "checklist": [], "metrics": [], "started": 0, "seconds": 1}))
            (run / "run.json").write_text(json.dumps({"candidate": head, "profile": "full"}))
            out = subprocess.run([sys.executable, str(QA / "report.py"), "--out", str(run)], capture_output=True, text=True,
                                 env=dict(os.environ, DOCKET_QA_LEDGER=str(run / "ledger")))
            text = out.stdout + (run / "results.json").read_text()
            self.assertIn("different candidate", text, out.stderr)

    def test_identity_changes_with_the_working_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            git = lambda *a: subprocess.run(["git", "-C", tmp, "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)
            git("init", "-q")
            (pathlib.Path(tmp) / "f").write_text("one")
            git("add", "f"); git("commit", "-qm", "one")
            clean = qalib.candidate_identity(tmp)
            (pathlib.Path(tmp) / "f").write_text("two")
            self.assertIsNone(clean["changes_sha256"])
            self.assertNotEqual(qalib.candidate_identity(tmp), clean)


class Skipped(unittest.TestCase):  # EVAL-46
    def test_skipped_and_ignored_checks_are_counted_as_not_performed(self):
        for text, ran, not_run in (("test result: ok. 3 passed; 0 failed; 2 ignored", 3, 2),
                                   ("Ran 5 tests in 1s\n\nOK (skipped=3)", 2, 3),
                                   ("4 passed, 1 skipped in 2s", 4, 1),
                                   ("x pass 7\nx fail 0\nx skipped 2", 7, 2),
                                   ("6 passed in 1s", 6, 0)):
            self.assertEqual(qalib.counts(text, 0)[1:], (ran, not_run), text)


class Parity(unittest.TestCase):  # EVAL-39
    def test_a_stale_export_is_reported_and_the_file_left_as_it_was(self):
        import parity_check
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "gen.py").write_text("open('out.json', 'w').write('new')\n")
            (root / "out.json").write_text("old")
            problems = parity_check.check(root, {"gen.py": ("out.json",)})
            self.assertIn("out.json", problems[0])
            self.assertEqual((root / "out.json").read_text(), "old")
            (root / "out.json").write_text("new")
            self.assertEqual(parity_check.check(root, {"gen.py": ("out.json",)}), [])


class Resume(unittest.TestCase):  # EVAL-53
    def test_a_resumed_follow_up_stays_in_its_conversation(self):
        real_run = load("qa_real_run", QA / "intelligence/real_run.py")
        with tempfile.TemporaryDirectory() as tmp:
            run, ledger = pathlib.Path(tmp), pathlib.Path(tmp) / "ledger"
            ledger.write_text("")
            (run / "raw").mkdir()
            (run / "raw/a.json").write_text(json.dumps({"out": {"conversation_id": "c-1"}}))
            (run / "data/.qual").mkdir(parents=True)
            (run / "data/.qual/env.sh").write_text(f"QUAL_LEDGER='{ledger}'\nQUAL_CAP='9'\n")
            # a process of our own standing in for the daemon whose environment is checked before asking
            daemon = subprocess.Popen(["sleep", "30"], env=dict(os.environ, ALPHA_GEN_LOG=str(ledger), ALPHA_GEN_CAP="9"))
            self.addCleanup(daemon.wait)
            self.addCleanup(daemon.terminate)
            (run / "data/.qual/docketd.pid").write_text(str(daemon.pid))
            asked = []

            def kit(candidate, run_, *argv, check=True):
                asked.append(argv)
                return subprocess.CompletedProcess(argv, 0, json.dumps({"conversation_id": "c-1", "status": "answered"}), "")

            qs = {"a": {"text": "first", "conversation": True, "authorized": ["s"]}}
            alloc = {"ledger_cap": 9, "items": [{"order": 1, "id": "b", "text": "and then?", "context": ["a"],
                                                 "conversation": True, "authorized": ["s"], "planned": 1}]}
            with mock.patch.multiple(real_run, LEDGER=ledger, ALLOC=alloc, kit=kit, questions=lambda: qs):
                real_run.ask(run, run, [1])
            self.assertEqual(asked, [("ask_turn.sh", "c-1", "and then?", "s")])


if __name__ == "__main__":
    unittest.main()
