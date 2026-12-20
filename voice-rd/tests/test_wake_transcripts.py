"""The founder's real microphone session (2026-12-17): what the two recognizers wrote, and what must follow from it.
The wake phrase is split off in the runtime (runtime/src/wake.rs, tested there); this checks the confirmation policy
on the request that is left, with the same disagreements the founder's log shows."""
import pathlib, sys, unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
from norm_worker import handle

# (main recognizer, second recognizer) after the wake prefix is removed
SAME_REQUEST = [
    ("what is the notice period in the supplier agreement ?", "uh what is the notice period in the supplier agreement?"),
    ("what is the notice period in the supplier agreement?", "What is the notice period in the supplier agreement"),
    ("What is the notice period in the Suppl iers Agreement?", "what is the notice period in the supplier agreement?"),
]


class Confirmation(unittest.TestCase):
    def test_the_name_was_the_only_disagreement_and_it_no_longer_reaches_the_comparison(self):
        # as heard, "K1" is read as the number 1 and the two recognizers appear to disagree: this is the founder's first confirmation
        raw = handle({"op": "stt", "text": "Hey K1, what is the notice period in the supplier agreement ?",
                      "alternative": "Hey Kvan, uh what is the notice period in the supplier agreement?"})
        self.assertIn("two recognizers disagree", raw["risks"])
        for main, second in SAME_REQUEST:
            r = handle({"op": "stt", "text": main, "alternative": second})
            self.assertEqual(r["risks"], [], (main, second))
            self.assertIsNone(r["alternative"])

    def test_punctuation_case_and_filler_are_not_material(self):
        for a, b in [("What was March revenue?", "what was march revenue"), ("Um, what was March revenue", "What was March revenue?"),
                     ("What is the notice period?", "what is the notice period")]:
            self.assertEqual(handle({"op": "stt", "text": a, "alternative": b})["risks"], [], (a, b))

    def test_material_disagreements_still_ask(self):
        for a, b in [("what was revenue in March", "what was revenue in May"), ("what is the notice period of 45 days", "what is the notice period of 15 days"),
                     ("is the invoice paid", "is the invoice not paid"), ("revenue in USD", "revenue in INR"),
                     ("what is the notice period in the supplier agreement", "what is the notice period in the staff handbook")]:
            r = handle({"op": "stt", "text": a, "alternative": b, "vocabulary": ["Supplier-Agreement.docx", "Staff-Handbook.pdf"]})
            self.assertIn("two recognizers disagree", r["risks"], (a, b))
            self.assertEqual(r["alternative"], b)


if __name__ == "__main__":
    unittest.main()
