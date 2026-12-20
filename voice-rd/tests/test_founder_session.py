"""The founder's RC02 session replayed through the real gateway, without the model (tools/replay_session.py), plus different
conversations over a different library, so the behaviour is not fitted to the sample documents."""
import json, pathlib, sys, unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tools"))
from replay_session import run
from kivon.context import Working
from kivon.relevance import keeps

SESSION = json.loads((ROOT / "tests/fixtures/founder_session.json").read_text())


class FounderSession(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = run(SESSION)

    def test_no_request_loses_what_the_founder_asked(self):
        for r in self.rows:
            if r["sent"]:
                self.assertTrue(keeps(r["said"], r["sent"]), (r["said"], r["sent"]))

    def test_the_turns_that_failed(self):
        by = lambda start: next(r for r in self.rows if r["said"].startswith(start))
        for start in ("What are the responsibilities", "Okay, what was our revenue", "What else should I be aware of"):
            self.assertEqual((by(start)["route"], by(start)["sent"]), ("documents", by(start)["said"]), start)
        neural = by("actually explain neural networks")
        self.assertEqual((neural["route"], neural["sent"]), ("chat", None))
        self.assertEqual(by("Okay, what was our revenue")["history"], [], "earlier talk must not steer a new question")

    def test_observations_recommendation_and_suggestions_differ(self):
        seen = next(r for r in self.rows if "anything interesting" in r["said"])["answer"]
        pick = next(r for r in self.rows if "should I look at next" in r["said"])["answer"]
        self.assertIn("Revenue rose 21.7%", seen)
        self.assertIn("Costs rose 11.5%", seen)
        self.assertNotIn("net profit", seen)
        self.assertIn("I'd look at", pick)
        self.assertNotEqual(seen, pick)

    def test_general_replies_are_as_long_as_the_request(self):
        budget = {r["said"][:20]: r["chat"]["num_predict"] for r in self.rows if r["chat"]}
        self.assertGreaterEqual(budget["Give me a detailed e"], 1000)
        self.assertNotIn("timber.", budget, "a lone stray word is asked about, not lectured on")


def row(source, n, key_field, key, **figures):
    lines = [f"Sheet: S | Row: {n}", f"{key_field}: {key}"] + [f"{k}: {v}" for k, v in figures.items()]
    return {"source_display_name": source, "excerpt": "\n".join(lines)}


class AnotherLibrary(unittest.TestCase):
    NAMES = ["Branch-Takings.csv", "Branch-Staff.csv", "Lease.pdf"]

    def setUp(self):
        self.w = Working()
        self.w.observe("list takings and refunds by quarter", False,
                       [row("Branch-Takings.csv", i + 2, "Quarter", q, Takings=t, Refunds=r)
                        for i, (q, t, r) in enumerate([("Q1", 500, 20), ("Q2", 450, 30), ("Q3", 700, 90)])])

    def test_observations_work_on_other_columns(self):
        say = self.w.resolve("Anything unusual in these numbers?", self.NAMES)["say"]
        self.assertIn("Takings rose 40.0% from Q1 to Q3", say)
        self.assertIn("grew more slowly than the recorded refunds", say)
        self.assertIn("from Q1 to Q2", say)                          # the dip is reported
        self.assertNotIn("profit margin", say)

    def test_unrelated_sentences_are_left_alone_even_with_an_offer_waiting(self):
        for said in ("Explain the internet instead", "What does the lease say about pets?", "Okay, who owns the building?",
                     "Can you describe netball", "Please summarise the first chapter of the lease"):
            self.w.resolve("what else could we look at?", self.NAMES)
            self.assertIsNone(self.w.resolve(said, self.NAMES), said)
            self.assertEqual(self.w.pending, [], said)

    def test_an_answer_to_the_offer_still_works(self):
        for said in ("yes please", "the first one", "go ahead"):
            self.w.pending = []
            self.w.offered = set()
            self.w.resolve("what else could we look at?", self.NAMES)
            self.assertIn("ask", self.w.resolve(said, self.NAMES), said)


if __name__ == "__main__":
    unittest.main()
