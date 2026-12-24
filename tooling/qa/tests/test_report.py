"""Verdict rules: python3 -m unittest discover -s tooling/qa/tests (also runs under pytest)."""
import json, pathlib, sys, tempfile, unittest
import xml.etree.ElementTree as ET

QA = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(QA), str(QA / "report")]
import verdicts as V  # noqa: E402
import importlib.util  # noqa: E402

spec = importlib.util.spec_from_file_location("qa_report", QA / "report.py")  # "report" is also a package folder
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)


def case(cid, status="PASS", evidence="deterministic"):
    return {"id": cid, "title": cid, "status": status, "evidence": evidence, "detail": "<script>x</script>", "artifacts": []}


def suite(*cases, checklist=()):
    return {"cases": list(cases), "checklist": list(checklist), "metrics": [], "commit": "x", "started": 0, "seconds": 1}


def item(iid, status, cases=()):
    return {"id": iid, "status": status, "note": "", "cases": list(cases)}


D1 = {"id": "D1", "area": "desktop", "text": "t"}


class Items(unittest.TestCase):
    def status(self, suites):
        return V.combine_item(D1, suites)[0]

    def test_no_evidence_is_never_a_pass(self):
        self.assertEqual(self.status({}), "HUMAN REQUIRED")

    def test_pass_needs_passing_linked_cases(self):
        for cases, linked in (((), ()), ((case("a", "SKIP"),), ("a",)), ((), ("gone",)), ((case("a", "BLOCKED"),), ("a",))):
            got = self.status({"desktop": suite(*cases, checklist=[item("D1", "AUTOMATED PASS", linked)])})
            self.assertEqual(got, "HUMAN REQUIRED")
        ok = {"desktop": suite(case("a"), checklist=[item("D1", "AUTOMATED PASS", ["a"])])}
        self.assertEqual(self.status(ok), "AUTOMATED PASS")

    def test_failed_case_and_mixed_suites(self):
        failed = {"desktop": suite(case("a", "FAIL"), checklist=[item("D1", "AUTOMATED PASS", ["a"])])}
        self.assertEqual(self.status(failed), "AUTOMATED FAIL")
        mixed = {"desktop": suite(case("a"), checklist=[item("D1", "AUTOMATED PASS", ["a"])]),
                 "voice": suite(checklist=[item("D1", "HUMAN REQUIRED")])}
        self.assertEqual(self.status(mixed), "PARTIALLY AUTOMATED")


class Verdicts(unittest.TestCase):
    def test_suite_rules(self):
        self.assertEqual(V.suite_verdict(None)[0], "NOT RUN")
        self.assertEqual(V.suite_verdict(suite())[0], "BLOCKED")
        self.assertEqual(V.suite_verdict(suite(case("a", "SKIP")))[0], "BLOCKED")
        self.assertEqual(V.suite_verdict(suite(case("a"), case("b", "BLOCKED")))[0], "INCOMPLETE")
        self.assertEqual(V.suite_verdict(suite(case("a"), case("b", "FAIL")))[0], "FAIL")
        self.assertEqual(V.suite_verdict(suite(case("a")))[0], "PASS")

    def test_open_checklist_items_keep_acceptance_incomplete(self):
        rows = [{"id": "D1", "status": "PARTIALLY AUTOMATED"}]
        self.assertEqual(V.suite_verdict(suite(case("a")), rows)[0], "INCOMPLETE")

    def test_independent_is_never_earned_by_development_suites(self):
        suites = {"intelligence": suite(case("a", evidence="real-model"))}
        results = {v["name"]: v["verdict"] for v in V.verdicts(suites, [])}
        self.assertEqual(results[V.INDEPENDENT], "BLOCKED")
        self.assertEqual(results["Intelligence development regression"], "PASS")
        self.assertEqual(V.independent_verdict({"independent": suite(case("a"))})[0], "BLOCKED")

    def test_overall(self):
        self.assertEqual(V.overall(V.verdicts({}, []), {}), "INCOMPLETE")
        suites = {"performance": suite(case("a", "FAIL"))}
        self.assertEqual(V.overall(V.verdicts(suites, []), suites), "FAIL")


class Outputs(unittest.TestCase):
    def test_report_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            old, run = pathlib.Path(tmp, "1"), pathlib.Path(tmp, "2")
            for d, status in ((old, "PASS"), (run, "FAIL")):
                (d / "security").mkdir(parents=True)
                (d / "security" / "results.json").write_text(json.dumps(suite(case("a", status))))
                report.main(["--out", str(d)])
            (run / "voice").mkdir()
            (run / "voice" / "results.json").write_text("{broken")
            self.assertEqual(report.main(["--out", str(run)]), 1)
            data = json.loads((run / "results.json").read_text())
            self.assertEqual(len(data["checklist"]), 23)
            self.assertFalse([r for r in data["checklist"] if r["status"] == "AUTOMATED PASS"])
            self.assertEqual(data["comparison"]["changed"], [{"case": "security:a", "was": "PASS", "now": "FAIL"}])
            self.assertIn("voice", data["broken"])
            page = (run / "report.html").read_text()
            self.assertNotIn("<script>x", page)
            self.assertNotIn("http://", page)
            names = {s.get("name") for s in ET.parse(run / "junit.xml").getroot()}
            self.assertTrue({"voice", "package", "checklist"} <= names)


if __name__ == "__main__":
    unittest.main()
