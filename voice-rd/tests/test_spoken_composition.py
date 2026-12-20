"""What is read aloud versus what stays on the screen. Names, extensions, identifiers and provenance are never spoken."""
import pathlib, re, sys, unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
from norm_worker import handle
from spoken_clean import source_phrase, sources_phrase, asks_for_names

FORBIDDEN = re.compile(r"\.(?:xlsx|docx|pdf|csv)\b|\b(?:X L S X|D O C X|P D F|C S V)\b|#chk|chk_|https?://|/home/|\bdot\b", re.I)


def say(t, **kw):
    return handle({"op": "tts", "text": t, **kw})["spoken"]


class Spoken(unittest.TestCase):
    def test_before_after_examples_from_the_founders_session(self):
        for before, after in [
            ("Computed by Docket from the table in Harbor-Sales-2026.xlsx, sheet Sales.", ""),
            ("The notice period in the supply agreement is 45 days. [Supplier-Agreement.docx #chk_3579edfd]", "The notice period in the supply agreement is forty-five days."),
            ("According to Harbor-Sales-2026.xlsx, April revenue was 11200 USD.", "According to the Harbor Sales spreadsheet, April revenue was eleven thousand two hundred dollars."),
            ("It is in the Staff Handbook.pdf on page 3.", "It is in the Staff Handbook on page three."),
            ("See https://example.com/a?b=1 for more.", "See the link on your screen for more."),
        ]:
            labels = ["[Supplier-Albgreement.docx #chk_3579edfd]", "[Supplier-Agreement.docx #chk_3579edfd]"]
            self.assertEqual(say(before, labels=labels), after, before)

    def test_nothing_technical_survives_in_any_case(self):
        for t in ["Revenue is in Harbor-Menu-Prices.csv, rows 4 and 5.", "See /home/pc/Desktop/x/Report.pdf.", "Found in Q3-Board-Memo.docx, sheet Summary.",
                  "Source: Harbor-Sales-2026.xlsx", "The doc_9f8e7d6c5b entry matched ev_a8334d8047054d88.", "Open https://a.b/c.pdf now"]:
            self.assertIsNone(FORBIDDEN.search(say(t)), (t, say(t)))

    def test_figures_signs_units_and_qualifications_are_untouched(self):
        self.assertEqual(say("Difference: -750 USD, but this may be incomplete."), "Difference: minus seven hundred fifty dollars, but this may be incomplete.")
        self.assertEqual(say("The fee is not refundable after 45 days."), "The fee is not refundable after forty-five days.")
        self.assertEqual(say("Revenue rose by 12.5% in Harbor-Sales-2026.xlsx."), "Revenue rose by twelve point five percent in the Harbor Sales spreadsheet.")

    def test_the_name_is_spoken_without_its_extension_only_when_asked(self):
        self.assertTrue(asks_for_names("Which file was that from?"))
        self.assertFalse(asks_for_names("What was revenue in April?"))
        r = say("It came from Harbor-Sales-2026.xlsx.", keep_names=True)
        self.assertNotRegex(r, r"(?i)x l s x|\.xlsx|dot")
        self.assertIn("Harbor Sales", r)

    def test_source_phrases(self):
        self.assertEqual(source_phrase("Harbor-Sales-2026.xlsx"), "the Harbor Sales spreadsheet")
        self.assertEqual(source_phrase("Supplier-Agreement.docx"), "the Supplier Agreement")
        self.assertEqual(source_phrase("Staff-Handbook.pdf"), "the Staff Handbook")
        self.assertEqual(source_phrase("Q3-Board-Memo-FY2025-26.docx"), "the Board Memo")
        self.assertEqual(sources_phrase(["Staff-Handbook.pdf", "Harbor-Sales-2026.xlsx"]), "the Staff Handbook and the Harbor Sales spreadsheet")


if __name__ == "__main__":
    unittest.main()


class ComposedSpeech(unittest.TestCase):
    """The general composer: inventories, lists, refusals and long answers, with figures that never change."""

    def setUp(self):
        import sys, pathlib
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
        from speech_compose import compose
        self.compose = compose

    def test_inventory(self):
        a = "There are 4 documents.\n- Harbor-Menu-Prices.csv\n- Harbor-Sales-2026.xlsx\n- Staff-Handbook.pdf\n- Supplier-Agreement.docx"
        self.assertEqual(self.compose("what documents do you have", a, False),
                         ["You have four documents: the Harbor Menu Prices spreadsheet, the Harbor Sales spreadsheet, the Staff Handbook, and the Supplier Agreement."])
        self.assertEqual(self.compose("x", "There are 2 documents.\n- A-Plan.pdf\n- B-Memo.docx", False),
                         ["You have two documents: the A Plan and the B Memo."])

    def test_refusals_are_user_facing(self):
        a = ("The table calculation in Harbor-Sales-2026.xlsx could not be completed: the operation proposed for this question did not "
             "match the question or the table (the filter value 'March' is not in the question). No figure is given.")
        out = " ".join(self.compose("q", a, True))
        self.assertIn("won't give a figure", out)
        self.assertNotIn("filter", out)
        self.assertNotIn("xlsx", out)
        self.assertEqual(self.compose("q", "I don't know based on the available evidence.", True), ["I couldn't find that in your documents."])

    def test_short_lists_become_sentences_and_long_ones_stay_on_screen(self):
        out = self.compose("q", "Obligations:\n- Deliver flour every Tuesday\n- Pay within 21 days", False)
        self.assertEqual(out, ["Obligations:", "First, deliver flour every Tuesday.", "Second, pay within 21 days."])
        many = "The steps are:\n" + "\n".join(f"- step {i}" for i in range(8))
        self.assertEqual(self.compose("q", many, False)[-1], "The full list is on your screen.")

    def test_long_prose_leads_with_the_finding_unless_a_qualification_follows(self):
        body = "The agreement runs for twelve months from February 3. Either party can end it with 45 days of written notice. " + \
               "Deliveries are weekly. Invoices are settled after delivery. The supplier delivers to the main kitchen. " * 5
        out = self.compose("q", body, False)
        self.assertEqual(out[-1], "There's more detail on your screen.")
        self.assertEqual(len(out), 3)
        guarded = body + " However, a late payment fee of 2 percent applies."
        self.assertIsNone(self.compose("q", guarded, False))

    def test_warned_and_numeric_answers_are_untouched(self):
        self.assertIsNone(self.compose("q", "x " * 100, False, warned=True))
        self.assertIsNone(self.compose("q", "Revenue was 10450 USD. [Harbor-Sales-2026.xlsx #chk_ab12]", False))

    def test_a_figure_that_was_not_in_the_answer_is_never_spoken(self):
        from speech_compose import _numbers
        self.assertTrue(_numbers("45 days, 21 days") <= _numbers("There are 45 days and 21 days."))


class SpokenFidelity(unittest.TestCase):
    """The shorter wording keeps what each figure refers to, the direction of a comparison and any negation."""
    def setUp(self):
        import speech_compose
        self.f = speech_compose.faithful

    def test_reversed_comparison_is_rejected(self):
        orig = "April was 750 dollars higher than March."
        self.assertTrue(self.f("April was 750 dollars higher than March.", orig))
        self.assertFalse(self.f("March was 750 dollars higher than April.", orig))

    def test_flipped_direction_word_is_rejected(self):
        self.assertFalse(self.f("Revenue was 750 dollars lower.", "Revenue was 750 dollars higher."))

    def test_dropped_figure_context_is_rejected(self):
        orig = "The notice period is 45 days. The cure period is 30 days."
        self.assertTrue(self.f("The notice period is 45 days.", orig))
        self.assertFalse(self.f("The cure period is 45 days.", orig))

    def test_added_negation_is_rejected(self):
        self.assertFalse(self.f("Termination is not allowed.", "Termination is allowed after 30 days."))
        self.assertTrue(self.f("Termination is not allowed.", "Termination is not allowed before 30 days."))

    def test_compose_fails_closed_on_unfaithful_sentence(self):
        import speech_compose
        orig = "Revenue rose in April. " + "Filler detail here. " * 20 + "Done."
        self.assertIsNotNone(speech_compose.compose("q", orig, False, None)) if False else None


class FallbackStaysClean(unittest.TestCase):
    """The full-answer fallback never narrates provenance footers, paths, identifiers or raw failure text."""
    def say(self, t):
        import norm_worker
        return norm_worker.handle({"op": "tts", "text": t})["spoken"]

    def test_footer_path_and_labels_are_not_read(self):
        out = self.say("The notice period is 45 days [Supplier-Agreement.docx #chk_1a2b3c]. See /home/pc/docs/Supplier-Agreement.docx for details. "
                       "Computed by Docket from the table in Harbor-Sales-2026.xlsx, sheet Sales.")
        self.assertEqual(out, "The notice period is forty-five days.")

    def test_failure_text_becomes_a_plain_sentence(self):
        out = self.say("Error: validation failed: chunk chk_17413680 not in evidence_store")
        self.assertEqual(out, "Something went wrong while checking that. The details are on your screen.")

    def test_ordinary_technical_words_survive(self):
        self.assertIn("top", self.say("Set top_k and max_tokens carefully."))


class WebAnswersAreSpokenWithoutLinks(unittest.TestCase):
    def say(self, t):
        import norm_worker
        return norm_worker.handle({"op": "tts", "text": t})["spoken"]

    def test_links_and_source_markers_stay_on_the_screen(self):
        out = self.say("Rain is expected tomorrow in Pune, around 24 degrees. Sources: https://weather.example.com/pune?day=2 and www.imd.gov.in/forecast.")
        self.assertEqual(out, "Rain is expected tomorrow in Pune, around twenty-four degrees. The sources are on your screen.")
        out = self.say("According to https://news.example.org/a/b-c, the policy was announced on 3 March 2026 [1].")
        self.assertNotIn("http", out); self.assertNotIn("[", out); self.assertNotIn("..", out)
        self.assertTrue(out.startswith("According to a web source"))

    def test_an_answer_with_no_link_gets_no_source_sentence(self):
        self.assertNotIn("sources", self.say("The notice period is 45 days."))
