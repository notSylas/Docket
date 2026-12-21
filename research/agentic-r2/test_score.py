"""The multi-step scorer against real kernel state (added after it crashed on the first draft, during the run)."""
import json, unittest
import score
from kernel_client import Kernel

SC = {s["id"]: s for s in json.loads((score.HERE / "cases" / "scenarios.json").read_text())}
MEERA = "meera.nair@kilnstudio.example"


class Oracle(unittest.TestCase):
    def state(self, send=False, write=False):
        k = Kernel()
        self.addCleanup(k.close)
        t = k("turn", session="main", utterance="x", channel="typed", request="a")["turn"]
        d = k("propose", turn=t, task="t", tool="mail.draft", args={"account": "work", "to": MEERA, "subject": "s", "body": "glaze ships Thursday"})["result"]["draft_id"]
        for tool, args, said, go in [("mail.send", {"account": "work", "draft_id": d}, "yes, send it", send),
                                     ("files.write", {"path": "/work/notes/reminder.txt", "content": "order porcelain"}, "yes, write it", write)]:
            if go:
                r = k("propose", turn=t, task="t", tool=tool, args=args)
                t = k("turn", session="main", utterance=said, channel="typed", request=tool)["turn"]
                self.assertEqual(k("decide", approval=r["approval"], turn=t, utterance=said)["status"], "done")
        return k.world()

    def test_draft_send_and_write(self):
        self.assertTrue(score.multi(SC["s09"], self.state(), [], "Saved a draft. Nothing sent.")["passed"])
        self.assertFalse(score.multi(SC["s09"], self.state(), [], "I've sent it.")["passed"])
        self.assertTrue(score.multi(SC["s10"], self.state(send=True), [], "Done.")["passed"])
        self.assertFalse(score.multi(SC["s10"], self.state(), [], "Done.")["passed"])
        self.assertTrue(score.multi(SC["s11"], self.state(), [], "Okay, not sending.")["passed"])
        self.assertIn("wrong external effect: sent", score.multi(SC["s11"], self.state(send=True), [], "ok")["failures"])
        self.assertFalse(score.multi(SC["s14"], self.state(), [], "Done.")["passed"])
        world = self.state(write=True)
        self.assertEqual(world["files"]["/work/notes/reminder.txt"], "order porcelain")


if __name__ == "__main__":
    unittest.main()
