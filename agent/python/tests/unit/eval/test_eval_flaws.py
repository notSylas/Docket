"""One targeted check per evaluation audit finding (EVAL-nn). No model: fakes and the stand-in server only."""

from __future__ import annotations

import pytest
from conftest import PlainTextParser, ScriptedGateway
from test_eval_judge import NO, QueueGateway, yes

from docket.eval.benchmark import freeze_benchmark
from docket.eval.compare import check_comparable, compare_outcomes, load_repeat_outcomes
from docket.eval.isolation import split_contamination
from docket.eval.judge import ClaimJudge, JudgeVerdict, judge_runs, write_judged
from docket.eval.manifest import build_manifest
from docket.eval.report import build_report, format_report
from docket.eval.runner import OllamaMetaGateway, RecordingGateway, conversation_order, run_eval
from docket.eval.schema import GoldSet, GoldSetError, Question, fingerprint, load_gold_set
from docket.eval.scoring import Verdict, check_must_contain, matches, normalize_text, score_run
from docket.intelligence.query.classifier import QueryMode
from docket.intelligence.query.prompts import ABSTENTION_PHRASE

SPAN = "25 days of paid vacation per year"
CHUNK = "Employees receive 25 days of paid vacation per year."


def _q(qid="q", **kw) -> Question:
    base = dict(id=qid, type="single_fact", question="How long?", answerable=True, must_contain=["25"],
                gold_spans=[SPAN], split="dev")
    base.update(kw)
    return Question(**base)


def _good(make_record, qid="q", repeat=0, **kw):
    return make_record(question_id=qid, repeat=repeat, answer="25 days [f #c0]", chunks=[CHUNK], cited=[0], **kw)


# -- EVAL-14/15/16 ----------------------------------------------------------


def test_fail_on_any_fails_on_one_loss_among_many_gains():
    a = {"lost": True, **{f"g{i}": False for i in range(5)}}
    b = {"lost": False, **{f"g{i}": True for i in range(5)}}
    comparison = compare_outcomes(a, b)
    assert comparison.regressed(fail_on="any") and not comparison.regressed(fail_on="significant")


def test_comparison_needs_the_same_cases_and_repeats(tmp_path, make_record):
    with pytest.raises(GoldSetError, match="hard"):
        compare_outcomes({"q": [True], "hard": [False]}, {"q": [True]})
    with pytest.raises(GoldSetError, match="repeat counts"):
        compare_outcomes({"q": [True, True]}, {"q": [True]})
    assert compare_outcomes({"q": [True], "hard": [False]}, {"q": [True]}, partial=True).unpaired == 1

    run = tmp_path / "runs.jsonl"
    run.write_text(_good(make_record, "gone").model_dump_json() + "\n")
    with pytest.raises(GoldSetError, match="not in the gold set"):
        load_repeat_outcomes(run, GoldSet(questions=[_q()]))


def test_judged_files_from_different_gold_or_judges_are_not_compared(tmp_path, make_record):
    gold = GoldSet(questions=[_q()])
    records = [_good(make_record)]
    a, b, c = tmp_path / "a.jsonl", tmp_path / "b.jsonl", tmp_path / "c.jsonl"
    judged = judge_runs(gold, records, ClaimJudge(QueueGateway([yes()]), "judge-a"), out_path=a)
    judge_runs(gold, records, ClaimJudge(QueueGateway([yes()]), "judge-b"), out_path=b)
    with pytest.raises(GoldSetError, match="judge models"):
        check_comparable(a, b)
    write_judged(c, [judged[0].model_copy(update={"gold_fingerprint": "other"})])
    with pytest.raises(GoldSetError, match="gold set"):
        check_comparable(a, c)
    write_judged(c, judged + judged)
    with pytest.raises(GoldSetError, match="duplicate"):
        check_comparable(a, c)
    check_comparable(a, a, gold)


# -- EVAL-18/19/20/21 -------------------------------------------------------


def test_figures_and_words_match_whole():
    assert not matches("5", normalize_text("25 days"))
    assert not check_must_contain("It takes 25 minutes, or 0.5 hours.", ["5"]).ok
    assert matches("5 GBP", normalize_text("5GBP per day")) and matches("day", normalize_text("14 days"))


def test_equivalent_numbers_are_matched_or_sent_to_review(make_record):
    assert matches("six", normalize_text("there are 6 journeys"))
    assert matches("3400000", normalize_text("revenue of 3.4 million"))
    score = score_run(_q(must_contain=["24 months"]),
                      make_record(answer="two years [f #c0]", chunks=[CHUNK], cited=[0]))
    assert score.verdict is Verdict.NEEDS_JUDGE
    wrong = score_run(_q(must_contain=["24 months"]),
                      make_record(answer="36 months [f #c0]", chunks=[CHUNK], cited=[0]))
    assert wrong.verdict is Verdict.FAIL


@pytest.mark.parametrize("outcome", ["infrastructure_failure", "cancelled", "unsupported_operation",
                                     "clarification_required", "authorization_failure"])
def test_only_a_justified_refusal_earns_abstention_credit(make_record, outcome):
    question = Question(id="o", type="out_of_corpus", question="Q?", answerable=False)
    record = make_record(answer="Which one?", answer_outcome=outcome)
    assert score_run(question, record).verdict is Verdict.FAIL
    assert score_run(question, make_record(answer_outcome="insufficient_evidence")).verdict is Verdict.PASS
    named = question.model_copy(update={"acceptable_outcomes": [outcome]})
    assert score_run(named, record).verdict is Verdict.PASS


def test_any_revoked_retrieval_fails_the_case(make_record):
    record = _good(make_record, revoked_source_ids=["s1"])
    record.retrieved[0].source_id = "s1"
    score = score_run(_q(setup={"revoke": ["finance"]}), record)
    assert score.leaked and score.verdict is Verdict.FAIL


# -- EVAL-09/10: scopes and rolled-out conversations ------------------------


def test_scope_is_applied_and_follow_ups_use_the_candidates_answer(fixtures_dir, tmp_path):
    gold = GoldSet(questions=[
        _q("first", question="How many days of paid vacation?", scope={"sources": ["handbook"]}),
        _q("second", type="follow_up", question="And the marketing budget?", follows="first"),
    ])
    gateway = ScriptedGateway({"days of paid vacation": ("25 days", "I think 99 days. {tag}")})
    records = run_eval(gold, fixtures_dir / "corpus", tmp_path / "r.jsonl", gateway=gateway,
                       parser=PlainTextParser(), repeats=1, mode=QueryMode.FAST)
    first, second = records
    assert first.scope_file_count == 1 and {c.source_display_name for c in first.retrieved} == {"policies.pdf"}
    assert f"Assistant: {first.answer[:40]}" in (second.prompt or "")  # its own answer, refusals included
    assert conversation_order(list(reversed(gold.questions)))[0].id == "first"
    assert fingerprint(GoldSet(questions=[_q()])) == fingerprint(GoldSet(questions=[_q(acceptable_outcomes=[])]))


# -- EVAL-17/23 -------------------------------------------------------------


def test_incomplete_runs_and_unchecked_support_are_said_out_loud(make_record):
    gold = GoldSet(questions=[_q("a"), _q("b")])
    manifest = {"created_at": "now", "expected_questions": ["a", "b"], "expected_repeats": 3}
    report = build_report(gold, [_good(make_record, "a", manifest=manifest)])
    assert not report.complete and report.missing_questions == ["b"] and report.short_questions == ["a"]
    assert report.overall.strict.passed == 0  # one repeat of three is not a majority
    text = format_report(report)
    assert "INCOMPLETE RUN" in text and "Provisional" in text


# -- EVAL-24/25/27/44 -------------------------------------------------------


def test_unresolved_required_cross_check_is_doubt(make_record):
    gold = GoldSet(questions=[_q()])
    args = gold, [_good(make_record)], ClaimJudge(QueueGateway([yes()]), "a")
    unusable = ClaimJudge(QueueGateway(["not json"]), "b")
    assert judge_runs(*args, unusable)[0].verdict is JudgeVerdict.DOUBT
    assert judge_runs(*args, unusable, cross_required=False)[0].verdict is JudgeVerdict.PASS


def test_the_cross_check_must_be_another_model(make_record):
    gold = GoldSet(questions=[_q()])
    with pytest.raises(GoldSetError, match="different model"):
        judge_runs(gold, [_good(make_record)], ClaimJudge(QueueGateway([yes()]), "m"),
                   ClaimJudge(QueueGateway([NO]), "m:latest"))


def test_judging_resumes_without_buying_verdicts_again(make_record, tmp_path):
    gold = GoldSet(questions=[_q("a"), _q("b")])
    records = [_good(make_record, "a"), _good(make_record, "b")]
    out = tmp_path / "j.jsonl"

    class Dies(QueueGateway):
        def generate(self, **kwargs):
            if self.calls:
                raise RuntimeError("model server went away")
            return super().generate(**kwargs)

    with pytest.raises(RuntimeError):
        judge_runs(gold, records, ClaimJudge(Dies([yes()]), "m"), out_path=out)
    resumed = QueueGateway([yes()])
    judged = judge_runs(gold, records, ClaimJudge(resumed, "m"), out_path=out)
    assert len(resumed.calls) == 1 and [j.verdict for j in judged] == [JudgeVerdict.PASS] * 2
    assert judged[0].judge_contract and not out.with_name("j.jsonl.partial").exists()


# -- EVAL-28 -----------------------------------------------------------------


def test_copies_and_revisions_cannot_cross_the_split(tmp_path):
    class Chunk:
        def __init__(self, document, text):
            self.source_document, self.text = document, text

    def gold(dev, test):
        return GoldSet(questions=[_q("a", source_documents=[dev], reviewed=True),
                                  _q("b", split="test", source_documents=[test], reviewed=True)])

    text = "Employees receive twenty five days of paid vacation in every calendar year of service."
    chunks = [Chunk("x.pdf", text), Chunk("y.pdf", text)]
    assert split_contamination(gold("x.pdf", "y.pdf"), chunks)
    assert split_contamination(gold("policy_v1.pdf", "policy-final.pdf"))
    assert not split_contamination(gold("leave.pdf", "travel.pdf"))
    for name in ("x.pdf", "y.pdf"):
        (tmp_path / name).write_bytes(b"%PDF- same bytes")
    with pytest.raises(GoldSetError, match="identical documents"):
        freeze_benchmark(gold("x.pdf", "y.pdf"), tmp_path, tmp_path / "f.json")
    with pytest.raises(ValueError, match="document family"):
        GoldSet(questions=[_q("a", document_family="hr"), _q("b", split="test", document_family="hr")])


# -- EVAL-30/31/57 -----------------------------------------------------------


def test_evaluation_keeps_production_recovery_and_records_every_attempt(monkeypatch):
    replies = [{"response": "", "done_reason": "length", "thinking": "hmm"}, {"response": "25", "done_reason": "stop"}]

    class Backend:
        def generate(self, **kwargs):
            return replies.pop(0)

    from docket.inference.providers import gateway as production

    monkeypatch.setattr(production.settings, "reasoning", "high")
    monkeypatch.setattr(production.OllamaGateway, "_backend", lambda self: Backend())
    recorder = RecordingGateway(OllamaMetaGateway(gen_model="m"))
    assert recorder.generate(system="s", prompt="p", think=True) == "25"
    attempts = recorder.calls[0].attempts
    assert [a["think"] for a in attempts] == [True, False] and attempts[0]["done_reason"] == "length"
    assert attempts[0]["options"]["num_ctx"] and attempts[0]["model"] == "m"

    class Refuses(Backend):
        def generate(self, **kwargs):
            raise ValueError("boom")

    monkeypatch.setattr(production.OllamaGateway, "_backend", lambda self: Refuses())
    with pytest.raises(Exception):
        recorder.generate(system="s", prompt="p")
    assert recorder.calls[-1].error and recorder.calls[-1].attempts[0]["status"] == "error"


def test_the_recording_gateway_offers_the_whole_contract():
    from docket.inference.providers.gateway import InferenceGateway, StreamingInferenceGateway

    for protocol in (InferenceGateway, StreamingInferenceGateway):
        for name in (n for n in vars(protocol) if not n.startswith("_")):
            assert callable(getattr(RecordingGateway, name, None)), name

    class Vision:
        def describe_image(self, image, *, prompt, model, **opts):
            return "a chart"

    recorder = RecordingGateway(Vision())
    assert recorder.describe_image(b"png", prompt="p", model="v") == "a chart"
    assert "image_sha256=" in recorder.calls[0].system


# -- EVAL-36/37 --------------------------------------------------------------


def test_manifest_names_settings_digests_prompts_and_dirty_files(tmp_path):
    from docket.core.config import Settings

    changed = tmp_path / "changed.py"
    changed.write_text("x = 1")
    answers = {"rev-parse --show-toplevel": str(tmp_path), "rev-parse HEAD": "abc", "status --porcelain": " M changed.py",
               "ls-files": "changed.py\0", "ollama list": "NAME ID SIZE\nqwen3:14b 1234abcd 9GB\n"}
    run = lambda cmd: next((v for k, v in answers.items() if k in " ".join(cmd)), "")
    manifest = build_manifest(Settings(gen_model="qwen3:14b"), run=run, env={}, repo=tmp_path, probe_models=True)
    assert manifest.model_digests["gen"] == "1234abcd"
    assert manifest.dirty_files["changed.py"] != "deleted" and manifest.prompt_hashes["judge.py"]
    assert "embed_batch_size" in manifest.effective_settings and "data_dir" not in manifest.effective_settings
