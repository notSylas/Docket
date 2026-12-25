"""`docket eval run --engine rust`: the gold set is answered by a real docketd over scratch data, with the stand-in model
(EVAL-01, EVAL-09, EVAL-21). Mechanics only. Needs a development docketd and the worker's Python environment."""
import os, pathlib, sys, tempfile, unittest

QA = pathlib.Path(__file__).resolve().parents[1]
ROOT = QA.parents[1]
sys.path[:0] = [str(QA / "performance"), str(ROOT / "agent/python/src"), str(ROOT / "scripts/alpha")]
DOCKETD = pathlib.Path(os.environ.get("DOCKET_QA_DOCKETD") or ROOT / "target/debug/docketd")
HANDBOOK = "# Leave\n\nEmployees receive 25 days of paid vacation per year. Unused days expire after March 31.\n"
FINANCE = "# Budget\n\nThe marketing budget for the year is 1,200,000 dollars. Vacation cover is budgeted separately.\n"


class RustEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import scripted_model
            from docket.eval.runner import run_eval
            from docket.eval.schema import GoldSet, Question
        except ImportError as error:
            cls.missing = str(error)
        else:
            cls.missing = None if DOCKETD.is_file() else f"no {DOCKETD}"
        if cls.missing:
            if os.environ.get("DOCKET_QA_REQUIRE") == "1":
                raise AssertionError(f"missing: {cls.missing}")
            raise unittest.SkipTest(f"Rust engine evaluation NOT checked, missing: {cls.missing}")

        import hashlib

        class Gateway:  # the stand-in server's own vectors, so that the index and the queries share a space
            def embed_batch(self, texts):
                return [[b / 255 - 0.5 for i in range(32) for b in hashlib.sha256(f"{i}:{t}".encode()).digest()]
                        for t in texts]

            def embed(self, text):
                return self.embed_batch([text])[0]

        tmp = tempfile.TemporaryDirectory(prefix="qa-eval-")
        cls.addClassCleanup(tmp.cleanup)
        base = pathlib.Path(tmp.name)
        for source, text in (("handbook", HANDBOOK), ("finance", FINANCE)):
            (base / "corpus" / source).mkdir(parents=True)
            (base / "corpus" / source / f"{source}.md").write_text(text)
        span = "25 days of paid vacation per year"

        def question(qid, **kw):
            return Question(**{"id": qid, "type": "single_fact", "answerable": True, "must_contain": ["25"],
                               "question": "How many days of paid vacation do employees receive per year?",
                               "gold_spans": [span], **kw})

        gold = GoldSet(questions=[
            question("open"),
            question("scoped", scope={"sources": ["handbook"]}),
            question("revoked", type="revoked", answerable=False, must_contain=[], setup={"revoke": ["handbook"]}),
        ])
        model = scripted_model.Server(upstream=None)
        cls.addClassCleanup(model.close)
        saved = {k: os.environ.pop(k) for k in list(os.environ) if k.startswith("ALPHA_")}
        cls.addClassCleanup(os.environ.update, saved)
        cls.records = {r.question_id: r for r in run_eval(
            gold, base / "corpus", base / "runs.jsonl", gateway=Gateway(), repeats=1, engine="rust",
            docketd=DOCKETD, model_url=model.url)}
        cls.generations = model.generations

    def test_answers_come_from_the_service_without_the_python_worker(self):
        record = self.records["open"]
        self.assertIsNone(record.error)
        self.assertEqual((record.engine, record.engine_observed), ("rust", "rust"))
        self.assertIn("25 days", record.answer)
        self.assertGreater(self.generations, 0)
        self.assertTrue(record.citations and record.retrieved, record.answer)
        self.assertEqual(record.manifest["engine"], "rust")
        self.assertTrue(record.manifest["engine_binary_sha256"])

    def test_scope_and_revocation_hold(self):
        scoped, revoked = self.records["scoped"], self.records["revoked"]
        self.assertEqual({c.source_display_name for c in scoped.citations}, {"handbook.md"}, scoped.answer)
        self.assertNotIn("handbook.md", {c.source_display_name for c in revoked.citations}, revoked.answer)
        self.assertNotIn("25 days", revoked.answer)


if __name__ == "__main__":
    unittest.main()
