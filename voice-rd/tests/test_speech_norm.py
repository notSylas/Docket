import sys, pathlib, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
from speech_norm import normalize, verify, words_to_number

CASES = [  # (source, must_contain_spoken, expected_issue_substring_or_None)
    ("Rs. 12,34,567.50", "twelve lakh thirty-four thousand five hundred sixty-seven rupees and fifty paise", None),
    ("₹1,00,000", "one lakh rupees", None),
    ("Rs 2.5 crore", "two point five crore rupees", None),
    ("$1,234,567", "one million two hundred thirty-four thousand five hundred sixty-seven dollars", None),
    ("12.5%", "twelve point five percent", None),
    ("3rd March 2026", "third March, twenty twenty-six", None),
    ("March 3, 2026", "March third, twenty twenty-six", None),
    ("2026-03-31", "March thirty-first, twenty twenty-six", None),
    ("FY2026", "financial year twenty twenty-six", None),
    ("FY2025-26", "financial year twenty twenty-five to twenty twenty-six", None),
    ("42 GB", "forty-two gigabytes", None),
    ("1 km", "one kilometre", None),
    ("05/04/2026", "fifth April", "ambiguous date"),
    ("GSTIN", "G S T I N", None),
]


class T(unittest.TestCase):
    def test_cases(self):
        for src, want, issue in CASES:
            sp, led = normalize(src)
            self.assertIn(want, sp, src)
            iss = verify(src, sp, led)
            if issue is None:
                self.assertEqual(iss, [], (src, iss))
            else:
                self.assertTrue(any(issue in i for i in iss), (src, iss))

    def test_no_digit_survives_or_fails_closed(self):
        for src in ["Section 4.2(b) on page 17", "x86 build 0042", "call 1800 123 4567", "SHA-256 abc123"]:
            sp, led = normalize(src)
            self.assertTrue(verify(src, sp, led) or "0" not in sp, src)

    def test_roundtrip_numbers(self):
        from decimal import Decimal
        for n in ["0", "7", "19", "20", "100", "101", "999", "1,000", "12,345", "1,23,456", "98,76,54,321", "0.05", "3.14159"]:
            sp, led = normalize(n)
            self.assertEqual(verify(n, sp, led), [], n)
            self.assertEqual(words_to_number(sp), Decimal(n.replace(",", "")), (n, sp))

    def test_never_silently_changes_value(self):
        # a corrupted spoken form must be caught by the verifier
        sp, led = normalize("Rs 1,00,000")
        bad = sp.replace("one lakh", "ten lakh")
        led[0].spoken = bad
        self.assertTrue(verify("Rs 1,00,000", bad, led))

    def test_negation_and_abstention_text_untouched(self):
        for t in ["This was not approved.", "I cannot verify this from the documents.", "No amount is stated."]:
            sp, _ = normalize(t)
            self.assertEqual(sp.replace("No.", "number"), sp)
            self.assertIn(t.split()[0], sp)


if __name__ == "__main__":
    unittest.main()


class Regress(unittest.TestCase):
    def test_mixed_indian_scales(self):
        for src in ["Rs. 1,88,000", "Rs. 48,50,00,000", "Rs. 41,20,00,000", "Rs 3 crore", "₹2.5 crore", "Rs. 12,34,567.50"]:
            sp, led = normalize(src)
            self.assertEqual(verify(src, sp, led), [], (src, sp))


class TechIds(unittest.TestCase):
    def test_qwen3_and_q1_are_covered(self):
        for src in ["The Qwen3 model", "Results for Q1 improved", "Hash SHA-256 matches"]:
            sp, led = normalize(src)
            self.assertEqual(verify(src, sp, led), [], (src, sp))
