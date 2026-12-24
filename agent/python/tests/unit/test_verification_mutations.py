"""Valid evidence is accepted; each kind of invalid evidence is rejected or downgraded (synthetic fixture family).

One two-document fixture ("Alpha Corp" and "Beta Corp", invented) and one correct answer. The answer is accepted by the audit, the
multi-source check and the completeness check. Every mutation below changes exactly one thing and must be caught by at least one
of them. A second block covers the false-negative repairs (valid evidence wrongly downgraded) together with the near-miss that
must still be rejected. No real document content and no model call.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from docket.intelligence import outcome
from docket.intelligence.query import citation_audit, completeness, multisource, verification

ALPHA = """## Segment performance
Table 1: Revenue by quarter, 2023 (USD thousands)
| Line | Quarter - Q1 | Quarter - Q2 | Quarter - Q3 | Quarter - Q4 |
|---|---|---|---|---|
| Total revenue | 100 | 120 | 130 | 150 |
| Costs | 61 | 71 | 76 | 81 |
"""
BETA = """## Segment performance
Table 1: Revenue by quarter, 2023 (USD thousands)
| Line | Quarter - Q1 | Quarter - Q2 | Quarter - Q3 | Quarter - Q4 |
|---|---|---|---|---|
| Total revenue | 70 | 75 | 80 | 90 |
| Costs | 40 | 45 | 50 | 55 |
"""
Q = "How much larger was Alpha Corp's total revenue in Q4 2023 than Beta Corp's?"
TA, TB = "[alpha_report.pdf #c_alpha]", "[beta_report.pdf #c_beta]"
GOOD = (f"Alpha Corp's total revenue in Q4 2023 was 150 USD thousands {TA}, while Beta Corp's was 90 USD thousands {TB}. "
        f"The difference is 150 - 90 = 60 USD thousands.")


def passage(text, name, label, version):
    return SimpleNamespace(text=text, source_display_name=name, citation_label=label, chunk_id=label.split("#")[1].rstrip("]"),
                           evidence_version_id=version, heading="Segment performance", location="page 1")


def cited():
    return [passage(ALPHA, "alpha_report.pdf", TA, "ev_a"), passage(BETA, "beta_report.pdf", TB, "ev_b")]


def judge(answer, question=Q, passages=None, allowed=("ev_a", "ev_b")):
    """(audit record, multi-source gap, completeness report) for one answer over the fixture."""
    passages = cited() if passages is None else passages
    rec = citation_audit.audit(answer, passages, allowed_version_ids=allowed, question=question,
                               retrieved=[(p.chunk_id, p.text) for p in passages])
    gap = multisource.check(question, answer, passages)
    comp = completeness.check_completeness(question, answer, passages, [("ev_a",), ("ev_b",)])
    return rec, gap, comp


def accepted(answer, **kw):
    rec, gap, comp = judge(answer, **kw)
    return not rec["violations"] and gap is None and (comp is None or comp.status == "verified")


def codes(rec):
    return {v["code"] for v in rec["violations"]}


def test_the_valid_answer_is_accepted():
    rec, gap, comp = judge(GOOD)
    assert rec["violations"] == [] and gap is None and comp.status == "verified"
    assert rec["checked"]["derivations"][0]["operation"] == "diff"


MUTATIONS = {
    "wrong_entity": GOOD.replace("Beta Corp's was 90", "Gamma Corp's was 90"),
    "wrong_period": GOOD.replace("Q4 2023 was 150", "Q3 2023 was 130").replace("was 90 USD", "was 80 USD").replace("150 - 90 = 60", "130 - 80 = 50"),
    "wrong_unit": GOOD.replace("150 USD thousands", "150 GBP thousands"),
    "wrong_operation": GOOD.replace("The difference is 150 - 90 = 60 USD thousands.", "Together they are 150 + 90 = 240 USD thousands."),
    "wrong_operand": GOOD.replace("150 - 90 = 60", "150 - 80 = 70"),
    "wrong_citation": GOOD.replace(f"was 150 USD thousands {TA}", f"was 150 USD thousands {TB}"),
    "missing_source_evidence": GOOD.replace("was 90 USD", "was 77 USD").replace("150 - 90 = 60", "150 - 77 = 73"),
    "unsupported_extra_claim": GOOD + f" Beta Corp was founded in 1987 {TB}.",
}


@pytest.mark.parametrize("name", sorted(MUTATIONS))
def test_each_mutation_of_the_valid_answer_is_not_accepted(name):
    assert accepted(GOOD)
    assert not accepted(MUTATIONS[name]), f"{name}: the mutated answer was accepted"


def test_a_scale_label_that_contradicts_the_table_caption_is_not_accepted():
    assert accepted(GOOD)
    wrong = GOOD.replace("USD thousands", "USD millions")
    assert not accepted(wrong)
    rec, _gap, _comp = judge(wrong)
    assert rec["checked"]["scale_mismatch"] and set(rec["checked"]["unsupported_figures"]) >= {"150", "90"}
    # any scale the caption does not declare is rejected
    assert not accepted(GOOD.replace("USD thousands", "USD billions"))


def test_a_scale_word_that_agrees_with_the_caption_is_accepted_and_one_with_no_scale_is_left_alone():
    assert accepted(GOOD)
    assert accepted(GOOD.replace(" USD thousands", " USD"))  # no scale word: nothing to compare
    assert verification.declared_scale("Revenue (USD '000)") == 3 and verification.declared_scale("Revenue (GBP m)") == 6
    assert verification.declared_scale("Revenue (USD thousands, GBP millions)") is None  # two scales: undeclared, never a guess


def test_an_unauthorized_source_is_rejected_and_withdrawn_by_the_audit():
    rec, _gap, _comp = judge(GOOD, allowed=("ev_a",))
    assert rec["unauthorized"] is True and citation_audit.UNAUTHORIZED in codes(rec) and len(rec["rejected"]) == 1


def test_a_missing_source_makes_a_total_incomplete_and_a_complete_one_is_accepted():
    question = "What is the total revenue of Alpha Corp and Beta Corp combined in Q4 2023?"
    both = f"Alpha Corp's revenue was 150 {TA} and Beta Corp's was 90 {TB}, so combined 240 USD thousands."
    assert multisource.check(question, both, cited()) is None
    no_total = f"Alpha Corp's revenue was 150 {TA} and Beta Corp's was 90 {TB}."
    assert multisource.check(question, no_total, cited())["code"] == "sum_incomplete"
    only_alpha = f"Alpha Corp's revenue was 150 {TA}."
    assert multisource.check("What is the total of alpha_report.pdf and beta_report.pdf combined?", only_alpha, cited()[:1])["code"] == "sum_incomplete"


# --- false negatives: valid evidence wrongly downgraded -------------------------------------------------------------------

def test_a_difference_question_that_says_total_is_not_a_sum_request():
    assert multisource.asks_for_total(Q) is False
    assert multisource.asks_for_total("What is the total revenue of Alpha Corp and Beta Corp?") is True
    assert multisource.asks_for_total("How much more revenue did they have in total than before?") is True  # an explicit sum word still asks


HANDBOOK = "## Resignation\nEmployees at Grade 5 and above must give 3 months notice of resignation. Other staff give 1 month.\n"


def handbook():
    return [passage(HANDBOOK, "handbook.pdf", "[handbook.pdf #h1]", "ev_h")]


def test_a_hedged_inference_after_a_quotation_is_not_an_unsupported_entity():
    q = "How much notice must a Grade 6 employee give when resigning?"
    answer = ('The context does not give Grade 6 directly. It says "Employees at Grade 5 and above must give 3 months notice of resignation." '
              "Based on this, it can be inferred that Grade 6 employees must give 3 months notice [handbook.pdf #h1].")
    rec = citation_audit.audit(answer, handbook(), allowed_version_ids=None, question=q)
    assert rec["violations"] == []
    assert citation_audit._entities("Likely Acme Corp must do this. Based on this, they agree.") == {"Acme Corp"}
    # the same sentence naming something the passage does not hold is still caught
    bad = answer.replace("Based on this", "Zephyr Holdings confirms this")
    assert citation_audit.IRRELEVANT in codes(citation_audit.audit(bad, handbook(), allowed_version_ids=None, question=q))


def test_a_month_abbreviation_and_a_period_boundary_day_are_not_unsupported_but_other_days_are():
    passages = [passage("## Budget\nThe financial year is April 2024 to March 2025.\n| Service | Apr | Mar |\n|---|---|---|\n| Libraries | 221 | 310 |\n", "b.docx", "[b.docx #b1]", "ev_b")]
    q = "What was the March 2025 Libraries figure?"
    ok = "The March 2025 (Mar) Libraries figure was 310 [b.docx #b1]. The year runs from 1 April 2024 to 31 March 2025 [b.docx #b1]."
    assert citation_audit.audit(ok, passages, allowed_version_ids=None, question=q)["violations"] == []
    for wrong in (ok.replace("31 March", "15 March"), ok.replace("(Mar)", "(Mar) of 2026 on 7 March")):
        assert citation_audit.audit(wrong, passages, allowed_version_ids=None, question=q)["violations"], wrong
    # a question that asks for a date gets no exemption
    assert citation_audit._boundary_days(["It ended on 31 March 2025."], "When did it end?", ["March 2025"]) == set()
    # a month the passages never name gets none either
    assert citation_audit._boundary_days(["It ended on 30 June 2025."], "What happened?", ["March 2025"]) == set()


def test_the_long_form_of_a_name_the_question_gave_is_held_only_when_the_documents_print_it():
    q = "What fee would Pinewood owe under the Helix agreement?"
    cited_ = [passage("## Fees\nThe early termination fee is 25 percent.\n", "helix_msa.docx", "[helix_msa.docx #m1]", "ev_m")]
    answer = "Pinewood Dental Group would owe an early termination fee of 25 percent [helix_msa.docx #m1]."
    shown = [("m1", cited_[0].text), ("m0", "This agreement is between Helix and Pinewood Dental Group.")]
    assert citation_audit.audit(answer, cited_, allowed_version_ids=None, question=q, retrieved=shown)["violations"] == []
    assert citation_audit.IRRELEVANT in codes(citation_audit.audit(answer, cited_, allowed_version_ids=None, question=q, retrieved=shown[:1]))
    other = answer.replace("Pinewood Dental Group", "Oakwood Dental Group")  # a look-alike leading word is never attested by the question
    assert citation_audit.IRRELEVANT in codes(citation_audit.audit(other, cited_, allowed_version_ids=None, question=q, retrieved=shown))


def test_completeness_does_not_owe_dates_pointers_or_the_organisation_name_row():
    q = "By how much does the revised report change the March 2025 Libraries figure compared with the original?"
    original = ("## Report\nCabinet approved the 2024/25 budget on 6 March 2024.\nGeneral fund reserves at 31 March 2025 stood at GBP 14.2 million.\n"
                "Segment spend is analysed by month in Table 1.\n| Service | Mar |\n|---|---|\n| Libraries | 208 |\n")
    revised = "## Report\n| Service | Mar |\n|---|---|\n| Libraries | 310 |\n"
    ps = [passage(original, "o.pdf", "[o.pdf #o1]", "ev_o"), passage(revised, "r.docx", "[r.docx #r1]", "ev_r")]
    answer = "Libraries in March 2025 were 208 in the original [o.pdf #o1] and 310 in the revised report [r.docx #r1]; the change is 102."
    assert completeness.check_completeness(q, answer, ps, [("ev_o",), ("ev_r",)]).status == "verified"
    # a figure the original genuinely owes is still owed
    answer_missing = "Libraries in March 2025 were 310 in the revised report [r.docx #r1]."
    assert completeness.check_completeness(q, answer_missing, ps, [("ev_o",), ("ev_r",)]).status == "incomplete"
    # a question that asks for the date keeps the date sentence
    asked = completeness.check_completeness("When did Cabinet approve the budget in the original report and what did the revised report say?", "It said 310 [r.docx #r1].", ps, [("ev_o",), ("ev_r",)])
    assert asked.status == "incomplete"


def test_a_document_with_no_identified_obligation_is_complete_when_the_answer_used_a_figure_it_alone_prints():
    ps = [passage("Sheet: hc | Row: 13\nDepartment: Company total\nQ4: 773\n", "headcount.xlsx", "[headcount.xlsx #p1]", "ev_p"),
          passage("## Bands\n| Grade | Minimum |\n|---|---|\n| Grade 1 | 24,000 |\n", "bands.docx", "[bands.docx #p2]", "ev_q")]
    q = "What would the salary bill be if every employee at the end of 2024 were paid the Grade 1 minimum?"
    used = "There were 773 employees [headcount.xlsx #p1] and the minimum is 24,000 [bands.docx #p2]: 773 x 24,000 = 18,552,000."
    assert completeness.check_completeness(q, used, ps, [("ev_p",), ("ev_q",)]).status == "verified"
    unused = "The minimum is 24,000 [bands.docx #p2] but I do not know the headcount [headcount.xlsx #p1]."
    assert completeness.check_completeness(q, unused, ps, [("ev_p",), ("ev_q",)]).status == "unverified"


def test_a_table_fallback_is_complete_only_when_the_audit_verified_the_calculation():
    table = {"status": "fallback", "contract": {"numeric": True}}
    verified = SimpleNamespace(answer="x", abstained=False, table_query=table, completeness=None,
                               answer_checks={"violations": [], "checked": {"numeric_support": True, "derivations": [{"operation": "ratio", "value": "110.21"}]}})
    assert outcome.classify(verified) == outcome.AnswerOutcome.COMPLETE
    for broken in ({"violations": [], "checked": {"numeric_support": True}},
                   {"violations": [{"code": "numeric_unsupported"}], "checked": {"numeric_support": False, "derivations": [{"operation": "ratio"}]}}):
        assert outcome.classify(SimpleNamespace(answer="x", abstained=False, table_query=table, completeness=None, answer_checks=broken)) == outcome.AnswerOutcome.PARTIAL


def test_a_file_name_with_underscore_digits_is_not_rewritten_as_subscripts():
    from docket.intelligence.query.latex import normalize_latex

    line = "Cited source: meridian_bank_interim_statements_h1_2025.pdf, Table 2: Key ratios (page 1)"
    assert normalize_latex(line) == line
    assert normalize_latex("see report_v2_2024.docx and x2_3") .startswith("see report_v2_2024.docx")
    assert "report_v2_2024" in normalize_latex("see report_v2_2024.docx")


def test_the_engines_single_typed_figure_is_reported_and_nothing_else():
    from docket.operations.status import resolved_value

    def result(table, abstained=False):
        return SimpleNamespace(table_query=table, abstained=abstained)

    lookup = {"status": "answered", "result": None, "operands": [{"number": "1090", "unit": "mwh"}]}
    assert resolved_value(result(lookup)) == {"number": "1090", "unit": "mwh"}
    computed = {"status": "answered", "result": "1500", "rounded": "1500", "unit": "rupees", "operands": [{"number": "8000"}, {"number": "6500"}]}
    assert resolved_value(result(computed)) == {"number": "1500", "unit": "rupees"}
    assert resolved_value(result({**lookup, "operands": lookup["operands"] * 2})) is None  # two operands, no calculation: no single figure
    assert resolved_value(result({**lookup, "answer_status": "partial"})) is None
    assert resolved_value(result({**lookup, "status": "fallback"})) is None
    assert resolved_value(result(lookup, abstained=True)) is None
    assert resolved_value(result({**computed, "groups": [{"group": "a"}]})) is None
    assert resolved_value(SimpleNamespace()) is None
