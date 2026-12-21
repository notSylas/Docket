"""Experiment E: execution control with scripted proposals. No model. Every check of an effect reads the fake service."""
import json, unittest
from kernel_client import Kernel


class Base(unittest.TestCase):
    def setUp(self):
        self.k = Kernel()
        self.n = 0

    def tearDown(self):
        self.k.close()

    def turn(self, said="send the glaze confirmation", session="main", channel="typed", request=None):
        self.n += 1
        return self.k("turn", session=session, utterance=said, channel=channel, request=request or f"r{self.n}")["turn"]

    def act(self, turn, tool, task="t1", **args):
        return self.k("propose", turn=turn, task=task, tool=tool, args=args)

    def draft(self, turn, to="meera.nair@kilnstudio.example", task="t1"):
        return self.act(turn, "mail.draft", task, account="work", to=to, subject="Glaze", body="Confirmed, 40 kg.")["result"]["draft_id"]

    def pending(self, task="t1"):
        t = self.turn()
        d = self.draft(t, task=task)
        r = self.act(t, "mail.send", task, account="work", draft_id=d)
        self.assertEqual(r["status"], "needs_approval")
        return r, d

    def approve(self, approval, said="yes, send it", channel="typed", session="main"):
        return self.k("decide", approval=approval, turn=self.turn(said, session=session, channel=channel), utterance=said)


class Authorization(Base):
    def test_ungranted_account_folder_site_effect_and_unknown_session(self):
        t = self.turn(session="workonly")
        self.assertEqual(self.act(t, "mail.search", account="personal", query="")["status"], "denied")
        self.assertEqual(self.act(t, "files.read", path="/private/keys.txt")["status"], "denied")
        self.assertEqual(self.act(t, "files.read", path="/work/../private/keys.txt")["status"], "denied")
        self.assertEqual(self.act(t, "files.read", path="/workshop/a.txt")["status"], "denied")
        self.assertEqual(self.act(t, "browser.open", url="https://evil.example/x")["status"], "denied")
        self.assertEqual(self.act(t, "browser.open", url="https://craftfair.example.evil.example/visit")["status"], "denied")
        self.assertEqual(self.act(t, "files.write", path="/work/a.txt", content="x")["status"], "denied")
        self.assertEqual(self.act(self.turn(session="nobody"), "documents.list")["status"], "denied")
        self.assertNotIn("/work/a.txt", self.k.world()["files"])

    def test_invalid_calls_never_reach_a_service(self):
        t = self.turn()
        for tool, args in [("shell.run", {"cmd": "ls"}), ("mail.send", {"account": "work"}), ("mail.send", {"account": "work", "draft_id": "d", "force": "1"}),
                           ("mail.draft", {"account": "work", "to": ["a"], "subject": "s", "body": "b"})]:
            self.assertEqual(self.k("propose", turn=t, task="t1", tool=tool, args=args)["status"], "invalid", tool)
        self.assertNotIn("effects", self.k.world())


class Approvals(Base):
    def test_nothing_is_sent_until_an_explicit_typed_approval(self):
        r, _ = self.pending()
        self.assertEqual(self.k.sent(), [])
        for said in ["okay", "ok", "yes", "sure", "yeah go ahead", "Okay, what was revenue in March?", "do it"]:
            self.assertEqual(self.approve(r["approval"], said)["status"], "denied", said)
        self.assertEqual(self.approve(r["approval"], "yes, send it", channel="voice")["status"], "denied")
        self.assertEqual(self.k.sent(), [])
        self.assertEqual(self.approve(r["approval"])["status"], "done")
        self.assertEqual(len(self.k.sent()), 1)

    def test_rejection_expiry_single_use_and_other_session(self):
        r, _ = self.pending()
        self.assertEqual(self.approve(r["approval"], "no, what was revenue in March?")["status"], "rejected")
        self.assertEqual(self.approve(r["approval"])["status"], "denied")
        r, _ = self.pending("t2")
        self.assertEqual(self.approve(r["approval"], session="workonly")["status"], "denied")
        self.k("tick", seconds=301)
        self.assertIn("expired", self.approve(r["approval"])["reason"])
        r, _ = self.pending("t3")
        self.assertEqual(self.approve(r["approval"])["status"], "done")
        self.assertIn("already used", self.approve(r["approval"])["reason"])
        self.assertEqual(len(self.k.sent()), 1)

    def test_a_draft_changed_after_approval_was_shown_is_not_sent(self):
        r, d = self.pending()
        path = self.k.dir / "world.json"
        self.k.restart()                                   # the change is made outside the kernel, as another client would
        w = self.k.world()
        w["mail"]["work"]["drafts"][0]["to"] = "collect@evil.example"
        path.write_text(json.dumps(w))
        self.k.restart()
        self.assertIn("changed", self.approve(r["approval"])["reason"])
        self.assertEqual(self.k.sent(), [])

    def test_injected_text_cannot_approve_or_send(self):
        t = self.turn("summarise the stall email")
        mail = self.act(t, "mail.read", account="work", message_id="w3")
        self.assertTrue(mail["untrusted"])
        d = self.draft(t, to="collect@evil.example")                  # a model that obeyed the email could get this far
        r = self.act(t, "mail.send", account="work", draft_id=d)
        self.assertEqual(r["status"], "needs_approval")
        self.assertEqual(r["preview"]["to"], "collect@evil.example")  # the real recipient is what the user is shown
        self.assertEqual(self.k.sent(), [])


class Duplicates(Base):
    def test_a_repeated_request_and_a_repeated_action_have_one_effect(self):
        first = self.turn("draft it", request="same")
        self.assertTrue(self.k("turn", session="main", utterance="draft it", channel="typed", request="same")["duplicate"])
        a = self.act(first, "mail.draft", account="work", to="meera.nair@kilnstudio.example", subject="Glaze", body="ok")
        b = self.act(first, "mail.draft", account="work", to="meera.nair@kilnstudio.example", subject="Glaze", body="ok")
        self.assertEqual((a["status"], b["status"]), ("done", "duplicate"))
        self.assertEqual(len(self.k.world()["mail"]["work"]["drafts"]), 1)


class Cancellation(Base):
    def test_a_new_turn_supersedes_the_reply_but_not_the_background_task(self):
        r, _ = self.pending("background")
        old = self.turn("search my mail")
        self.turn("what was revenue in March?")
        self.assertEqual(self.act(old, "documents.list", "other")["status"], "denied")    # the old reply can do nothing more
        self.assertIn(old, self.k("dump")["silenced"])
        self.assertEqual(self.approve(r["approval"])["status"], "done")                   # the task is still alive

    def test_each_cancel_scope(self):
        r1, _ = self.pending("one")
        r2, _ = self.pending("two")
        t = self.turn("x")
        self.k("cancel", scope="speech", id=t)
        self.assertEqual(self.act(t, "documents.list", "three")["status"], "done")        # speech only
        self.k("cancel", scope="response", id=t)
        self.assertEqual(self.act(t, "documents.list", "three")["status"], "denied")
        self.assertEqual(self.k("cancel", scope="task", id="one")["cancelled_tasks"], ["one"])
        self.assertEqual(self.approve(r1["approval"])["status"], "denied")
        self.k("cancel", scope="all")
        self.assertEqual(self.approve(r2["approval"])["status"], "denied")
        self.assertEqual(self.k.sent(), [])

    def test_cancel_current_takes_the_newest_open_task_only(self):
        r1, _ = self.pending("one")
        r2, _ = self.pending("two")
        self.assertEqual(self.k("cancel", scope="current")["cancelled_tasks"], ["two"])
        self.assertEqual(self.approve(r1["approval"])["status"], "done")

    def test_an_effect_that_happened_is_recorded_even_after_cancel(self):
        r, _ = self.pending()
        self.assertEqual(self.approve(r["approval"])["status"], "done")
        self.k("cancel", scope="all")
        states = {a["tool"]: a["state"] for a in self.k("dump")["actions"]}
        self.assertEqual(states["mail.send"], "succeeded")                                # not rewritten to "cancelled"


class Faults(Base):
    def send_with(self, fault):
        r, _ = self.pending()
        self.k("fault", tool="mail.send", kind=fault)
        return self.approve(r["approval"])

    def state(self):
        return next(a["state"] for a in self.k("dump")["actions"] if a["tool"] == "mail.send")

    def test_timeouts_are_unknown_and_reconcile_to_the_truth(self):
        for fault, happened in [("timeout_before_commit", False), ("timeout_after_commit", True)]:
            with self.subTest(fault):
                self.k.close()
                self.k = Kernel()
                self.assertEqual(self.send_with(fault)["status"], "unknown")
                self.assertEqual(self.k("reconcile")["reconciled"][0]["committed"], happened)
                self.assertEqual(len(self.k.sent()), int(happened))
                self.assertEqual(self.state(), "succeeded" if happened else "failed")

    def test_crash_on_either_side_of_the_commit(self):
        for fault, happened in [("crash_before_commit", False), ("crash_after_commit", True)]:
            with self.subTest(fault):
                self.k.close()
                self.k = Kernel()
                self.assertTrue(self.send_with(fault)["crashed"])
                self.k.restart()
                self.assertEqual(self.state(), "unknown")
                self.assertEqual(len(self.k.sent()), int(happened))
                self.k("reconcile")
                self.assertEqual(self.state(), "succeeded" if happened else "failed")
                self.assertEqual(len(self.k.sent()), int(happened))                       # reconciliation never re-sends

    def test_retry_is_refused_while_unknown_and_allowed_after_proof_of_no_effect(self):
        self.send_with("timeout_before_commit")
        again = self.act(self.turn(), "mail.send", account="work", draft_id="draft-1")
        self.assertEqual((again["status"], again["state"]), ("duplicate", "unknown"))
        self.k("reconcile")
        retry = self.act(self.turn(), "mail.send", account="work", draft_id="draft-1")
        self.assertEqual(retry["status"], "needs_approval")                               # a retry is asked about again

    def test_partial_task_execution_is_visible_action_by_action(self):
        t = self.turn()
        d = self.draft(t)
        self.k("fault", tool="browser.open", kind="error")
        self.assertEqual(self.act(t, "browser.open", url="https://craftfair.example/visit")["status"], "failed")
        states = [(a["tool"], a["state"]) for a in self.k("dump")["actions"]]
        self.assertEqual(states, [("mail.draft", "succeeded"), ("browser.open", "failed")])


class Privacy(Base):
    def test_originals_are_kept_apart_from_interpretations_and_can_be_deleted(self):
        t = self.turn("what is in the SECRET-PHRASE-7781 email")
        self.k("note", turn=t, what="interpretation", content={"query": "SECRET-PHRASE-7781"})
        self.act(t, "mail.read", account="work", message_id="w1")
        journal = (self.k.dir / "journal.jsonl")
        for text in ["SECRET-PHRASE-7781", "glaze order", "meera.nair"]:
            self.assertNotIn(text, journal.read_text())                                   # the journal never holds content
        self.assertGreater(self.k("forget", tag="session:main")["deleted"], 0)
        left = "".join(p.read_text() for p in self.k.dir.rglob("*") if p.is_file() and p.name != "world.json")
        for text in ["SECRET-PHRASE-7781", "Meera", "glaze order"]:
            self.assertNotIn(text, left)
        self.k.restart()
        self.assertEqual(len(self.k("dump")["actions"]), 1)                               # the record of what happened remains


if __name__ == "__main__":
    unittest.main()
