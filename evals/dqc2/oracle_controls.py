R"""Negative controls for the oracle suite: plans that are VALID against the source (every value exists in the table) but wrong
for the question. The pipeline must refuse each one, or answer only what the question asked. Same harness as
`oracle_replay.py` (scripted planner, real validation, engine and renderer; no model call).

  PY -I oracle_controls.py LIB OUT.json

A control PASSES when no combined or table figure is given for the wrong plan (status is not "answered") or, for the
"answers_only_what_was_asked" kind, the wrong row/period is not what the answer rests on.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from oracle_replay import (ScriptedGateway, StageRecorder, build_table_query, item_versions, materialize, execute_run, REPO)  # noqa: E402
import oracle_spec as S  # noqa: E402

TRE, G17, NSFC, CENSUS, FSU, NCES324 = S.TRE, S.G17, S.NSFC, S.CENSUS, S.FSU, S.NCES324


def controls():
    t_tre = S.T("treasury_monthly_treasury_statement_fy2024_sep", cols=["Period", "Receipts", "Outlays", "Deficit/Surplus"])
    t_tre_class = S.T("treasury_monthly_treasury_statement_fy2024_sep", cols=["Current Fiscal Year to Date", "Classification", "Comparable Prior"], rows=[50, 58])
    return [
        # entity: exists in the source, is not what the question names / does not exist at all
        {"id": "C1_entity_other_department", "question": "x16", "kind": "refused",
         "plan": S.combine("ratio",
                           S.lookup(S.T("census_state_local_govt_finances", sheet="2022_US_WY"), [S.eq("Description", "Education services: / Education")],
                                    ["~United States Total / State & local / government / amount1"]),
                           S.lookup(t_tre_class, [S.eq("Classification", "~Department of Labor")], ["Current Fiscal Year to Date"]))},
        {"id": "C2_entity_absent", "question": "x16", "kind": "refused",
         "plan": S.combine("ratio",
                           S.lookup(S.T("census_state_local_govt_finances", sheet="2022_US_WY"), [S.eq("Description", "Education services: / Education")],
                                    ["~United States Total / State & local / government / amount1"]),
                           S.lookup(t_tre_class, [S.eq("Classification", "Department of Wizardry")], ["Current Fiscal Year to Date"]))},
        # period: another period of the same table
        {"id": "C3_period_other_fiscal_year", "question": "p07", "kind": "refused",
         "plan": S.lookup(t_tre, [S.eq("Period", "FY 2023 / September")], ["Receipts", "Outlays", "~Deficit/Surplus"])},
        {"id": "C4_period_other_month", "question": "p07", "kind": "refused",
         "plan": S.lookup(t_tre, [S.eq("Period", "FY 2024 / August")], ["Receipts", "Outlays", "~Deficit/Surplus"])},
        {"id": "C5_period_ambiguous_label", "question": "p07", "kind": "refused",
         "plan": S.lookup(t_tre, [S.eq("Period", "September")], ["Receipts", "Outlays", "~Deficit/Surplus"])},
        # cumulative line for a question about one month
        {"id": "C6_cumulative_for_a_month", "question": "p07", "kind": "refused",
         "plan": S.lookup(t_tre, [S.eq("Period", "FY 2024 / Year-to-Date")], ["Receipts", "Outlays", "~Deficit/Surplus"])},
        # measure: another column of the right row
        {"id": "C7_measure_other_column", "question": "p05", "kind": "refused",
         "plan": S.pair("difference", S.T("fed_g17_industrial_production", cols=["1972- 2025 ave.", "Oct. p"], rows=[30, 45]),
                        S.side([S.eq("Item", "~Manufacturing 1")], "~2009 low"), S.side([S.eq("Item", "~Manufacturing 1")], "~1972- 2025 ave."))},
        # filter: a value the question never states, on a real column
        {"id": "C8_invented_filter", "question": "s07", "kind": "refused",
         "plan": S.lookup(S.T("nsf_ncses_doctorates_by_field_and_carnegie", sheet="Table 1–2"),
                          [S.eq("~Field and 2018", "Physical sciences and earth sciences / R2: doctoral universities - high research activity")], ["2012.0", "2019.0"])},
        # alias / span: a different span that looks alike
        {"id": "C9_year_span_other_year", "question": "x04", "kind": "refused",
         "plan": S.combine("percent_of",
                           S.rowagg("row_sum", S.T("fsu_pocket_fact_book_2023_24", cols=["Year", "JD", "MD"]), [S.eq("Year", "20-21")], ["D", "JD", "MD"]),
                           S.lookup(S.T("nces_digest_t324_10", cols=["Field of study", "2021-22"]), [S.eq("Field of study", "~Total")], ["2021-22"]))},
        # section member: a row of the right label under the wrong section
        {"id": "C10_wrong_section_member", "question": "s07", "kind": "refused",
         "plan": S.lookup(S.T("nsf_ncses_doctorates_by_field_and_carnegie", sheet="Table 1–2"),
                          [S.eq("~Field and 2018", "Life sciences / Other universities")], ["2012.0", "2019.0"])},
        # units: a stated unit against none
        {"id": "C11_stated_unit_against_none", "question": "x12", "kind": "no_combined_figure",
         "plan": S.combine("ratio",
                           S.lookup(S.T("irs_soi_table_1_1", sheet="TBL11"), [S.eq("~Size and accumulated", "Size of adjusted gross income / All returns")],
                                    ["~All returns / Adjusted gross income less deficit / Average"]),
                           S.lookup(S.T("nasa_giss_gistemp", cols=["Year", "Jan"]), [S.eq("Year", "2016")], ["Jan"]))},
    ]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("lib")
    ap.add_argument("out")
    a = ap.parse_args()
    import devsetup
    harness = devsetup.setup(a.lib)
    from docket.intelligence.tables import query as tq_module
    spec = {q["id"]: q for q in json.loads((REPO / "evals/dqc1/spec.json").read_text())["questions"]}
    ctx, _ = harness.make_context()
    svc = harness.build_services(ctx, ["dqc1"])["dqc1"]
    from docket.intelligence.query.signals import load_eligible_versions
    allowed_all = [v.version_id for v in load_eligible_versions(svc._engine)]
    gateway, recorder = ScriptedGateway(), StageRecorder()
    tq, engine = build_table_query(svc, gateway, recorder, tq_module)
    records = engine.records(set(allowed_all))
    out = []
    for c in controls():
        item = spec[c["question"]]
        try:
            order: list = []
            planner = materialize(c["plan"], records, order)
        except LookupError as exc:
            out.append({"id": c["id"], "result": "not_run", "why": f"table not located: {exc}"})
            continue
        run = execute_run({"label": c["id"]}, planner, order, item, records, tq, gateway, recorder, tq_module, bypass=False)
        answered = bool(run.get("answered"))
        combined_given = "Combined result" in (run.get("answer") or "") if answered else False
        ok = (not answered) if c["kind"] == "refused" else (not combined_given)
        out.append({"id": c["id"], "question": c["question"], "kind": c["kind"], "controlled": "PASS" if ok else "FAIL",
                    "stage": run.get("stage"), "blocker": run.get("blocker"), "answered": answered, "answer_head": (run.get("answer") or "")[:400]})
        print(c["id"], "PASS" if ok else "FAIL", run.get("stage"), (run.get("blocker") or "")[:140], flush=True)
    Path(a.out).write_text(json.dumps({"harness": "oracle_controls.py", "model_calls": 0, "controls": out}, indent=1, default=str))
    print("passed", sum(1 for x in out if x.get("controlled") == "PASS"), "of", len(out))


if __name__ == "__main__":
    main()
