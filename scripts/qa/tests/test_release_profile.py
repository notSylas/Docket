"""One trace of the shipped settings (config/kernel-settings.json) through the real docketd, worker and ingestion, with a
scripted model. The worker unit tests switch the release defaults off; this is the lane that leaves them on. It says
nothing about the quality of a real model's answers.

Needs DOCKET_QA_DOCKETD (else target/debug/docketd) and a worker environment (DOCKET_OCR_VENV). Without them it is skipped,
and with DOCKET_QA_REQUIRE=1 (CI) it fails."""
import os, pathlib, sys, tempfile, unittest

QA = pathlib.Path(__file__).resolve().parents[1]
ROOT = QA.parents[1]
sys.path.insert(0, str(QA / "security"))
import integrated as live  # noqa: E402

DOCKETD = pathlib.Path(os.environ.get("DOCKET_QA_DOCKETD") or ROOT / "target/debug/docketd")
RELEASE_ON = ("structured_evidence", "table_query_enabled", "unified_engine_enabled", "explicit_source_resolution",
              "spreadsheet_recovery_enabled", "deterministic_citations", "semantic_recovery_enabled",
              "temporal_normalization_enabled")


class ReleaseSettings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        missing = [str(p) for p in (DOCKETD, live.VENV / "bin/python") if not p.is_file()]
        if missing:
            if os.environ.get("DOCKET_QA_REQUIRE") == "1":
                raise AssertionError(f"missing: {missing}")
            raise unittest.SkipTest(f"release settings NOT checked, missing: {missing}")
        tmp = tempfile.TemporaryDirectory(prefix="qa-release-")
        cls.addClassCleanup(tmp.cleanup)
        cls.service = live.Service(DOCKETD, pathlib.Path(tmp.name))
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
        since = len(self.service.model.calls)
        status, reply = self.service.ask(live.Q, [self.ids["ferry-report.md"]])
        self.assertEqual(status, 200, reply)
        self.assertIn("2,310", str(reply.get("answer")))
        self.assertTrue(reply.get("citations"), reply)
        self.assertGreater(len(self.service.model.calls), since, "the scripted model was asked")


if __name__ == "__main__":
    unittest.main()
