"""A pending permission question: what approves it, what refuses it, what ends it. No model, no network."""
import time, unittest

from kivon import common, gateway
from kivon.router import Route

common.CONFIG["model"]["ollama_url"] = "http://127.0.0.1:9"


class Pending(unittest.TestCase):
    def assistant(self, age=0.0, tool="web"):
        a = gateway.Assistant("/nonexistent", "connected")
        a.names = lambda: []
        a.understood = lambda q, cancel: Route("documents", q, by="stub")
        a.pending = {"tool": tool, "query": "bakery opening hours", "at": time.monotonic() - age}
        return a

    def say(self, a, text):
        r = a.decide({"question": text}, None)
        return r, bool(r.args.get("approved"))

    def test_only_an_explicit_yes_approves(self):
        for said in ["yes", "Yes, go ahead.", "go ahead", "please do"]:
            self.assertTrue(self.say(self.assistant(), said)[1], said)
        for said in ["okay", "ok", "Okay.", "okay, go ahead", "hmm", "maybe", "yes but what was March revenue", "what did you say?"]:
            a = self.assistant()
            self.assertFalse(self.say(a, said)[1], said)
            self.assertIsNone(a.pending, said)

    def test_a_refusal_followed_by_a_question_keeps_the_question(self):
        for said in ["No, what was revenue in March?", "Stop by the sales sheet and tell me April's figure",
                     "Don't search, what does my handbook say?", "cancel that and show my documents"]:
            a = self.assistant()
            r, approved = self.say(a, said)
            self.assertEqual((r.name, r.text, approved, a.pending), ("documents", said, False, None), said)

    def test_a_bare_refusal_is_reported(self):
        for said in ["no", "No thanks.", "don't search", "cancel that"]:
            a = self.assistant()
            r, _ = self.say(a, said)
            self.assertEqual(r.args, {"do": "declined"}, said)
            self.assertIn("not searched", a.control(r)["answer"])

    def test_expired_and_used_up_permission_is_not_accepted(self):
        for tool in ("web", "weather"):
            a = self.assistant(age=gateway.PENDING_TTL + 1, tool=tool)
            r, approved = self.say(a, "yes")
            self.assertFalse(approved)
            self.assertIn("expired", a.control(r)["answer"])
        a = self.assistant()
        self.assertTrue(self.say(a, "yes")[1])
        self.assertFalse(self.say(a, "yes")[1])

    def test_an_unrelated_request_or_forget_ends_it(self):
        for said in ["what was revenue in March?", "forget that"]:
            a = self.assistant()
            self.say(a, said)
            self.assertFalse(self.say(a, "yes")[1], said)


if __name__ == "__main__":
    unittest.main()
