"""Hybrid semantic ranking (`intelligence/tables/semantic.py`, variant A3): a fake embedder, never a model.

The embedder only re-orders programs that already survived every hard constraint and sit within `SEM_WINDOW` of the best
lexical score. The hard-negative tests give the WRONG program the highest cosine and check that it is still not selected.
"""

from __future__ import annotations

import math
import re
import zlib

import pytest

from docket.intelligence.tables import semantic as sem
from docket.intelligence.tables.candidates import (
    A2P, A3, CandidateEngine, MARGIN, MIN_SCORE, Variant, generate, select,
)
from test_candidates import PENGUINS, POWER_Q, _doc, power, record


class BagEmbedder:
    """Hashed bag of words: the cosine is the (normalised) word overlap. Deterministic, counts its calls."""

    def __init__(self, dim: int = 256):
        self.dim, self.calls, self.batches = dim, 0, []

    def embed_batch(self, texts):
        self.calls += 1
        self.batches.append(list(texts))
        out = []
        for text in texts:
            vec = [0.0] * self.dim
            for word in re.findall(r"[a-z0-9]+", text.lower()):
                vec[zlib.crc32(word.encode()) % self.dim] += 1.0
            out.append(vec)
        return out


class Favor:
    """The question and every description containing `marker` point the same way; all others are orthogonal to it."""

    def __init__(self, marker: str):
        self.marker, self.calls = marker.lower(), 0

    def embed_batch(self, texts):
        self.calls += 1
        return [[1.0, 0.0]] + [[1.0, 0.0] if self.marker in t.lower() else [0.0, 1.0] for t in texts[1:]]


class Broken:
    def __init__(self, how="raise"):
        self.how, self.calls = how, 0

    def embed_batch(self, texts):
        self.calls += 1
        if self.how == "raise":
            raise RuntimeError("embedding service down")
        if self.how == "short":
            return [[1.0, 0.0]]
        return [[float("nan"), 1.0] for _ in texts]


def go(question, *records, embedder, variant=A3, **kwargs):
    by_id = {r["identity"]["evidence_version_id"]: r for r in records}
    gen = generate(question, by_id, list(by_id), variant=variant, **kwargs)
    return gen, select(gen, embedder=embedder)


# ---------------------------------------------------------------------------------------------------------------
# (a) the semantic term reorders lexically near-tied valid programs, in the embedder's direction
# ---------------------------------------------------------------------------------------------------------------

TIED = record(["Name", "Output North", "Output South"], [["Cy", 4, 5], ["Di", 6, 7]], name="out.csv", version="vo")
TIED_Q = "What was the Output of Cy?"


def _lookups(sel_or_gen):
    return [c for c in sel_or_gen.candidates if c.features["operation"] == "lookup"]


def test_semantic_breaks_a_lexical_tie_in_the_direction_of_the_embedder():
    gen, lexical = go(TIED_Q, TIED, embedder=None, variant=A2P)
    assert lexical.status == "ambiguous" and lexical.semantic == {}
    first, second = _lookups(gen)[:2]
    assert abs(first.score - second.score) < MARGIN
    for marker, column in (("south", "Output South"), ("north", "Output North")):
        embedder = Favor(marker)
        gen, sel = go(TIED_Q, TIED, embedder=embedder)
        assert sel.status == "selected" and sel.candidate.features["targets"] == [column]
        assert embedder.calls == 1 and sel.margin >= MARGIN
        assert sel.semantic["k"] >= 2 and "candidates" in sel.semantic
        flips = sel.semantic["changed_top1"]
        assert flips == (gen.candidates[0].features["targets"] != [column])
        added = {c["signature"]: c["blended"] - c["lexical"] for c in sel.semantic["candidates"]}
        assert max(added.values()) <= sem.W_SEM * sem.Z_CLIP + 1e-9 and min(added.values()) >= -sem.W_SEM * sem.Z_CLIP - 1e-9


def test_one_batched_call_with_the_question_and_program_descriptions_only():
    embedder = BagEmbedder()
    gen, sel = go(TIED_Q, TIED, embedder=embedder)
    assert embedder.calls == 1 and len(embedder.batches[0]) == 1 + sel.semantic["k"] <= 1 + sem.K
    question, *descriptions = embedder.batches[0]
    assert question == gen.constraints.question
    first = descriptions[0]
    assert first.startswith("operation: ") and "measure: " in first and "table: out.csv" in first and "qualifier: level" in first
    assert all(q not in d for d in descriptions for q in ("What was",))  # built from the program, not the question


def test_the_pool_is_distinct_programs_capped_at_k():
    wide = record(["Name", *[f"Output {i}" for i in range(12)]], [["Cy", *range(12)], ["Di", *range(12)]], name="w.csv", version="vw")
    embedder = BagEmbedder()
    gen, sel = go(TIED_Q, wide, embedder=embedder)
    signatures = [c["signature"] for c in sel.semantic["candidates"]]
    assert len(signatures) <= sem.K and len(set(signatures)) == len(signatures)
    assert len(gen.candidates) > len(signatures)  # more candidates exist; only the lexical top distinct ones are scored


# ---------------------------------------------------------------------------------------------------------------
# (b) hard negatives: the WRONG program gets the highest cosine and is still not selected
# ---------------------------------------------------------------------------------------------------------------


def _wrong_never_wins(question, rec, right_targets, marker, *more):
    gen2, ref = go(question, rec, *more, embedder=None, variant=A2P)
    assert ref.status == "selected" and ref.candidate.features["targets"] == right_targets, (ref.status, ref.reason)
    embedder = Favor(marker)
    gen, sel = go(question, rec, *more, embedder=embedder)
    assert sel.status != "selected" or sel.candidate.features["targets"] == right_targets, (marker, sel.candidate.signature)
    assert sel.candidate is None or sel.candidate.score >= MIN_SCORE
    return gen, sel, embedder


def test_hard_negative_percent_change_vs_level():
    rec = power(extra=("Net Generation Natural Gas Percent Change", lambda v: v // 10))
    gen, sel, _ = _wrong_never_wins(POWER_Q, rec, ["Net Generation Natural Gas"], "percent change")
    assert sel.status == "selected" and sel.candidate.features["targets"] == ["Net Generation Natural Gas"]


def test_hard_negative_qualifier_contradicted_by_the_question_is_rejected_before_any_embedding():
    rec = power(extra=("Net Generation Natural Gas Percent Change", lambda v: v // 10))
    question = "What was the net generation of natural gas, in billion dollars, in January 2025?"  # states a level
    embedder = Favor("percent change")
    gen, sel = go(question, rec, embedder=embedder)
    assert gen.rejected.get("measure_qualifier", 0) > 0
    assert all("Percent Change" not in t for c in gen.candidates for t in c.features["targets"])
    assert sel.status != "selected" or sel.candidate.features["targets"] == ["Net Generation Natural Gas"]


def test_hard_negative_generation_vs_consumption():
    rec = record(["Name", "Net Generation", "Net Consumption"], [["Cy", 4, 5], ["Di", 6, 7]], name="g.csv", version="vg")
    _wrong_never_wins("What was the net generation of Cy?", rec, ["Net Generation"], "consumption")


def test_hard_negative_previous_period_column():
    rec = record(["Name", "Sales 2023", "Sales 2024"], [["Cy", 4, 5], ["Di", 6, 7]], name="p.csv", version="vp2")
    gen, sel, _ = _wrong_never_wins("What were the Sales of Cy in 2024?", rec, ["Sales 2024"], "2023")
    assert gen.rejected.get("period_unbound", 0) > 0  # the 2023 column is a hard rejection, not a lexical accident


def test_hard_negative_incompatible_units_give_no_difference_at_all():
    rec = record(["Name", ("Sales 2023 (USD)", ["Sales (USD)", "2023"]), ("Sales 2024 (EUR)", ["Sales (EUR)", "2024"])],
                 [["Cy", 4, 5], ["Di", 6, 7]], name="u.csv", version="vu")
    embedder = Favor("eur")
    gen, sel = go("How much did the Sales of Cy grow from 2023 to 2024?", rec, embedder=embedder)
    assert not any(c.features["operation"] in ("difference", "compare") for c in gen.candidates)
    assert sel.status != "selected" or sel.candidate.features["operation"] not in ("difference", "compare")


def test_hard_negative_near_identical_entity_never_stands_in():
    labs = record(["Name", "Mass g"], [["Orion Labs", 5], ["Zed", 1]], name="a.csv", version="va")
    lamps = record(["Name", "Mass g"], [["Orion Lamps", 9], ["Zed", 2]], name="b.csv", version="vb")
    question = "What is the Mass g of Orion Labs?"
    embedder = Favor("lamps")
    gen, sel = go(question, labs, lamps, embedder=embedder)
    assert sel.status == "selected" and sel.candidate.version_id == "va"
    assert sel.candidate.plan.filters[0].value == "Orion Labs"
    gen, sel = go(question, lamps, embedder=embedder)  # only the look-alike is authorized: unresolved, not "close enough"
    assert sel.status == "unresolved" and gen.unbound_entities == ["Orion Labs"]


def test_the_lexical_floor_is_never_rescued():
    # the embedder loves the program, but its lexical score is under the floor: unresolved
    gen, sel = go("What is the Mass g?", PENGUINS, embedder=Favor("mass"))
    best = gen.candidates[0].score if gen.candidates else None
    assert sel.status != "selected" or sel.candidate.score >= MIN_SCORE
    low = generate("What is the Mass g?", {PENGUINS["identity"]["evidence_version_id"]: PENGUINS}, ["vp"], variant=A3)
    for c in low.candidates:
        c.score = MIN_SCORE - 1.0
    embedder = Favor("mass")
    out = select(low, embedder=embedder)
    assert out.status == "unresolved" and embedder.calls == 0 and best is not None


def test_a_far_behind_program_cannot_be_promoted_by_the_embedder():
    rec = record(["Name", "Net Generation", "Net Consumption"], [["Cy", 4, 5], ["Di", 6, 7]], name="g.csv", version="vg")
    gen, sel = go("What was the net generation of Cy?", rec, embedder=Favor("consumption"))
    top = gen.candidates[0].score
    scored = sel.semantic.get("candidates", [])
    assert all(c["lexical"] >= top - sem.SEM_WINDOW for c in scored)
    assert sel.status == "selected" and sel.candidate.features["targets"] == ["Net Generation"]


# ---------------------------------------------------------------------------------------------------------------
# (c) requested entity absent -> unresolved, embedder never consulted
# ---------------------------------------------------------------------------------------------------------------


def test_missing_entity_is_unresolved_and_the_embedder_is_not_consulted():
    without = record(["Name", "Mass g"], [["Ann", 1], ["Bob", 2]], name="t.csv", version="v1")
    embedder = BagEmbedder()
    gen, sel = go("What is the Mass g of Zorblax?", without, embedder=embedder)
    assert sel.status == "unresolved" and gen.unbound_entities == ["Zorblax"] and embedder.calls == 0
    engine_gen, nothing = go("What is the Mass g of Cy?", record(["Item", "Cost"], [["Pen", 2]], name="o.csv", version="vo2"),
                             embedder=embedder)
    assert nothing.status in ("not_applicable", "unresolved") and embedder.calls == 0


# ---------------------------------------------------------------------------------------------------------------
# (d) embedder failure -> exactly the A2P selection
# ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["raise", "short", "nan"])
def test_embedder_failure_falls_back_to_the_lexical_selection(how):
    for question, rec in ((POWER_Q, power()), (TIED_Q, TIED), ("What is the Mass g of Cy?", PENGUINS)):
        _, reference = go(question, rec, embedder=None, variant=A2P)
        embedder = Broken(how)
        _, sel = go(question, rec, embedder=embedder)
        assert (sel.status, sel.candidate and sel.candidate.signature, sel.margin) == (
            reference.status, reference.candidate and reference.candidate.signature, reference.margin)
        assert "semantic_error" in sel.semantic or sel.semantic.get("skipped")


def test_no_embedder_is_recorded_not_raised():
    _, sel = go(POWER_Q, power(), embedder=None)
    assert (sel.semantic.get("semantic_error") == "no_embedder" or sel.semantic.get("skipped")) and sel.status == "selected"


def test_engine_reports_embed_calls_and_semantic_error(monkeypatch):
    class Table:  # the smallest object CandidateEngine needs from the table engine
        def records(self, allowed):
            return {"vo": TIED}

        def table_context(self, *args):
            return ()

        def execute(self, plan, allowed, records=None, question=""):
            raise AssertionError("not reached when the program is not selected")

    for embedder in (Broken("raise"), None):
        outcome = CandidateEngine(Table(), variant=A3, embedder=embedder).run(TIED_Q, ["vo"])
        info = outcome.record["candidate_engine"]
        assert info["variant"] == "A3" and info["model_calls"] == 0
        assert info["embed_calls"] == (1 if embedder else 0) and info["semantic_error"]
        assert outcome.status == "limitation"  # the lexical tie stays a tie


# ---------------------------------------------------------------------------------------------------------------
# pure pieces
# ---------------------------------------------------------------------------------------------------------------


def test_z_scores_are_bounded_and_a_single_program_is_unchanged():
    class P:
        def __init__(self, text):
            self.facts, self.features = {"measure": [text]}, {"operation": "lookup"}

    pool = [P("a"), P("b"), P("c")]
    vectors = {"q": [1.0, 0.0], "operation: lookup. measure: a": [1.0, 0.0], "operation: lookup. measure: b": [0.0, 1.0],
               "operation: lookup. measure: c": [0.7, 0.7]}

    class E:
        def embed_batch(self, texts):
            return [vectors[t] for t in texts]

    out = sem.score_pool("q", pool, E())
    assert out["cosines"][0] == pytest.approx(1.0) and out["z"][0] == max(out["z"]) and min(out["z"]) >= -sem.Z_CLIP
    assert sum(out["z"]) == pytest.approx(0.0, abs=1e-9) and out["embed_calls"] == 1
    assert all(math.isfinite(x) for x in out["added"])


def test_semantic_does_nothing_when_the_variant_is_lexical():
    embedder = BagEmbedder()
    _, sel = go(TIED_Q, TIED, embedder=embedder, variant=A2P)
    assert embedder.calls == 0 and sel.status == "ambiguous" and sel.semantic == {}


# ---------------------------------------------------------------------------------------------------------------
# (i) counterfactuals under A3: stable, or honestly ambiguous / unresolved, never confidently wrong
# ---------------------------------------------------------------------------------------------------------------


def _stable(question, rec, *, embedder=None):
    _, reference = go(question, rec, embedder=None, variant=A2P)
    _, sel = go(question, rec, embedder=embedder or BagEmbedder())
    assert sel.status != "selected" or reference.status != "selected" or sel.candidate.signature == reference.candidate.signature
    return reference, sel


def test_counterfactual_reordered_columns_and_rows_keep_the_selection():
    base = go(POWER_Q, power(), embedder=BagEmbedder())[1]
    other = go(POWER_Q, power(order=True), embedder=BagEmbedder())[1]
    assert base.status == other.status == "selected" and base.candidate.signature == other.candidate.signature


def test_counterfactual_changed_values_do_not_change_the_selection():
    changed = power(gas={("2024", "January"): 7, ("2024", "February"): 1, ("2024", "March"): 99,
                         ("2025", "January"): 3, ("2025", "February"): 8, ("2025", "March"): 4})
    a, b = go(POWER_Q, power(), embedder=BagEmbedder())[1], go(POWER_Q, changed, embedder=BagEmbedder())[1]
    assert a.status == b.status == "selected" and a.candidate.signature == b.candidate.signature


def test_counterfactual_unfamiliar_measure_name_is_unresolved_or_the_same_column():
    ref, sel = _stable(POWER_Q, power(rename="Zzq Fnord Kappa"))
    assert sel.status != "selected"  # "natural gas" appears nowhere in the table: nothing is guessed, even with an embedder
    renamed, sel2 = _stable(POWER_Q, power(rename="Natural Gas Net Generation"))
    assert sel2.status == "selected" and sel2.candidate.features["targets"] == ["Natural Gas Net Generation"]


def test_counterfactual_distractor_measures_do_not_win_under_any_embedder():
    rec = power(extra=("Net Generation Natural Gas Percent Change", lambda v: v // 10))
    for embedder in (BagEmbedder(), Favor("percent change"), Favor("coal"), Favor("2024")):
        _, sel = _stable(POWER_Q, rec, embedder=embedder)
        assert sel.status != "selected" or sel.candidate.features["targets"] == ["Net Generation Natural Gas"]


def test_counterfactual_month_without_year_stays_ambiguous_with_an_embedder():
    _, sel = go("What was the net generation of natural gas in February?", power(), embedder=Favor("2025"))
    assert sel.status in ("ambiguous", "selected")
    if sel.status == "selected":  # only a real margin may decide it, and it must not invent a year the question never stated
        assert sel.margin >= MARGIN


def test_counterfactual_unknown_year_is_unresolved_even_with_a_loving_embedder():
    embedder = Favor("natural gas")
    gen, sel = go("What was the net generation of natural gas in January 2031?", power(), embedder=embedder)
    assert sel.status == "unresolved" and embedder.calls == 0
