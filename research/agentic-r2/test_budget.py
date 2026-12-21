import concurrent.futures, json, pathlib, tempfile, unittest
import budget


class Ledger(unittest.TestCase):
    def test_concurrent_reservations_stop_exactly_at_the_cap(self):
        p = pathlib.Path(tempfile.mkdtemp()) / "l.jsonl"

        def one(i):
            try:
                return budget.reserve("dev", str(i), "none", path=p)
            except budget.Exhausted:
                return None
        with concurrent.futures.ThreadPoolExecutor(16) as ex:
            got = list(ex.map(one, range(100)))
        self.assertEqual(sum(x is not None for x in got), budget.CAPS["dev"])
        self.assertEqual(budget.counts(p)["dev"], budget.CAPS["dev"])

    def test_total_is_the_sum_of_the_caps(self):
        self.assertEqual(sum(budget.CAPS.values()), budget.TOTAL)

    def test_no_other_research_file_talks_to_a_model(self):
        here = pathlib.Path(__file__).parent
        for f in here.rglob("*.py"):
            if f.name not in ("budget.py", "test_budget.py"):
                text = f.read_text()
                for needle in ("11434", "/api/chat", "/api/generate", "ollama."):
                    self.assertNotIn(needle, text.replace('"http://127.0.0.1:9"', ""), f"{f.name}: {needle}")


if __name__ == "__main__":
    unittest.main()
