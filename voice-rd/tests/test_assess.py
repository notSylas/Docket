import pathlib, sys, unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
from assess import assess, items


class ClearSpeechIsNotQuestioned(unittest.TestCase):
    def test_same_thing_written_two_ways(self):
        for a, b in [("What was Q2 revenue?", "what was q two revenue"),
                     ("Revenue for FY2025-26", "revenue for financial year 2025 to 2026"),
                     ("Revenue for FY2025-26", "Revenue for F Y twenty twenty-five twenty-six"),
                     ("Is it 5 lakh rupees?", "is it five lakh rupees"),
                     ("Did it grow 18%?", "did it grow eighteen per cent"),
                     ("Total in the second quarter", "total in Q2")]:
            self.assertEqual(assess(a, b)["risks"], [], (a, b, items(a), items(b)))

    def test_a_number_alone_is_not_a_reason(self):
        self.assertEqual(assess("What was the revenue in July 2025?", "What was the revenue in July 2025?")["risks"], [])


class MaterialDifferencesAreQuestioned(unittest.TestCase):
    def test_each_kind(self):
        for a, b in [("fifteen lakh", "fifty lakh"), ("revenue in 2024", "revenue in 2025"), ("Q2 total", "Q3 total"),
                     ("in July", "in June"), ("it was approved", "it was not approved"), ("5 lakh", "5 crore"),
                     ("18 percent", "80 percent"), ("in rupees", "in dollars"), ("4,725 units", "4,752 units")]:
            r = assess(a, b)
            self.assertIn("two recognizers disagree", r["risks"], (a, b, items(a), items(b)))

    def test_document_names_from_the_authorized_list(self):
        v = ["Board-Memo-Q2-FY2025-26.docx", "Ops-Review-Q2-FY2025-26.pptx"]
        self.assertTrue(assess("open the board memo Q2 FY2025-26", "open the ops review Q2 FY2025-26", vocabulary=v)["risks"])

    def test_low_confidence_on_a_material_word_and_contradiction(self):
        self.assertTrue(assess("in 2024", words=[(" in", 0.9), (" 2024", 0.2)])["risks"])
        self.assertEqual(assess("in 2024", words=[(" in", 0.1), (" 2024", 0.9)])["risks"], [])
        self.assertTrue(assess("financial year 2024 to 2024")["risks"])


if __name__ == "__main__":
    unittest.main()
