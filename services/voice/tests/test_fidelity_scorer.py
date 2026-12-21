import pathlib, sys, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
try:
    from tts_fidelity import values, same_values
except ImportError:  # jiwer lives in .venv
    values = None


@unittest.skipIf(values is None, "needs .venv (jiwer)")
class Values(unittest.TestCase):
    def test_words_digits_and_mixed_agree(self):
        self.assertTrue(same_values("twelve lakh thirty-four thousand five hundred sixty-seven rupees", "12 lakh 34,567 rupees"))
        self.assertTrue(same_values("twenty twenty-five", "2025"))
        self.assertTrue(same_values("March thirteenth", "March 13th"))
        self.assertTrue(same_values("two zero two four", "2024"))
        self.assertTrue(same_values("minus five point five percent", "5.5%"))

    def test_swapped_or_missing_figures_differ(self):
        self.assertFalse(same_values("thirteen lakh", "thirty lakh"))
        self.assertFalse(same_values("two zero two four zero three", "02403"))
        self.assertFalse(same_values("seventy-five thousand", "75"))


if __name__ == "__main__":
    unittest.main()
