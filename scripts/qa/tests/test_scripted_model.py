"""The performance stand-in quotes a passage with its citation label and never forwards a generation."""
import json, pathlib, sys, unittest, urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "performance"))
import scripted_model as M  # noqa: E402

PROMPT = ("Context:\n[a.pdf #chk_1]\nSection: Terms\n## Terms Flour comes weekly. Notice period is 45 days.\n\n"
          "Question: What is the notice period?\n\nAnswer:")


class Scripted(unittest.TestCase):
    def test_quotes_the_matching_sentence(self):
        self.assertEqual(M.scripted_answer(PROMPT), "Notice period is 45 days [a.pdf #chk_1]")
        self.assertIn("enough information", M.scripted_answer("Question: anything?"))

    def test_generation_is_answered_locally(self):
        server = M.Server(upstream="http://127.0.0.1:9")  # a forwarded request would fail
        try:
            body = json.dumps({"model": "m", "prompt": PROMPT, "stream": False}).encode()
            with urllib.request.urlopen(urllib.request.Request(server.url + "/api/generate", data=body), timeout=5) as r:
                self.assertIn("45 days", json.load(r)["response"])
            self.assertEqual(server.generations, 1)
        finally:
            server.close()


if __name__ == "__main__":
    unittest.main()
