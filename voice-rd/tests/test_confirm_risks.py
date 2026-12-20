import pathlib, sys, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
from norm_worker import handle
from stt_correct import correct


class Confirmation(unittest.TestCase):
    def test_a_number_or_unit_alone_is_not_questioned(self):
        for text in ["Is the fee fifteen thousand rupees?", "What happened in July?", "Revenue in FY 2025",
                     "Which items were not paid?", "Open the board memo", "Who leads the operations team?"]:
            r = handle({"op": "stt", "text": text, "alternative": text})
            self.assertEqual(r["risks"], [], text)

    def test_a_disagreement_is_questioned_with_both_readings(self):
        r = handle({"op": "stt", "text": "Revenue in 2024", "alternative": "Revenue in 2025"})
        self.assertEqual((r["risks"], r["alternative"]), (["two recognizers disagree"], "Revenue in 2025"))

    def test_original_is_preserved(self):
        r = correct("Show the 12 lack figure")
        self.assertEqual((r["original"], r["text"]), ("Show the 12 lack figure", "Show the 12 lakh figure"))


class CitationLabels(unittest.TestCase):
    def test_only_the_engines_labels_are_removed(self):
        label = "[Revenue-FY2025-26.xlsx #chk_68767ce6]"
        r = handle({"op": "tts", "text": f"Revenue was 4725. {label}", "labels": [label]})
        self.assertEqual(r["issues"], [])
        self.assertEqual(r["spoken"], "Revenue was four thousand seven hundred twenty-five.")
        kept = handle({"op": "tts", "text": "Revenue was 4725 [see note 3].", "labels": [label]})
        self.assertIn("three", kept["spoken"])

    def test_malformed_citation_blocks_are_not_read(self):
        r = handle({"op": "tts", "text": "The difference is 180 thousand INR [Citation: [Revenue-FY2025-26.xlsx #chk_68767ce6]; "
                    "Citation: Revenue-FY2025-26-Budget.xlsx #chk_bfaea131]."})
        self.assertEqual(r["issues"], [])
        self.assertEqual(r["spoken"], "The difference is one hundred eighty thousand INR.")


if __name__ == "__main__":
    unittest.main()
