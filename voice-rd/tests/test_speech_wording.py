"""Awkward but ordinary inputs must be spoken, naturally and faithfully, instead of falling back to "see the screen"."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
from norm_worker import handle

CASES = {
    "The price is 7.50 USD [Menu.csv #chk_d31cb645].": "seven dollars and fifty cents",
    "Q2 2026 results, H1 growth of -7.2%, +3.1% vs. prior year.": "first half growth of minus seven point two percent, plus three point one percent",
    "Contact us on 3rd Mar, or on March 5.": "third of March, or on March fifth",
    "Open 9am–5pm every day.": "nine A M to five P M",
    "Section 4.2 of v2.1 applies.": "version two point one",
    "The charge is ₹0.5/unit.": "per unit",
    "Revenue reached US$3 million and ₹4.5 crore.": "three million dollars and four point five crore rupees",
}


class Wording(unittest.TestCase):
    def test_spoken(self):
        for text, expected in CASES.items():
            with self.subTest(text=text):
                out = handle({"op": "tts", "text": text})
                self.assertIsNotNone(out["spoken"], out["issues"])
                self.assertIn(expected.lower(), out["spoken"].lower())
                self.assertNotIn("chk", out["spoken"])

    def test_still_fails_closed_on_an_ambiguous_date(self):
        self.assertIsNone(handle({"op": "tts", "text": "Due 05/03/2026."})["spoken"])


if __name__ == "__main__":
    unittest.main()
