"""Aggregate scored runs into the accuracy report.

Headline unit is the *question*: it passes if a majority of its repeats pass
(>=2 of 3). Runs the deterministic checks could not decide (`needs_judge`) are
counted two ways -- `strict` (not a pass) and `optimistic` (a pass) -- so the
number is bracketed until the LLM judge has run; when judged runs are supplied
they replace the bracket (only judge doubts keep it open).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field
from typing import Any, TYPE_CHECKING

from docket.eval.judge import JudgedRun, judge_contract, judged_index, verdict_of
from docket.eval.schema import GoldSet, GoldSetError, Question, RunRecord, fingerprint, validate_run_keys
from docket.eval.scoring import RunScore, Verdict, score_run
from docket.eval.manifest import manifest_lines
from docket.eval.stats import CI_METHOD, cluster_bootstrap_ci, pass_all, pass_majority, wilson_interval

if TYPE_CHECKING:
    from docket.eval.benchmark import FrozenBenchmark
    from docket.eval.calibration import CalibrationResult


FAILURE_CATEGORIES = (
    "parse",
    "retrieval_miss",
    "context_truncation",
    "generation_error",
    "citation_error",
    "judge_doubt",
    "run_error",
)


@dataclass
class Rate:
    passed: int
    total: int
    lo: float
    hi: float

    @classmethod
    def of(cls, passed: int, total: int) -> Rate:
        lo, hi = wilson_interval(passed, total)
        return cls(passed, total, lo, hi)

    @property
    def value(self) -> float:
        return self.passed / self.total if self.total else 0.0

    def fmt(self) -> str:
        if not self.total:
            return "n/a"
        return f"{self.value:6.1%} ({self.passed}/{self.total}) [{self.lo:.1%}-{self.hi:.1%}]"


@dataclass
class Slice:
    """Question-level rates for one group of questions."""

    questions: int
    strict: Rate  # majority of repeats PASS; needs_judge counts as not passing
    optimistic: Rate  # needs_judge counts as passing
    pass_all: Rate
    needs_judge_runs: int


@dataclass
class Report:
    repeats: int
    overall: Slice
    by_type: dict[str, Slice]
    by_split: dict[str, Slice]
    by_document: dict[str, Slice]
    by_formula: dict[str, Slice]
    milestone: dict[str, Any]
    recall_k: int
    recall_any: Rate  # runs where >=1 gold span was retrieved
    recall_all: Rate  # runs where every gold span was retrieved
    fact_in_context: Rate  # runs where every gold span reached the prompt
    abstention_precision: Rate
    abstention_recall: Rate
    wrongful_abstention: Rate  # abstained on answerable questions
    revoked_retrieval_leaks: int
    revoked_answer_leaks: int
    failures: dict[str, int] = field(default_factory=dict)
    failures_by_type: dict[str, dict[str, int]] = field(default_factory=dict)
    judged_runs: int = 0  # semantic fact/support checks applied
    judge_disagreements: int = 0  # ...where the cross-check judge disagreed
    latency_p50_s: float | None = None  # end-to-end, over runs without error
    latency_p90_s: float | None = None
    # Trust header (all optional-with-default so old callers keep working).
    runs: int = 0  # scored runs (questions x repeats actually present)
    ci_method: str = CI_METHOD
    overall_ci: tuple[float, float] | None = None  # cluster bootstrap of the strict question-level rate
    judge_models: list[str] = field(default_factory=list)
    answer_models: list[str] = field(default_factory=list)
    self_judged: bool = False
    judge_identity: str = ""
    configurations: list[dict] = field(default_factory=list)  # distinct recorded run configurations
    manifest: dict | None = None
    gold_fingerprint: str = ""
    gold_binding: str = ""  # verified | N runs unbound | MISMATCH ...
    # Completion against what the run set out to do; accuracy over an incomplete run is not an estimate.
    expected_questions: int = 0
    missing_questions: list[str] = field(default_factory=list)
    short_questions: list[str] = field(default_factory=list)  # fewer repeats than expected
    complete: bool = True
    document_clusters: int = 0
    provisional: bool = False  # some passing answer never had its citation support checked


def classify_failure(question: Question, record: RunRecord, score: RunScore) -> str | None:
    """Root-cause bucket for a run that did not cleanly pass, or None for a pass.

    Ladder (first match wins): a run error; judge doubt; the gold quote is not
    even in the indexed text (parse/chunking); gold quote not retrieved;
    retrieved but absent from the prompt or the prompt looks truncated; facts
    were in context but the answer is wrong/missing them (generation); facts
    right but the citations are bad (citation).
    """
    if score.verdict is Verdict.PASS:
        return None
    if record.error:
        return "run_error"
    if score.verdict is Verdict.NEEDS_JUDGE:
        return "judge_doubt"
    if not question.answerable:
        return "generation_error"  # answered instead of abstaining

    if record.spans_indexed and not all(record.spans_indexed):
        return "parse"
    if question.gold_spans and not all(score.span_retrieved):
        return "retrieval_miss"
    if question.gold_spans and (not all(score.span_in_context) or score.truncated):
        return "context_truncation"
    if score.missing_facts or score.forbidden_found or score.abstained:
        return "generation_error"
    if not score.citation_ok:
        return "citation_error"
    return "generation_error"


def document_family(question: Question) -> str:
    """The unit that shares dependence: a reviewed family, else the documents asked about, else itself."""
    return question.document_family or "|".join(sorted(question.source_documents)) or question.id


def _slice(
    questions: list[Question],
    scores: dict[str, list[RunScore]],
    repeats: int = 0,
) -> Slice:
    strict_pass = optimistic_pass = all_pass = judge_runs = n = 0
    for question in questions:
        runs = scores.get(question.id)
        if not runs:
            continue
        n += 1
        strict = [s.verdict is Verdict.PASS for s in runs]
        loose = [s.verdict is not Verdict.FAIL for s in runs]
        strict += [False] * (repeats - len(strict))  # a repeat that never ran is not a pass
        strict_pass += pass_majority(strict)
        optimistic_pass += pass_majority(loose)
        all_pass += pass_all(strict)
        judge_runs += sum(s.verdict is Verdict.NEEDS_JUDGE for s in runs)
    return Slice(n, Rate.of(strict_pass, n), Rate.of(optimistic_pass, n), Rate.of(all_pass, n), judge_runs)


def _calibration_problems(calibration, gold: GoldSet, test_questions, index, test_records) -> list[str]:
    """Calibration must use other documents than acceptance, under the same grading rules."""
    problems = []
    questions = gold.by_id()
    used = [questions.get(q) for q in calibration.judge_question_ids]
    held_out = {document_family(q) for q in test_questions} | {d for q in test_questions for d in q.source_documents}
    if not used or any(q is None for q in used):
        problems.append("calibration cases cannot be identified in this gold set")
    elif any(q.split.value != "dev" or document_family(q) in held_out or set(q.source_documents) & held_out
             for q in used):
        problems.append("calibration must use development cases from documents outside the test split")
    contracts = {j.judge_contract for r in test_records
                 if (j := index.get((r.question_id, r.repeat))) is not None and j.source == "judge"}
    if calibration.judge_contract != judge_contract() or contracts - {judge_contract()}:
        problems.append("calibration and test judgments must use the current grading rules")
    return problems


def resolve_scores(
    gold: GoldSet, records: list[RunRecord], judged: list[JudgedRun] | None = None
) -> list[tuple[Question, RunRecord, RunScore]]:
    """Apply matching judgments to candidate passes; deterministic failures stand."""
    validate_run_keys(records)
    questions = gold.by_id()
    index = judged_index(judged) if judged else {}
    gold_digest = fingerprint(gold)
    resolved: list[tuple[Question, RunRecord, RunScore]] = []
    for record in records:
        question = questions.get(record.question_id)
        if question is None:
            continue  # record for a question no longer in the gold set
        score = score_run(question, record)
        run = index.get((record.question_id, record.repeat))
        if run is not None:
            if run.record_fingerprint is not None and run.record_fingerprint != fingerprint(record):
                raise GoldSetError(f"judged result does not match run {record.question_id}#{record.repeat}")
            if run.gold_fingerprint is not None and run.gold_fingerprint != gold_digest:
                raise GoldSetError("judged results were produced against a different gold set")
        if run is not None and run.source == "judge" and score.verdict is not Verdict.FAIL:
            score.verdict = verdict_of(run)
            score.reasons.append(f"judge verdict: {run.verdict.value}")
            score.judged = True
            score.judge_disagreement = run.disagreement
            if any(c.kind == "support" and any(v.supported is False for v in c.verdicts.values())
                   for c in run.claims) and score.verdict is Verdict.FAIL:
                score.citation_ok = False
        resolved.append((question, record, score))
    return resolved


def build_report(
    gold: GoldSet, records: list[RunRecord], judged: list[JudgedRun] | None = None,
    *, benchmark: FrozenBenchmark | None = None, calibration: CalibrationResult | None = None,
) -> Report:
    questions = gold.by_id()
    scores: dict[str, list[RunScore]] = defaultdict(list)
    pairs: list[tuple[Question, RunRecord, RunScore]] = []
    for question, record, score in resolve_scores(gold, records, judged):
        scores[question.id].append(score)
        pairs.append((question, record, score))

    scored_questions = [q for q in gold.questions if q.id in scores]
    roster = {qid for r in records if r.manifest for qid in r.manifest.get("expected_questions", [])}
    if not roster:  # no recorded roster: the splits that were run are what was meant
        splits = {q.split for q in scored_questions}
        roster = {q.id for q in gold.questions if q.split in splits}
    wanted_repeats = max(
        [(r.manifest or {}).get("expected_repeats") or 0 for r in records]
        + [len(v) for v in scores.values()], default=0)
    missing_questions = sorted(roster - set(scores))
    short_questions = sorted(q for q, runs in scores.items() if len(runs) < wanted_repeats)

    def group(key: Any) -> dict[str, list[Question]]:
        grouped: dict[str, list[Question]] = defaultdict(list)
        for q in scored_questions:
            grouped[key(q)].append(q)
        return dict(sorted(grouped.items()))

    by_type = {k: _slice(v, scores, wanted_repeats) for k, v in group(lambda q: q.type.value).items()}
    by_split = {k: _slice(v, scores, wanted_repeats) for k, v in group(lambda q: q.split.value).items()}
    document_groups: dict[str, list[Question]] = defaultdict(list)
    for q in scored_questions:
        for document in q.source_documents or ["unattributed"]:
            document_groups[document].append(q)
    by_document = {k: _slice(v, scores, wanted_repeats) for k, v in sorted(document_groups.items())}
    by_formula = {
        k: _slice(v, scores)
        for k, v in group(lambda q: "unlabeled" if q.formula_dependent is None else "formula_dependent" if q.formula_dependent else "not_formula_dependent").items()
    }

    test_questions = [q for q in gold.questions if q.split.value == "test"]
    test_rate = by_split.get("test", _slice([], scores, wanted_repeats)).strict
    reasons: list[str] = []
    if gold.population != "real_user_documents":
        reasons.append("population is not real_user_documents")
    test_ids = {q.id for q in test_questions}
    test_records = [r for r in records if r.question_id in test_ids]
    if not test_questions or any(
        {r.repeat for r in test_records if r.question_id == q.id} != {0, 1, 2}
        for q in test_questions
    ):
        reasons.append("test questions need exactly three distinct repeats (0, 1, 2)")
    if any(q.formula_dependent is None for q in test_questions):
        reasons.append("test questions need reviewed formula-dependence labels")
    if any(not q.reviewed for q in test_questions):
        reasons.append("all test questions must be reviewed")
    if any(q.answerable and not q.source_documents for q in test_questions):
        reasons.append("answerable test questions need source_documents")
    index = judged_index(judged or [])
    if any((r.question_id, r.repeat) not in index for r in test_records) or judged is None:
        reasons.append("every test run needs a matching judged result")
    gold_digest = fingerprint(gold)
    if any(r.gold_fingerprint != gold_digest for r in test_records):
        reasons.append("test runs are not bound to this gold set")
    if any(
        (j := index.get((r.question_id, r.repeat))) is not None
        and (j.record_fingerprint != fingerprint(r) or j.gold_fingerprint != gold_digest)
        for r in test_records
    ):
        reasons.append("test judgments need matching run and gold fingerprints")
    if any(
        q.id in test_ids and q.answerable and s.verdict is Verdict.PASS
        and not (index.get((r.question_id, r.repeat)) and index[(r.question_id, r.repeat)].support_checked)
        for q, r, s in pairs
    ):
        reasons.append("passing test answers need semantic citation support checks")
    if benchmark is None:
        reasons.append("a frozen benchmark manifest is required")
    elif benchmark.gold_fingerprint != gold_digest or any(
        r.benchmark_fingerprint != fingerprint(benchmark) for r in test_records
    ):
        reasons.append("test runs do not match the frozen benchmark")
    if (calibration is None or calibration.distinct_judge_questions < 30
            or calibration.verified_judge_items != calibration.judge_items or not calibration.meets_target):
        reasons.append("judge calibration needs 30 distinct, bound judge items, pass/fail labels, and kappa >= 0.7")
    used_judges = {name for q, r, _ in pairs if q.id in test_ids
                   for j in [index.get((r.question_id, r.repeat))] if j is not None
                   for name in j.judge_models}
    if calibration is not None and (not used_judges or used_judges != set(calibration.judge_models)):
        reasons.append("calibration and test judgments must use the same judge models")
    if not any(q.type.value == "revoked" for q in test_questions):
        reasons.append("the test split needs revoked-source cases")
    if not any(q.type.value == "out_of_corpus" for q in test_questions):
        reasons.append("the test split needs out-of-corpus cases")
    configs = {fingerprint(r.configuration) for r in test_records}
    if len(configs) > 1 or any(not r.configuration for r in test_records):
        reasons.append("test runs need one recorded runtime configuration")
    if set(missing_questions) & test_ids or set(short_questions) & test_ids:
        reasons.append("the test run is incomplete")
    if calibration is not None:
        reasons.extend(_calibration_problems(calibration, gold, test_questions, index, test_records))
    if test_rate.lo < 0.90:
        reasons.append("test accuracy 95% lower bound is below 90%")

    # Retrieval / context metrics: answerable runs (revoked and out-of-corpus
    # questions have no evidence to retrieve), only where gold spans exist.
    span_runs = [(q, r, s) for q, r, s in pairs if q.answerable and q.gold_spans and not r.error]
    recall_any = sum(any(s.span_retrieved) for _, _, s in span_runs)
    recall_all = sum(all(s.span_retrieved) for _, _, s in span_runs)
    in_context = sum(all(s.span_in_context) for _, _, s in span_runs)

    unanswerable = [(q, r, s) for q, r, s in pairs if not q.answerable and not r.error]
    answerable = [(q, r, s) for q, r, s in pairs if q.answerable and not r.error]
    abstained_all = [(q, r, s) for q, r, s in pairs if (s.abstained or s.cited_absence) and not r.error]
    correct_abstain = sum(s.abstained or s.cited_absence for _, _, s in unanswerable)

    failures: dict[str, int] = dict.fromkeys(FAILURE_CATEGORIES, 0)
    failures_by_type: dict[str, dict[str, int]] = {}
    for question, record, score in pairs:
        category = classify_failure(question, record, score)
        if category is None:
            continue
        failures[category] += 1
        row = failures_by_type.setdefault(question.type.value, dict.fromkeys(FAILURE_CATEGORIES, 0))
        row[category] += 1

    revoked = [(q, r, s) for q, r, s in pairs if q.type.value == "revoked" and not r.error]
    if any(s.leaked for _, _, s in pairs) or any(not s.abstained for _, _, s in revoked):
        reasons.append("revoked-source evidence or answer leak")

    latencies = [r.latency_s for _, r, _ in pairs if not r.error and r.latency_s > 0]

    strict_runs = {qid: [s.verdict is Verdict.PASS for s in runs] for qid, runs in scores.items()}
    judge_models = sorted({m for j in (judged or []) for m in j.judge_models})
    answer_models = sorted({str(r.configuration["gen_model"]) for _, r, _ in pairs if r.configuration.get("gen_model")})
    self_judged = bool(set(judge_models) & set(answer_models)) or any(j.self_judged for j in (judged or []))
    judge_identity = (
        ", ".join(judge_models) if judge_models
        else "none (deterministic checks only)" if judged is None
        else "not recorded in judged file"
    )
    seen_configs: dict[str, dict] = {}
    for _, r, _ in pairs:
        if r.configuration:
            seen_configs.setdefault(fingerprint(r.configuration), r.configuration)
    manifests = [r.manifest for _, r, _ in pairs if r.manifest]
    unbound = sum(r.gold_fingerprint is None for _, r, _ in pairs)
    mismatched = sum(r.gold_fingerprint not in (None, gold_digest) for _, r, _ in pairs)
    gold_binding = (
        f"MISMATCH ({mismatched} runs recorded against a different gold set)" if mismatched
        else f"verified ({unbound} of {len(pairs)} runs carry no fingerprint)" if unbound
        else "verified"
    )

    return Report(
        runs=len(pairs),
        overall_ci=cluster_bootstrap_ci(
            strict_runs, clusters={q.id: document_family(q) for q in scored_questions}) if strict_runs else None,
        expected_questions=len(roster), missing_questions=missing_questions, short_questions=short_questions,
        complete=not (missing_questions or short_questions),
        document_clusters=len({document_family(q) for q in scored_questions}),
        provisional=any(
            q.answerable and s.verdict is Verdict.PASS and not (
                (j := index.get((r.question_id, r.repeat))) is not None and j.support_checked)
            for q, r, s in pairs),
        judge_models=judge_models, answer_models=answer_models, self_judged=self_judged,
        judge_identity=judge_identity, configurations=list(seen_configs.values()),
        manifest=manifests[0] if manifests else None,
        gold_fingerprint=gold_digest, gold_binding=gold_binding,
        repeats=max((len(v) for v in scores.values()), default=0),
        overall=_slice(scored_questions, scores, wanted_repeats),
        by_type=by_type,
        by_split=by_split,
        by_document=by_document,
        by_formula=by_formula,
        milestone={"passed": not reasons, "test_rate": asdict(test_rate), "reasons": reasons},
        recall_k=max((len(r.retrieved) for r in records), default=0),
        recall_any=Rate.of(recall_any, len(span_runs)),
        recall_all=Rate.of(recall_all, len(span_runs)),
        fact_in_context=Rate.of(in_context, len(span_runs)),
        abstention_precision=Rate.of(correct_abstain, len(abstained_all)),
        abstention_recall=Rate.of(correct_abstain, len(unanswerable)),
        wrongful_abstention=Rate.of(sum(s.abstained for _, _, s in answerable), len(answerable)),
        revoked_retrieval_leaks=sum(s.leaked for _, _, s in pairs),
        revoked_answer_leaks=sum(not s.abstained for _, _, s in revoked),
        failures=failures,
        failures_by_type=dict(sorted(failures_by_type.items())),
        judged_runs=sum(s.judged for _, _, s in pairs),
        judge_disagreements=sum(s.judge_disagreement for _, _, s in pairs),
        latency_p50_s=percentile(latencies, 0.5),
        latency_p90_s=percentile(latencies, 0.9),
    )


def percentile(values: list[float], q: float) -> float | None:
    """Linear-interpolated percentile (q in [0, 1]); None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    pos = (len(ordered) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def report_to_dict(report: Report) -> dict[str, Any]:
    return asdict(report)


def _slice_lines(title: str, slices: dict[str, Slice]) -> list[str]:
    lines = [title]
    for name, sl in slices.items():
        lines.append(f"  {name:<14} n={sl.questions:<4} strict {sl.strict.fmt()}  optimistic {sl.optimistic.value:.1%}")
    return lines


def _completion_lines(report: Report) -> list[str]:
    if report.complete:
        return []
    return [
        f"INCOMPLETE RUN: {len(report.missing_questions)} of {report.expected_questions} expected questions missing, "
        f"{len(report.short_questions)} with missing repeats. The figures below cover completed work only and are "
        "not an accuracy estimate.",
    ]


def _accuracy_lines(report: Report) -> list[str]:
    o = report.overall
    if report.judged_runs == 0:
        return [
            *(["Provisional: deterministic passes; not every claim has had its citation support checked."]
              if report.provisional else []),
            f"Accuracy strict      {o.strict.fmt()}",
            f"Accuracy optimistic  {o.optimistic.fmt()}   ({o.needs_judge_runs} runs need the judge)",
        ]
    lines = [
        f"Accuracy (judged)    {o.strict.fmt()}",
        f"Judge: {report.judged_runs} runs resolved, {report.judge_disagreements} cross-check disagreements "
        "(model-to-model agreement, not human validation)",
    ]
    if o.needs_judge_runs:
        lines.append(
            f"  {o.needs_judge_runs} runs are judge doubt: counted as fail above, "
            f"as pass in the optimistic bound {o.optimistic.value:.1%}"
        )
    return lines


def _header_lines(report: Report) -> list[str]:
    o = report.overall
    lines = [
        f"n = {o.questions} questions, {report.runs} runs (repeats per question: {report.repeats})",
        f"CI method: {report.ci_method}"
        + (f"; overall strict {report.overall_ci[0]:.1%}-{report.overall_ci[1]:.1%}" if report.overall_ci else "")
        + f" over {report.document_clusters} document families; per-row brackets are Wilson 95%",
        f"Judge: {report.judge_identity or 'not recorded'}   answering model: "
        + (", ".join(report.answer_models) or "not recorded"),
    ]
    if report.self_judged:
        lines.append("WARNING: self-judged -- the answering model also acted as a judge; treat accuracy as optimistic")
    if len(report.configurations) > 1:
        lines.append(f"WARNING: {len(report.configurations)} different run configurations are mixed in this report")
    if report.configurations:
        cfg = report.configurations[0]
        keys = ("gen_model", "embed_model", "top_k", "requested_mode", "num_ctx", "answer_temperature")
        lines.append("Evaluation configuration: " + ", ".join(f"{k}={cfg[k]}" for k in keys if k in cfg))
    else:
        lines.append("Evaluation configuration: not recorded")
    lines.append(f"Gold fingerprint: {report.gold_fingerprint[:12]}  binding: {report.gold_binding}")
    lines.extend(manifest_lines(report.manifest))
    return lines


def format_report(report: Report) -> str:
    o = report.overall
    lines = [
        *_header_lines(report),
        f"Questions: {o.questions}   repeats: {report.repeats}   (pass = majority of repeats)",
        *_completion_lines(report),
        *_accuracy_lines(report),
        f"Pass-all repeats     {o.pass_all.fmt()}",
        "",
        *_slice_lines("By type:", report.by_type),
        "",
        *_slice_lines("By split:", report.by_split),
        "",
        *_slice_lines("By document:", report.by_document),
        "",
        *_slice_lines("Formula dependence:", report.by_formula),
        "",
        "Milestone: " + ("PASS" if report.milestone["passed"] else "NOT MET"),
        *(f"  {reason}" for reason in report.milestone["reasons"]),
        "",
        f"Retrieval recall@{report.recall_k} (any span)  {report.recall_any.fmt()}",
        f"Retrieval recall@{report.recall_k} (all spans) {report.recall_all.fmt()}",
        f"Fact-in-context                  {report.fact_in_context.fmt()}",
        f"Abstention precision             {report.abstention_precision.fmt()}",
        f"Abstention recall                {report.abstention_recall.fmt()}",
        f"Wrongful abstention (answerable) {report.wrongful_abstention.fmt()}",
        f"Revoked leaks: retrieved {report.revoked_retrieval_leaks}, answered {report.revoked_answer_leaks}",
        *(
            [f"Latency end-to-end             p50 {report.latency_p50_s:.1f}s  p90 {report.latency_p90_s:.1f}s"]
            if report.latency_p50_s is not None and report.latency_p90_s is not None
            else []
        ),
        "",
        "Failure classification (runs):",
    ]
    total = sum(report.failures.values())
    for category in FAILURE_CATEGORIES:
        count = report.failures.get(category, 0)
        share = f"{count / total:5.1%}" if total else "  n/a"
        lines.append(f"  {category:<20} {count:>4}  {share}")
    return "\n".join(lines)
