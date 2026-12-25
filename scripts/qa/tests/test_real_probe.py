"""The probe's grader and the route comparison's verdict (EVAL-12, EVAL-13, A35). No model, no service."""
import pathlib, sys, unittest

QA = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(QA / "rust"), str(QA.parents[1] / "agent/python")]
import real_probe as probe  # noqa: E402

CASES = {c["id"]: c for c in probe.QUESTIONS}


def grade(case, answer, sources=(), outcome="complete", abstained=False, **extra):
    result = dict(answer=answer, answer_outcome=outcome, abstained=abstained,
                  citations=[{"source_display_name": s} for s in sources], **extra)
    return probe.judge(CASES[case], "succeeded", result)


class Grader(unittest.TestCase):
    def test_a_direct_cited_answer_passes(self):
        got = grade("meals", "You may claim up to 40 GBP per day [travel.md #chk_1]", ["travel.md"])
        self.assertEqual((got["passed"], got["grade"]), (True, "direct"))

    def test_right_words_are_not_enough(self):
        answer = "You may claim up to 40 GBP per day."
        self.assertEqual(grade("meals", answer)["grade"], "uncited")
        self.assertEqual(grade("meals", answer + " Hotels are 90.", ["travel.md"])["grade"], "padded")
        self.assertEqual(grade("meals", "> claim up to 40 GBP per day", ["travel.md"])["grade"], "quoted")
        self.assertEqual(grade("meals", "40 dollars a day", ["travel.md"])["grade"], "incomplete")
        self.assertEqual(grade("south", "South was lower. North made 2300 pounds.", ["regions.txt"])["grade"], "misbound")
        self.assertEqual(grade("meals", "", abstained=True, outcome="insufficient_evidence")["grade"], "false_refusal")

    def test_a_list_of_answers_is_not_a_clarification(self):
        answer = "The leave notice is two weeks. The lease notice is three months."
        self.assertFalse(grade("notice", answer, ["leave.docx", "lease.txt"])["passed"])
        self.assertTrue(grade("notice", "Which one?", outcome="clarification_required", abstained=True)["passed"])

    def test_refusals_and_warnings_are_counted_apart(self):
        refused = grade("parking", "", outcome="insufficient_evidence", abstained=True)
        warned = grade("meals", "40 GBP per day", ["travel.md"], warning_codes=["unverified"])
        self.assertEqual((refused["grade"], warned["false_warning"]), ("refused", True))
        summary = probe.tally([dict(refused, id="a"), dict(warned, id="b")])
        self.assertEqual((summary["grades"], summary["false_warnings"]), ({"direct": 1, "refused": 1}, ["b"]))

    def test_every_question_has_other_phrasings(self):
        self.assertTrue(all(len(c["phrasings"]) >= 2 for c in probe.QUESTIONS))
        cases = probe.with_phrasings(probe.QUESTIONS)
        self.assertEqual(len({c["id"] for c in cases}), len(cases))


class Comparison(unittest.TestCase):
    def test_failures_and_unfinished_coverage_are_not_success(self):
        import compare_routes as routes

        row = lambda passed: {"rust": {"passed": passed}}
        report = lambda rows, not_run=(): {"questions": rows, "not_run": list(not_run)}
        self.assertEqual(routes.status_of(report([row(True)]), ["rust"], 1), "passed")
        self.assertEqual(routes.status_of(report([row(False)]), ["rust"], 1), "failed")
        self.assertEqual(routes.status_of(report([row(True)], ["b"]), ["rust"], 2), "incomplete")
        self.assertEqual(routes.status_of(report([]), ["rust"], 0), "incomplete")
        for argv in (["--only", "nope"], ["--only", ""], ["--routes", "go"]):
            old, sys.argv = sys.argv, ["compare_routes.py", "--out", "/nonexistent/x", *argv]
            try:
                with self.assertRaises(SystemExit) as stopped:
                    routes.main()
                self.assertEqual(stopped.exception.code, 2)
            finally:
                sys.argv = old


if __name__ == "__main__":
    unittest.main()
