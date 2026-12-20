"""Initiative stays bounded; follow-ups are resolved from the user's own words."""
import pathlib, sys, unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools")); sys.path.insert(0, str(ROOT))
from suggest import suggest
from kivon import followups, gateway

CITES = [{"excerpt": "Sheet: Sales | Row: 4\nMonth: March\nRevenue (USD): 10450\nCosts (USD): 6500"},
         {"excerpt": "Sheet: Sales | Row: 5\nMonth: April\nRevenue (USD): 11200\nCosts (USD): 6800"}]
DIFF = ("- Revenue (USD) where Month is March: 10450 [a]\n- Revenue (USD) where Month is April: 11200 [b]\n"
        "Difference (first minus second): -750 USD [a] [b]\nComputed by Docket from the table in Harbor-Sales-2026.xlsx, sheet Sales.")
H = ["What was the revenue in March?"]


class Suggestions(unittest.TestCase):
    def test_off_says_nothing_and_a_plain_lookup_gets_no_suggestion(self):
        self.assertIsNone(suggest("off", "And April?", H, "April revenue was 11200 USD.", CITES, []))
        self.assertIsNone(suggest("high", "What was the revenue in March?", [], "March revenue was 10450 USD.", CITES, []))
        self.assertIsNone(suggest("low", "What is the notice period?", [], "45 days.", [], []))

    def test_low_offers_the_comparison_once(self):
        s = suggest("low", "And April?", H, "April revenue was 11200 USD.", CITES, [])
        self.assertEqual(s, {"say": "I can also compare it with March.", "offer": "What is the difference between March and April revenue?"})
        self.assertIsNone(suggest("low", "And April?", H, "x", CITES, [s["offer"]]))
        self.assertIsNotNone(suggest("high", "And April?", H, "x", CITES, [s["offer"]]))

    def test_another_figure_is_offered_only_from_the_cited_rows_and_only_when_balanced(self):
        self.assertIsNone(suggest("low", "What is the difference between them?", H + ["And April?"], DIFF, CITES, []))
        s = suggest("balanced", "What is the difference between them?", H + ["And April?"], DIFF, CITES, [])
        self.assertEqual(s["offer"], "What is the difference between March and April costs?")
        self.assertIsNone(suggest("balanced", "What is the difference between them?", H + ["And April?"], DIFF, [{"excerpt": "Month: March\nRevenue (USD): 10450"}], []))

    def test_unknown_levels_never_suggest(self):
        self.assertIsNone(suggest("maximum", "And April?", H, "x", CITES, []))


class Followups(unittest.TestCase):
    def test_corrections_use_the_users_words(self):
        prev = ["What was the revenue in April?"]
        for said in ["Actually, I meant March.", "No, March.", "Sorry, make that March."]:
            self.assertEqual(followups.explicit_followup(said, prev), "What was the revenue in March?", said)
        for said in ["And March?", "March.", "I meant the notice period", "Actually, what is the notice period?"]:
            self.assertIsNone(followups.explicit_correction(said, prev), said)

    def test_compare_those_two(self):
        self.assertEqual(followups.explicit_followup("Compare those two.", ["What was the revenue in March?", "And April?"]),
                         "What is the difference between March and April revenue?")

    def test_forget_is_a_context_command_not_a_question(self):
        for said in ["Forget that.", "Forget that calculation", "Okay, never mind that.", "Disregard the last answer"]:
            self.assertTrue(gateway.FORGET.match(said), said)
        for said in ["What was revenue in March?", "Forget the notice period exists", "Do not forget April"]:
            self.assertFalse(gateway.FORGET.match(said), said)


if __name__ == "__main__":
    unittest.main()
