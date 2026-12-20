"""Removing a document deletes what was stored from it: cited answers, answers that name it, figures derived afterwards,
the saved evidence state and answer-bearing logs. The question the user typed stays; other documents' turns stay."""
import json
import pathlib
import tempfile
import unittest
from unittest import mock

from kivon import gateway
from kivon.conversations import REMOVED, Store


def turn(question, route, answer, doc=None, source="s1"):
    cites = [{"source_display_name": doc, "source_id": source, "evidence_version_id": f"ev-{doc}-{source}", "chunk_id": "c", "label": "[1]"}] if doc else []
    return {"question": question, "asked": question, "route": route, "answer": answer, "abstained": False, "citations": cites}


class Removal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(pathlib.Path(self.tmp.name) / "conv")
        self.a = gateway.Assistant("/nonexistent", "private", store=self.store)

    def stored(self):
        return " ".join(p.read_text() for p in self.store.root.glob("c*.json"))

    def test_cited_named_and_derived_turns_are_deleted_and_others_kept(self):
        working = {"rows": [[["pay.csv", "month", "March"], [["salary", "91234"]]], [["menu.csv", "item", "loaf"], [["price", "7.50"]]]],
                   "sources": ["pay.csv", "menu.csv"], "ops": [], "sections": []}
        for t in (turn("salary in March?", "documents", "It was 91234.", "pay.csv"),
                  turn("add ten percent", "calc", "100357.4"),
                  turn("what else?", "control", "I could show salary in pay.csv."),
                  turn("price of a loaf?", "documents", "7.50 dollars.", "menu.csv"),
                  turn("double that", "calc", "15"),
                  turn("the other pay file?", "documents", "Kept, a different source.", "pay.csv", "s2")):
            self.store.add_turn(self.a.conv, t, working)
        self.store.add_spoken(self.a.conv, ["Kept, a different source."], False)
        log = pathlib.Path(self.tmp.name) / "voice.jsonl"
        log.write_text('{"answer": "It was 91234."}\n')
        self.a.scrub_logs, self.a.value = [str(log)], 100357.4
        with mock.patch.object(self.a, "names", return_value=["menu.csv"]):
            done = self.a.forget_document("pay.csv", "s1", ["ev-pay.csv-s1"])
        turns = self.store.get(self.a.conv)["turns"]
        self.assertEqual(done, 3)
        self.assertEqual([t["answer"] for t in turns[:3]], [REMOVED] * 3)
        self.assertEqual([t["answer"] for t in turns[3:]], ["7.50 dollars.", "15", "Kept, a different source."])
        self.assertEqual(turns[0]["question"], "salary in March?")
        for leaked in ("91234", "100357"):
            self.assertNotIn(leaked, self.stored())
        self.assertNotIn(("pay.csv", "month", "March"), self.a.working.rows)
        self.assertEqual((log.read_text(), self.a.value), ("", None))

    def test_a_crash_between_removal_and_redaction_is_finished_later(self):
        self.store.add_turn(self.a.conv, turn("q", "documents", "secret 4411", "pay.csv"))
        (self.store.root / "pending-removal.json").write_text(json.dumps({"document_id": "doc_1", "name": "pay.csv", "source_id": "s1"}))
        with mock.patch.object(gateway, "upstream_json", side_effect=OSError):
            self.a.finish_removal()                                   # library unreachable: nothing is assumed
        self.assertIn("4411", self.stored())
        with mock.patch.object(gateway, "upstream_json", return_value={"documents": []}):
            self.a.finish_removal()
        self.assertNotIn("4411", self.stored())
        self.assertFalse((self.store.root / "pending-removal.json").exists())

    def test_a_refused_removal_keeps_the_conversation(self):
        self.store.add_turn(self.a.conv, turn("q", "documents", "figure 4411", "pay.csv"))
        listed = {"documents": [{"document_id": "doc_1", "name": "pay.csv", "source_id": "s1"}]}
        with mock.patch.object(gateway, "upstream_json", return_value=listed), \
             mock.patch.object(gateway, "upstream_call", return_value=(409, b'{"error":{"code":"library_busy"}}')):
            status, _ = self.a.remove_document("doc_1")
        self.assertEqual(status, 409)
        self.assertIn("4411", self.stored())


if __name__ == "__main__":
    unittest.main()
