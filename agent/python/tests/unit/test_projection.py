"""Source-supported projections (`intelligence/tables/projection.py`) and their use by the candidate generator under the
ablation variants A1 / A2. Everything is synthetic and in memory: no database, no model, no real library.
"""

from __future__ import annotations

import pytest
from test_candidates import PENGUINS, power, record, run  # noqa: F401  (hand-built record helpers)

from docket.intelligence.tables import candidates as cand
from docket.intelligence.tables.candidates import A0, A1, A2, extract_constraints
from docket.intelligence.tables.projection import (
    measure_qualifiers, propagate_header_years, source_aliases, units_in,
)

# ---------------------------------------------------------------------------------------------------------------
# projection functions
# ---------------------------------------------------------------------------------------------------------------


def test_year_propagation_three_independent_runs():
    sa = "Seasonally adjusted"
    parts = [
        ["Line"],
        [sa, "Aug."], [sa, "Sept."], [sa, "Oct. 2023"], [sa, "Nov."], [sa, "Dec."], [sa, "Jan. r"], [sa, "Feb. r 2024"], [sa, "March p"],
        ["Other", "Nov."], ["Other", "Dec. 2022"], ["Other", "Jan."],     # a second run: wraps into 2023
        ["2019", "Mar."], ["2019", "Apr."],                               # explicit years in their own part
        ["Third", "Dec. 2023"], ["Third", "Jan."], ["Third", "Feb. 2023"],  # anchors disagree with the sequence
        ["Fourth", "May"], ["Fourth", "Jun"],                              # no anchor at all
    ]
    got = propagate_header_years(parts)
    assert got[0] == (None, "unresolved")
    assert got[1:9] == [("2023", "inferred_by_sequence"), ("2023", "inferred_by_sequence"), ("2023", "explicit"),
                        ("2023", "inferred_by_sequence"), ("2023", "inferred_by_sequence"), ("2024", "inferred_by_sequence"),
                        ("2024", "explicit"), ("2024", "inferred_by_sequence")]
    assert got[9:12] == [("2022", "inferred_by_sequence"), ("2022", "explicit"), ("2023", "inferred_by_sequence")]
    assert got[12:14] == [("2019", "explicit"), ("2019", "explicit")]
    # a run whose anchors contradict the month sequence keeps only what it states, and never guesses the middle
    assert got[14:17] == [("2023", "explicit"), (None, "unresolved"), ("2023", "explicit")]
    assert got[17:19] == [(None, "unresolved"), (None, "unresolved")]


def test_year_propagation_ignores_price_base_years_and_footnote_letters():
    got = propagate_header_years([["2024", "May r", "Billions of chained (2017) dollars"], ["2024", "June p", "Billions of chained (2017) dollars"]])
    assert got == [("2024", "explicit"), ("2024", "explicit")]
    assert propagate_header_years([["A", "Jan."], ["A", "Mar."]]) == [(None, "unresolved")] * 2  # not consecutive: separate runs


def test_source_aliases_need_matching_initials_and_are_never_built_in():
    found = source_aliases(["Personal consumption expenditures (PCE)", "Gross domestic product (GDP)", "Less: Value of the item (VI)",
                            "Total sales (XYZ)", "Net exports (NE)", "Net exports (NX)"])
    assert found["pce"] == ("personal", "consumption", "expenditures") and found["gdp"] == ("gross", "domestic", "product")
    assert found["vi"] == ("value", "of", "the", "item")  # small words may be skipped
    assert "xyz" not in found                               # initials do not match: not an alias
    assert "ne" in found and "nx" not in found
    assert source_aliases(["Alpha beta (AB)", "Another body (AB)"]) == {"ab": ("alpha", "beta")} or "ab" not in source_aliases(
        ["Alpha beta (AB)", "Aardvark base (AB)"])  # a conflicting definition is dropped
    assert source_aliases(["Anything without a definition", "Rate (percent)"]) == {}


def test_measure_qualifiers_and_units_closed_lexicon():
    q = measure_qualifiers
    assert q(["Percent change from preceding period"]) == {"percent_change"}
    assert q(["Change from preceding month"]) == {"change"}
    assert q(["Price index (2017=100)"]) == {"index"}
    assert q(["Billions of chained (2017) dollars"]) == {"level"}
    assert q(["Unemployment rate"]) == {"rate"}
    assert q(["Share (%)"]) == {"percent_change"} and q(["Share (%)"], strict=True) == {"level"}
    assert units_in(["Billions of dollars"]) == {"billion", "dollar"}
    assert units_in(["Thousand megawatthours"]) == {"thousand", "megawatthour"}
    assert units_in(["Share (%)"]) == {"percent"} and units_in(["Name"]) == frozenset()


# ---------------------------------------------------------------------------------------------------------------
# construction defects (item 4)
# ---------------------------------------------------------------------------------------------------------------


def test_price_base_years_are_not_periods_only_with_the_fixes():
    q = "What was the percent change in chained (2017) dollars and the index (2017=100) in Dec. 2023, constant 2015 dollars?"
    assert [p.raw for p in extract_constraints(q).periods] != [p.raw for p in extract_constraints(q, True).periods]
    assert [p.raw for p in extract_constraints(q, True).periods] == ["Dec. 2023"]
    assert "chained" in extract_constraints(q, True).tokens  # still a content word


def test_difference_and_count_cues_with_the_fixes():
    cues = lambda q: set(extract_constraints(q, True).operation_cues)  # noqa: E731
    assert "difference" not in cues("What was the percent change from the preceding period for Durable goods?")
    assert "difference" not in cues("What was the change in Durable goods in 2023?")
    assert "difference" in cues("How much did Alpha grow from 2022 to 2023?")
    assert "difference" in cues("What was the change between 2022 and 2023 for Alpha?")
    assert cues("How many more Adelie than Gentoo penguins are there?") >= {"difference"}
    assert "count" not in cues("How many more Adelie than Gentoo penguins are there?")
    assert "count" in cues("How many penguins are there?") and "count" in cues("What is the number of penguins?")
    assert "count" in cues("How many penguins weigh more than 5000 grams?")  # a threshold, not a comparison of two counts
    assert "difference" in extract_constraints("What was the percent change from 2022 to 2023?").operation_cues  # A0 defect kept
    c = extract_constraints("How many penguins weigh at least 4000 grams and no fewer than 3 years?", True)
    assert [(t.op, str(t.number)) for t in c.thresholds] == [("gte", "4000"), ("gte", "3")] and "min" not in c.operation_cues


# ---------------------------------------------------------------------------------------------------------------
# generation under the variants
# ---------------------------------------------------------------------------------------------------------------


def _pdf(anchors=("Oct. 2023", "Feb. r 2024"), name="income.pdf", version="vi"):
    months = ["Aug.", "Sept.", anchors[0], "Nov.", "Dec.", "Jan. r", anchors[1], "March p"]
    sa = "Seasonally adjusted at annual rates"
    columns = ["Line", *[(f"{sa} / {m}", [sa, m]) for m in months]]
    return record(columns, [["Personal income", 1, 2, 3, 4, 5, 6, 7, 8], ["Personal outlays", 11, 12, 13, 14, 15, 16, 17, 18]],
                  name=name, version=version, kind="workbook")


def _pick(question, rec, variant=A2, **kwargs):
    gen, sel = run(question, rec, variant=variant, **kwargs)
    return gen, sel


def test_year_propagation_binds_a_period_the_flat_header_does_not_state():
    question = "What were personal outlays in December 2023?"
    gen0, sel0 = _pick(question, _pdf(), A0)
    assert sel0.status != "selected"          # A0: period_unbound, the year is only printed on some columns
    gen1, sel1 = _pick(question, _pdf(), A1)
    assert sel1.status == "selected" and sel1.candidate.plan.columns == ["Seasonally adjusted at annual rates / Dec."]
    assert sel1.candidate.features["year_provenance"] == ["inferred_by_sequence"]
    _, sel2 = _pick("What were personal outlays in January 2024?", _pdf(), A2)
    assert sel2.candidate.plan.columns == ["Seasonally adjusted at annual rates / Jan. r"]
    # the wrong year for that month stays unbound: December 2024 is not in the table
    gen, sel = _pick("What were personal outlays in December 2024?", _pdf(), A2)
    assert sel.status == "unresolved" and gen.candidates == [] and gen.rejected["period_unbound"] > 0
    # anchors that contradict the sequence leave the unanchored columns unresolved: no guess for December 2023
    gen, sel = _pick(question, _pdf(anchors=("Oct. 2023", "Feb. r 2023")), A2)
    assert sel.status != "selected"


def test_source_alias_binds_the_acronym_the_table_defines():
    defined = record(["Line", "Billions"], [["Personal consumption expenditures (PCE)", 100], ["Gross private investment", 50]],
                     name="a.csv", version="va")
    question = "What was PCE in Billions?"
    assert run(question, defined, variant=A0)[1].status != "selected"
    gen, sel = run(question, defined, variant=A2)
    assert sel.status == "selected" and sel.candidate.plan.filters[0].value == "Personal consumption expenditures (PCE)"
    # the definition may sit in the preamble while the row says the expansion
    elsewhere = record(["Line", "Billions"], [["Personal consumption expenditures", 100], ["Gross private investment", 50]],
                       name="b.csv", version="vb")
    elsewhere["tables"][0]["preamble"] = ["Personal consumption expenditures (PCE) and investment"]
    gen, sel = run(question, elsewhere, variant=A2)
    assert sel.status == "selected" and sel.candidate.plan.filters[0].value == "Personal consumption expenditures"
    # an acronym whose initials do not match the label is not bound to it, and nothing else is substituted
    wrong = record(["Line", "Billions"], [["Personal consumption expenditures (PCX)", 100], ["Gross private investment", 50]],
                   name="c.csv", version="vc")
    gen, sel = run("What was PCX in Billions?", wrong, variant=A2)
    assert sel.status != "selected" or sel.candidate.plan.filters[0].value != "Gross private investment"
    gen, sel = run("What was PCI in Billions?", defined, variant=A2)
    assert sel.status == "unresolved" and gen.unbound_entities == ["PCI"]


def test_recovered_caption_pins_the_table_and_is_marked():
    one = record(["Name", "Mass g"], [["Cy", 1]], name="bea.pdf", version="v1")
    two = record(["Name", "Mass g"], [["Cy", 2]], name="bea.pdf", version="v2")
    hook = lambda version_id, table: ("Table 2.3.5. Mass by name",) if version_id == "v2" else ()  # noqa: E731
    question = "In Table 2.3.5 what is the Mass g of Cy?"
    gen, sel = run(question, one, two, variant=A1, captions=hook)
    assert sel.status == "selected" and sel.candidate.version_id == "v2"
    assert sel.candidate.features["caption_provenance"] == "recovered"
    gen, sel = run(question, one, two, variant=A0, captions=hook)  # the hook is ignored by A0
    assert all("caption_provenance" not in c.features for c in gen.candidates)
    assert sel.status != "selected" or sel.candidate.version_id != "v2"


def _level_vs_change(path_labels=True):
    rows = [("section", "Percent change from preceding period"), (["Durable goods", 0.5], ["Percent change from preceding period"]),
            ("section", "Billions of dollars"), (["Durable goods", 300], ["Billions of dollars"])]
    return record(["Line", "Value"], rows, name="gdp.pdf", version="vq", kind="workbook")


def test_section_path_and_question_qualifier_select_the_matching_section():
    rec = _level_vs_change()
    gen, sel = run("What was the percent change from the preceding period for Durable goods?", rec, variant=A2)
    assert sel.status == "selected"
    assert sel.candidate.plan.filters[0].value == "Percent change from preceding period / Durable goods"
    gen, sel = run("What were Durable goods in billions of dollars?", rec, variant=A2)
    assert sel.status == "selected" and sel.candidate.plan.filters[0].value == "Billions of dollars / Durable goods"
    assert gen.rejected.get("measure_qualifier", 0) == 0  # the section words alone separate them here


def test_qualifier_hard_rejections():
    cols = [("Line", ["Line"]), ("Gas level", ["Gas", "Billions of dollars"]), ("Gas change", ["Gas", "Change from preceding period"]),
            ("Gas percent change", ["Gas", "Percent change from preceding period"])]
    rows = [["Alpha", 100, 5, 5.0], ["Beta", 200, 10, 5.0]]
    rec = record(cols, rows, name="gas.csv", version="vg")
    gen, sel = run("What was the percent change in Gas for Alpha?", rec, variant=A2)
    assert sel.status == "selected" and sel.candidate.plan.columns == ["Gas percent change"] and gen.rejected["measure_qualifier"] > 0
    gen, sel = run("What was the change in Gas for Alpha?", rec, variant=A2)
    assert sel.status == "selected" and sel.candidate.plan.columns == ["Gas change"]
    gen, sel = run("What was Gas in billions of dollars for Alpha?", rec, variant=A2)
    assert sel.status == "selected" and sel.candidate.plan.columns == ["Gas level"]
    # a qualifier the question never mentions costs the candidate: the plain measure wins by more than the margin
    gen, sel = run("What was the Gas for Alpha?", rec, variant=A2)
    assert sel.candidate.plan.columns == ["Gas level"] and sel.status == "selected"
    # a question for a percent change with only level columns is refused, not answered with a level
    only_level = record([("Line", ["Line"]), ("Gas level", ["Gas", "Billions of dollars"])], [["Alpha", 100]], name="g.csv", version="vl")
    gen, sel = run("What was the percent change in Gas for Alpha?", only_level, variant=A2)
    assert sel.status != "selected" and gen.rejected.get("measure_qualifier", 0) > 0
    # ...but an absolute change between two named periods is computed by a difference over levels
    two = record([("Line", ["Line"]), ("Gas 2023", ["Gas", "2023", "Billions of dollars"]), ("Gas 2024", ["Gas", "2024", "Billions of dollars"])],
                 [["Alpha", 100, 130]], name="g2.csv", version="v2")
    gen, sel = run("What was the change in Gas for Alpha from 2023 to 2024?", two, variant=A2)
    assert sel.status == "selected" and sel.candidate.plan.operation == "difference"


def test_generation_versus_consumption_and_previous_versus_current_period():
    rec = record(["Region", "Net Generation Gas", "Net Consumption Gas", "Current period", "Previous period"],
                 [["Alpha", 10, 20, 7, 3], ["Beta", 11, 21, 8, 4]], name="e.csv", version="ve")
    for variant in (A0, A2):
        _, sel = run("What was the net generation of gas for Alpha?", rec, variant=variant)
        assert sel.candidate.plan.columns == ["Net Generation Gas"]
        _, sel = run("What was the net consumption of gas for Alpha?", rec, variant=variant)
        assert sel.candidate.plan.columns == ["Net Consumption Gas"]
        _, sel = run("What was the previous period for Beta?", rec, variant=variant)
        assert sel.candidate.plan.columns == ["Previous period"]
        _, sel = run("What was the current period for Beta?", rec, variant=variant)
        assert sel.candidate.plan.columns == ["Current period"]


def test_similar_entity_names_and_an_absent_entity():
    rec = record(["Region", "Sales"], [["North", 1], ["North East", 2], ["South", 3]], name="r.csv", version="vr")
    for variant in (A0, A2):
        assert run("What were the Sales of North?", rec, variant=variant)[1].candidate.plan.filters[0].value == "North"
        assert run("What were the Sales of North East?", rec, variant=variant)[1].candidate.plan.filters[0].value == "North East"
        gen, sel = run("What were the Sales of West?", rec, variant=variant)
        assert sel.status == "unresolved" and any("West" in e for e in gen.unbound_entities) and gen.candidates == []


def test_difference_sides_must_share_units():
    bn = cand._Col({}, "a", ["Revenue", "Billions of dollars"], True, False, "numeric", [], [])
    pct = cand._Col({}, "b", ["Revenue", "Percent"], True, False, "numeric", [], [])
    bare = cand._Col({}, "c", ["Revenue"], True, False, "numeric", [], [])
    assert cand._units_incompatible(bn, pct) and cand._units_incompatible(bn, bare)
    assert not cand._units_incompatible(bn, bn)
    # the generator rejects the program under A2 only
    rec = record([("Line", ["Line"]), ("Rev 1", ["Rev", "2023", "Billions of dollars"]), ("Rev 2", ["Rev", "2024", "Billions of dollars"])],
                 [["Alpha", 10, 20], ["Beta", 30, 45]], name="u.csv", version="vu")
    gen, sel = run("What is the difference in Rev for Alpha between 2023 and 2024?", rec, variant=A2)
    assert sel.status == "selected" and sel.candidate.plan.operation == "difference"
    mixed = record([("Line", ["Line"]), ("Rev 1", ["Rev", "2023", "Billions of dollars"]), ("Rev 2", ["Rev", "2024", "Percent"])],
                   [["Alpha", 10, 20], ["Beta", 30, 45]], name="m.csv", version="vm")
    gen, sel = run("What is the difference in Rev for Alpha between 2023 and 2024?", mixed, variant=A2)
    assert not any(c.plan.operation == "difference" for c in gen.candidates)


# ---------------------------------------------------------------------------------------------------------------
# counterfactuals under A2: the selection must not move for reasons that are not in the question
# ---------------------------------------------------------------------------------------------------------------

_Q = "What was the net generation of natural gas in January 2025?"


def _sig(rec, question=_Q):
    gen, sel = run(question, rec, variant=A2)
    assert sel.status == "selected", (sel.reason, [(c.signature, c.score) for c in gen.candidates[:3]])
    return sel.candidate.signature


def test_a2_counterfactual_values_order_names_and_unfamiliar_measures():
    base = _sig(power())
    assert base == _sig(power(gas={("2024", "January"): 5, ("2024", "February"): 6, ("2024", "March"): 7,
                                   ("2025", "January"): 99, ("2025", "February"): 1, ("2025", "March"): 2}))
    assert base == _sig(power(order=True))
    unfamiliar = record(["Region", "Zorbulence Flux", "Blimp Ratio"], [["Alpha", 5, 6], ["Beta", 7, 8]], name="z.csv", version="vz")
    _, sel = run("What was the Zorbulence Flux of Beta?", unfamiliar, variant=A2)
    assert sel.status == "selected" and sel.candidate.plan.columns == ["Zorbulence Flux"]
    # nested headers: parent and child renamed, token order kept
    for parent, child in (("Natural Gas", "Net Generation"), ("Gas Natural", "Generation Net")):
        nested = record(["Region", (f"{parent} / {child}", [parent, child]), (f"{parent} / Capacity", [parent, "Capacity"]),
                         ("Coal / Net Generation", ["Coal", "Net Generation"])], [["Alpha", 10, 20, 30]], name="n.csv", version="vn")
        _, sel = run("What was the net generation of natural gas for Alpha?", nested, variant=A2)
        assert sel.status == "selected" and sel.candidate.plan.columns == [f"{parent} / {child}"], parent


def test_a2_counterfactual_distractors_never_produce_a_confident_wrong_pick():
    distractors = [("Net Generation Natural Gas Percent Change", lambda v: v // 10),
                   ("Net Generation Natural Gas Change", lambda v: v - 1),
                   ("Net Generation Natural Gas Index", lambda v: v + 7)]
    for name, fn in distractors:
        gen, sel = run(_Q, power(extra=(name, fn)), variant=A2)
        assert sel.status == "selected" and sel.candidate.plan.columns == ["Net Generation Natural Gas"], name
        assert sel.margin >= 0.75
    # asking for the qualifier selects the distractor; asking for neither never answers from the wrong series silently
    gen, sel = run("What was the net generation of natural gas index in January 2025?",
                   power(extra=("Net Generation Natural Gas Index", lambda v: v + 7)), variant=A2)
    assert sel.status == "selected" and sel.candidate.plan.columns == ["Net Generation Natural Gas Index"]
    gen, sel = run("What was the net generation of natural gas percent change in January 2025?", power(), variant=A2)
    assert sel.status != "selected" or sel.candidate.plan.columns != ["Net Generation Natural Gas"]


def test_variant_names_and_presets():
    assert (A0.name, A1.name, A2.name) == ("A0", "A1", "A2")
    assert A1.captions and A1.year_propagation and not (A1.aliases or A1.qualifiers or A1.construction_fixes)
    assert all((A2.year_propagation, A2.aliases, A2.qualifiers, A2.construction_fixes, A2.captions))
    assert not any((A0.year_propagation, A0.aliases, A0.qualifiers, A0.construction_fixes, A0.captions))
    with pytest.raises(Exception):
        A0.aliases = True  # frozen
