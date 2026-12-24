import pathlib, sys, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
from norm_worker import handle
from stt_correct import correct


def say(t):
    return handle({"op": "tts", "text": t})


class Speaking(unittest.TestCase):
    def ok(self, text, *must):
        r = say(text)
        self.assertEqual(r["issues"], [], text)
        for m in must:
            self.assertIn(m, r["spoken"], text)

    def test_negative_values(self):
        self.ok("The margin moved by -5.5% this year.", "minus five point five percent")
        self.ok("The balance is -₹500.", "minus five hundred rupees")
        self.ok("The balance is ₹-1,250.50.", "minus one thousand two hundred fifty rupees and fifty paise")
        self.ok("The temperature was −12 °C.", "minus twelve degrees Celsius")

    def test_indian_terms(self):
        self.ok("Revenue was Rs 5 lakhs.", "five lakh rupees")
        self.ok("Revenue was ₹1.5 crores.", "one point five crore rupees")
        self.ok("It costs ₹0.75.", "zero rupees and seventy-five paise")

    def test_ranges_files_times(self):
        self.ok("Expect 10-12% growth.", "ten to twelve percent")
        self.ok("See Invoice_2024-03.pdf for details.", "See the Invoice for details")
        self.assertNotIn("P D F", handle({"op": "tts", "text": "See Invoice_2024-03.pdf for details."})["spoken"])
        self.ok("The call is at 10:05 am.", "ten oh five A M")

    def test_negation_kept(self):
        self.ok("The invoice was not paid and no GST isn't due.", "not paid", "no G S T isn't")

    def test_fails_closed(self):
        for t in ["The loss was (1,200) this quarter.", "Dated 03/04/2025.", "Part AB-12-CD shipped."]:
            self.assertIsNone(say(t)["spoken"], t)

    def test_markdown_removed_figures_kept(self):
        self.ok("**Total:** ₹2,500", "two thousand five hundred rupees")
        self.ok("- The total is 40 units.", "forty units")
        self.assertIn("minus", say("-5% was the change.")["spoken"])


class Transcripts(unittest.TestCase):
    def test_safe_corrections_keep_original_and_digits(self):
        r = correct("The amount is 12 lack and rupees ten and fifty pays.")
        self.assertIn("12 lakh", r["text"])
        self.assertIn("fifty paise", r["text"])
        self.assertIn("12 lack", r["original"])
        self.assertEqual(len(r["corrections"]), 2)

    def test_ambiguous_words_are_flagged_not_changed(self):
        for t in ["We need 8 cores.", "There is no lack of funds.", "He pays 5 pays."]:
            self.assertEqual(correct(t)["text"], t)
        self.assertTrue(correct("It was 2 core.")["flags"])


if __name__ == "__main__":
    unittest.main()


class SpelledFinancialYear(unittest.TestCase):
    def test_spelled_out_financial_year_range_is_speakable(self):
        from speech_norm import normalize
        for lead in ("financial year", "Fiscal year"):
            spoken = normalize(f"Revenue for {lead} 2025-2026 is reported.")[0]
            self.assertEqual(spoken, f"Revenue for {lead} twenty twenty-five to twenty twenty-six is reported.")


class AmountsInThousands(unittest.TestCase):
    def test_amount_quoted_in_thousands_is_speakable_and_verified(self):
        from decimal import Decimal
        from speech_norm import normalize, words_to_number
        spoken = normalize("Revenue was INR 8,280 thousand.")[0]
        self.assertEqual(spoken, "Revenue was eight thousand two hundred eighty thousand rupees.")
        self.assertEqual(words_to_number("eight thousand two hundred eighty thousand"), Decimal(8280000))
        for words, value in (("two million four thousand", 2004000), ("one crore two lakh three thousand", 10203000)):
            self.assertEqual(words_to_number(words), Decimal(value))
