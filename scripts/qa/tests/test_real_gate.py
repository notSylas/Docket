"""The real-model gate refuses without an explicit allowance and binds its result to the candidate (EVAL-02, EVAL-03).
The probe is replaced by a scripted one: no model, no service."""
import json, pathlib, sys, tempfile, unittest

QA = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(QA), str(QA.parents[1] / "agent/python")]
import real_gate as gate  # noqa: E402

BOUND = {"commit": "abc", "dirty": False, "docketd_sha256": "d", "prompts_sha256": "p", "questions_sha256": "q",
         "models": {"qwen3.5:9b-q4_K_M": "1", "qwen3-embedding:0.6b": "2"}}


class Gate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        self.sent = []

    def scripted_probe(self, passed=14):
        def run(command, env):
            self.sent.append((command, env))
            if "--real" in command:  # two earlier lines in the ledger, three generations spent now
                with open(env["ALPHA_GEN_LOG"], "a") as log:
                    log.write("{}\n" * 3)
            report = pathlib.Path(command[command.index("--out") + 1])
            report.write_text(json.dumps({"not_run": [], "summary": {"asked": 14, "passed": passed}}))
            return 0 if passed == 14 else 1
        return run

    def run_gate(self, *argv, passed=14, bound=BOUND):
        import argparse

        out = self.dir / "gate.json"
        values = dict(authorized_calls=None, ledger=None, out=str(out), phrasings=False, scripted=False)
        values.update(dict(argv))
        code = gate.gate(argparse.Namespace(**values), probe_run=self.scripted_probe(passed), bind=lambda real: bound)
        return code, json.loads(out.read_text()) if out.exists() else None

    def test_nothing_is_sent_without_a_sufficient_explicit_allowance(self):
        ledger = str(self.dir / "ledger.jsonl")
        worst = gate.probe.most_calls(gate.cases(False))
        for argv in ([], [("ledger", ledger)], [("authorized_calls", worst)],
                     [("authorized_calls", worst - 1), ("ledger", ledger)]):
            self.assertEqual(self.run_gate(*argv)[0], 2, argv)
        self.assertEqual(self.run_gate(("authorized_calls", worst), ("ledger", ledger), bound=dict(BOUND, dirty=True))[0], 2)
        self.assertEqual(self.sent, [])

    def test_an_authorized_run_is_capped_bound_and_verifiable(self):
        ledger = self.dir / "ledger.jsonl"
        ledger.write_text("{}\n{}\n")
        code, result = self.run_gate(("authorized_calls", 60), ("ledger", str(ledger)))
        self.assertEqual((code, result["passed"], result["calls_used"]), (0, True, 3))
        self.assertEqual(self.sent[0][1]["ALPHA_GEN_CAP"], "62")
        path = str(self.dir / "gate.json")
        self.assertEqual(gate.verify(path, bind=lambda real: BOUND), 0)
        for change in ({"commit": "def"}, {"models": {}}, {"prompts_sha256": "other"}, {"dirty": True}):
            self.assertEqual(gate.verify(path, bind=lambda real: dict(BOUND, **change)), 1, change)

    def test_failures_and_scripted_runs_are_never_a_pass(self):
        ledger = str(self.dir / "ledger.jsonl")
        self.assertEqual(self.run_gate(("authorized_calls", 60), ("ledger", ledger), passed=13)[0], 1)
        self.assertEqual(gate.verify(str(self.dir / "gate.json"), bind=lambda real: BOUND), 1)
        code, result = self.run_gate(("scripted", True))
        self.assertEqual((code, result["mode"], result["passed"]), (0, "mechanics_only", False))
        self.assertNotIn("--real", self.sent[-1][0])
        self.assertEqual(gate.verify(str(self.dir / "gate.json"), bind=lambda real: BOUND), 1)


if __name__ == "__main__":
    unittest.main()
