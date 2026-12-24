"""A stored answer is shown, searched or used as history only while the sources it cited can still be used."""
import pathlib, sys, tempfile, unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from kivon.conversations import Store
from kivon.gateway import Assistant, CHANGED, GONE, withheld

T0 = 1_800_000_000.0
OLD, NEW = "2020-01-01T00:00:00Z", "2030-01-01T00:00:00Z"


def turn(name="a.pdf", route="documents", **extra):
    return {"question": "q", "answer": "the notice period is 30 days", "route": route, "time": T0,
            "citations": [{"label": "[1]", "source_display_name": name}], **extra}


class Withheld(unittest.TestCase):
    def test_usable_unchanged_source(self):
        self.assertIsNone(withheld(turn(), {"a.pdf": OLD}))

    def test_revoked_or_deleted(self):
        self.assertEqual(withheld(turn(), {}), GONE)

    def test_reindexed_after_the_answer(self):
        self.assertEqual(withheld(turn(), {"a.pdf": NEW}), CHANGED)

    def test_fails_closed_when_the_library_cannot_be_checked(self):
        self.assertTrue(withheld(turn(), None))

    def test_web_and_uncited_answers_are_not_library_evidence(self):
        self.assertIsNone(withheld(turn(route="web"), {}))
        self.assertIsNone(withheld({"question": "hi", "answer": "Hello.", "citations": []}, {}))


class Restored(unittest.TestCase):
    def test_answer_spoken_wording_search_and_history_all_respect_revocation(self):
        with tempfile.TemporaryDirectory() as d:
            store = Store(d)
            conv = store.new()
            store.add_turn(conv["id"], turn())
            store.add_spoken(conv["id"], ["Thirty days."], False)
            library = {"a.pdf": OLD}

            class A(Assistant):
                def live(self):
                    return library

            a = A(docketd="/nonexistent", mode="private", store=store)
            self.assertIn("q", a.document_turns)
            self.assertEqual(len(a.conversations({"action": "search", "query": "30 days"})["conversations"]), 1)
            library.clear()                                       # the source is revoked
            shown = a.conversations({"action": "list"})["turns"][0]
            self.assertEqual((shown["answer"], shown["citations"], shown.get("spoken")), (GONE, [], None))
            self.assertEqual(a.conversations({"action": "search", "query": "30 days"})["conversations"], [])
            a.restore(store.get(conv["id"]))
            self.assertNotIn("q", a.document_turns)


if __name__ == "__main__":
    unittest.main()
