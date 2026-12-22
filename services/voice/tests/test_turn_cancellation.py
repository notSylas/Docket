"""A cancelled task never emits a late reply (stale-turn guard), cancel is idempotent and reaches the open connection."""
import pathlib, sys, unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from kivon.tasks import Task, Tasks


class FakeConn:
    def __init__(self):
        self.shutdowns = 0
    def shutdown(self, how):
        self.shutdowns += 1


class Cancellation(unittest.TestCase):
    def make(self):
        tasks = Tasks("/nonexistent")
        t = Task({"question": "q"})
        t.state = "running"
        tasks.tasks[t.id] = t
        t.conn = FakeConn()
        return tasks, t

    def test_late_reply_after_cancel_is_dropped(self):
        tasks, t = self.make()
        t.emit({"type": "delta", "text": "before"})
        self.assertTrue(tasks.cancel(t.id)["accepted"])
        for ev in ({"type": "delta", "text": "late"}, {"type": "result", "result": {"answer": "late"}},
                   {"type": "phase", "phase": "x"}, {"type": "state", "state": "succeeded"}):
            t.emit(ev)
        t.emit({"type": "state", "state": "cancelled"})
        kinds = [(e["type"], e.get("state")) for e in t.events]
        self.assertNotIn("result", [k for k, _ in kinds])
        self.assertNotIn(("state", "succeeded"), kinds)
        self.assertEqual(t.events[-1]["state"], "cancelled")
        self.assertEqual(t.dropped_after_cancel, 4)
        self.assertEqual([e["text"] for e in t.events if e["type"] == "delta"], ["before"])

    def test_cancel_acts_exactly_once_and_reaches_the_connection(self):
        tasks, t = self.make()
        self.assertTrue(tasks.cancel(t.id)["accepted"])
        self.assertEqual(t.conn.shutdowns, 1)
        t.emit({"type": "state", "state": "cancelled"})
        self.assertFalse(tasks.cancel(t.id)["accepted"])
        self.assertEqual(t.conn.shutdowns, 1)
        self.assertEqual(sum(e["type"] == "cancel_requested" for e in t.events), 1)

    def test_unknown_task_cancel_is_none(self):
        self.assertIsNone(Tasks("/x").cancel("nope"))

    def test_result_before_cancel_is_kept(self):
        tasks, t = self.make()
        t.emit({"type": "result", "result": {"answer": "ok"}})
        t.emit({"type": "state", "state": "succeeded"})
        self.assertFalse(tasks.cancel(t.id)["accepted"])
        self.assertEqual(t.state, "succeeded")


if __name__ == "__main__":
    unittest.main()
