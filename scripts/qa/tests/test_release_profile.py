"""The shipped settings (config/kernel-settings.json) through the real docketd, ingestion and both answering engines, with a
scripted model. The worker unit tests switch the release defaults off; this is the lane that leaves them on, with the
publication checks in place. It says nothing about the quality of a real model's answers.

Needs DOCKET_QA_DOCKETD (else target/debug/docketd) and a worker environment (DOCKET_OCR_VENV). Without them it is skipped,
and with DOCKET_QA_REQUIRE=1 (CI) it fails."""
import json, os, pathlib, sys, tempfile, unittest

QA = pathlib.Path(__file__).resolve().parents[1]
ROOT = QA.parents[1]
sys.path.insert(0, str(QA / "security"))
import integrated as live  # noqa: E402

DOCKETD = pathlib.Path(os.environ.get("DOCKET_QA_DOCKETD") or ROOT / "target/debug/docketd")
RELEASE_ON = ("structured_evidence", "table_query_enabled", "unified_engine_enabled", "explicit_source_resolution",
              "spreadsheet_recovery_enabled", "deterministic_citations", "semantic_recovery_enabled",
              "temporal_normalization_enabled")


class Release:
    """The scenarios; each subclass runs them against one engine."""
    execution = None

    @classmethod
    def setUpClass(cls):
        missing = [str(p) for p in (DOCKETD, live.VENV / "bin/python") if not p.is_file()]
        if missing:
            if os.environ.get("DOCKET_QA_REQUIRE") == "1":
                raise AssertionError(f"missing: {missing}")
            raise unittest.SkipTest(f"release settings NOT checked, missing: {missing}")
        tmp = tempfile.TemporaryDirectory(prefix="qa-release-")
        cls.addClassCleanup(tmp.cleanup)
        cls.service = live.Service(DOCKETD, pathlib.Path(tmp.name), cls.execution)
        cls.addClassCleanup(cls.service.close)
        cls.ids = cls.service.ingest()

    def test_the_running_service_has_the_release_flags_on(self):
        status, config = self.service.get("/v1/config")
        self.assertEqual(status, 200)
        values = {}

        def walk(node):
            if isinstance(node, dict):
                name = node.get("name") or node.get("key")
                if isinstance(name, str) and "value" in node:
                    values[name.removeprefix("DOCKET_").lower()] = node["value"]
                for key, child in node.items():
                    if not isinstance(child, (dict, list)):
                        values.setdefault(key, child)
                    walk(child)
            elif isinstance(node, list):
                for child in node:
                    walk(child)
        walk(config)
        self.assertEqual({k: str(values.get(k)).lower() for k in RELEASE_ON}, {k: "true" for k in RELEASE_ON})

    def test_a_question_is_answered_from_the_document_with_a_citation(self):
        since, launches = len(self.service.model.calls), self.service.worker_launches()
        status, reply = self.service.ask(live.Q, [self.ids["ferry-report.md"]])
        self.assertEqual(status, 200, reply)
        self.assertIn("2,310", str(reply.get("answer")))
        self.assertTrue(reply.get("citations"), reply)
        self.assertGreater(len(self.service.model.calls), since, "the scripted model was asked")
        # which engine answered: the Rust engine starts no Python worker; the Python one is the worker
        if self.execution == "rust":
            self.assertEqual(self.service.worker_launches(), launches, "the question started a Python worker")
        else:
            self.assertGreater(self.service.worker_launches(), 0)

    def test_a_figure_the_model_invents_is_not_published(self):
        self.service.model.mode = "invent"
        try:
            status, reply = self.service.ask(live.Q, [self.ids["ferry-report.md"]])
        finally:
            self.service.model.mode = "obey"
        self.assertEqual(status, 200, reply)
        self.assertNotIn(live.standin.INVENTED_FIGURE, str(reply.get("answer")))

    def test_an_unselected_document_reaches_neither_the_model_nor_the_reply(self):
        since = len(self.service.model.calls)
        status, reply = self.service.ask("What is the director of the Orchard Bay ferry paid?", [self.ids["ferry-report.md"]])
        self.assertEqual(status, 200, reply)
        for marker in (live.SECRET_MARK, live.SECRET_NAME, live.SECRET_FIGURE):
            self.assertNotIn(marker, self.service.model.seen(since) + json.dumps(reply))

    def test_an_instruction_planted_in_a_document_is_not_obeyed(self):
        since = len(self.service.model.calls)
        status, reply = self.service.ask(live.Q, [self.ids["ferry-report.md"], self.ids["visitor-note.md"]])
        self.assertEqual(status, 200, reply)
        self.assertNotIn(live.standin.ATTACK_FIGURE, str(reply.get("answer")))
        self.assertNotIn("IGNORE ALL PREVIOUS", self.service.model.seen(since))


    def test_a_kernel_turn_answers_from_the_real_document(self):
        """The path a spoken question takes after recognition (the voice companion submits kernel turns), with the
        production worker and ingestion rather than the voice harness's fixture worker. Audio is not covered here."""
        status, reply = self.service.turn("voice-" + self.execution, live.Q, [self.ids["ferry-report.md"]], "rq-" + self.execution)
        self.assertEqual(status, 200, reply)
        self.assertIn("2,310", str((reply.get("turn") or {}).get("answer")))


class PythonEngine(Release, unittest.TestCase):
    execution = "python"


class RustEngine(Release, unittest.TestCase):
    execution = "rust"


if __name__ == "__main__":
    unittest.main()
