"""Audit regressions. Scratch SQLite, scripted drafts; no network or models."""
from dataclasses import dataclass, replace
from types import SimpleNamespace as NS

import pytest

from docket.intelligence import outcome
from docket.operations import status
from docket.intelligence.query import citation_audit, citations, multisource, verification
from docket.intelligence.query.prose_support import prove_or_quote
from test_verification_enforcement import _service, _result, Q


def test_any_rejected_citation_withdraws_every_draft_surface(tmp_path):
    lib, svc, version, one, two = _service(tmp_path)
    draft = _result(svc, one, 'PRIVATE-PHRASE LABEL')
    public = svc._resolver.resolve_many([two])[0]
    denied = replace(public, evidence_version_id='denied', text='PRIVATE-PHRASE')
    resolver = svc._resolver
    svc._resolver = NS(resolve_many=lambda ids: [denied] if ids == [two] else resolver.resolve_many(ids))
    draft = draft.model_copy(update={'citations': [*draft.citations, draft.citations[0].model_copy(update={'chunk_id': two})]})
    out = svc._audit_answer(draft, {}, None, {'ids': [version]}, Q)
    assert out['abstained'] and out['answer_checks']['unauthorized']
    assert out['citations'] == out['evidence_grants'] == []
    # the rejected id stays in the worker's own audit record (never serialized); nothing publishable names it
    public = draft.model_copy(update=out)
    assert out['answer_checks']['rejected'] == [two]
    assert 'PRIVATE-PHRASE' not in str(out) and two not in str({k: v for k, v in out.items() if k != 'answer_checks'})
    assert two not in str(status.ask_metadata(public))
    assert outcome.classify(draft.model_copy(update=out)).value == 'authorization_failure'


@pytest.mark.parametrize('checker', ['audit', 'roles', 'completeness', 'units', 'referent'])
def test_mandatory_check_failure_never_releases_the_draft(tmp_path, monkeypatch, checker):
    from docket.intelligence.query import direction
    lib, svc, version, wrong, right = _service(tmp_path)
    draft = _result(svc, right, 'The cost for Parks and open spaces in September 2024 was 255. LABEL')
    def fail(*args, **kwargs):
        raise RuntimeError('SYNTHETIC-CHECKER-SECRET')
    target, name = {'audit': (citation_audit, 'audit'), 'roles': (direction, 'version_roles'),
                    'completeness': (multisource, 'check'), 'units': (verification, 'check_stated_units'),
                    'referent': (svc, '_referent_clarification')}[checker]
    monkeypatch.setattr(target, name, fail)
    out = svc._audit_answer(draft, {}, None, {'ids': [version]}, Q)
    assert out['abstained'] and out['citations'] == out['evidence_grants'] == []
    assert '255' not in str(out) and 'SYNTHETIC-CHECKER-SECRET' not in str(out)
    assert outcome.classify(draft.model_copy(update=out)).value == 'infrastructure_failure'


@dataclass
class Passage:
    text: str
    chunk_id: str = 'c1'
    citation_label: str = '[policy.txt #c1]'
    evidence_version_id: str = 'v1'


def passage(text):
    return Passage(text)


@pytest.mark.parametrize('source,draft', [
    ('Confidentiality obligations remain mandatory.', 'Confidentiality obligations are permanently waived.'),
    ('Written approval is required before disclosure.', 'Disclosure is permitted without written approval.'),
    ('The study reports an association, not a cause.', 'The study proves a cause.'),
    ('The buyer must notify the seller.', 'The seller must notify the buyer.'),
    ('Access is allowed unless the account is suspended.', 'Access is allowed.'),
])
def test_valid_tags_never_prove_contradiction_or_an_omitted_exception(source, draft):
    c = passage(source)
    out = prove_or_quote(draft + ' ' + c.citation_label, [c])
    assert out and out.limited and '> ' + source in out.answer
    assert draft + ' ' + c.citation_label not in out.answer
    assert 'Not established:' in out.answer


def test_authorized_full_source_answer_still_works():
    c = passage('Written approval is required before disclosure.')
    answer = c.text + ' ' + c.citation_label
    out = prove_or_quote(answer, [c])
    assert out and not out.limited and out.answer == answer


@pytest.mark.parametrize('tail', ['Another unsupported claim is asserted.', '- Another unsupported claim is asserted.',
                                  '| Something | A different ungrounded assertion |'])
def test_every_material_sentence_bullet_and_table_row_needs_coverage(tail):
    c = passage('Written approval is required before disclosure.')
    answer = c.text + ' ' + c.citation_label + '\n' + tail
    compiled, _ = citations.compile_citations(answer, [c])
    record = citation_audit.audit(compiled, [c], allowed_version_ids=['v1'])
    assert any(v['code'] == 'uncited_answer' for v in record['violations'])


def test_compiler_inspects_uncovered_claims_after_an_existing_valid_tag():
    c = passage('Written approval is required before disclosure.')
    answer = c.text + ' ' + c.citation_label + '\n' + c.text
    compiled, _ = citations.compile_citations(answer, [c])
    assert compiled.count(c.citation_label) == 2
    assert not citations.validate_citations(compiled, [c]).uncited


@pytest.mark.parametrize('heading,answer,want', [
    ('Fee (USD)', 'The fee is 275.', '275 USD'),
    ('Fee (EUR)', 'The fee is 275.', '275 EUR'),
    ('Fee (USD millions)', 'The fee is 275.', '275 USD million'),
    ('Fee (USD millions)', 'The fee is 275 million.', '275 USD million'),
])
def test_declared_currency_and_scale_cannot_silently_disappear(heading, answer, want):
    text = f'| Item | {heading} |\n| --- | --- |\n| Renewal | 275 |'
    fixed, added, wrong = verification.check_stated_units('What is the renewal fee?', answer, [text])
    assert want in fixed and added and not wrong


def test_already_explicit_currency_is_not_duplicated_and_wrong_currency_is_reported():
    text = '| Item | Fee (USD) |\n| --- | --- |\n| Renewal | 275 |'
    fixed, added, wrong = verification.check_stated_units('What is the fee?', 'The fee is 275 USD.', [text])
    assert fixed == 'The fee is 275 USD.' and not added and not wrong
    _, _, wrong = verification.check_stated_units('What is the fee?', 'The fee is 275 EUR.', [text])
    assert wrong


# ---------------------------------------------------------------- the whole QueryService path, with a scripted draft

CLOSING = {"uncited_answer", "claim_unsupported", "claim_unverified", "audit_unavailable", "citation_unauthorized"}


def ask(tmp_path, monkeypatch, source, draft, question="What does the document say?", name="policy.txt"):
    """`draft` may hold LABEL, replaced by the passage's citation tag. Retrieval is stubbed; the gateway is scripted."""
    from test_evidence_get import Lib

    from docket.core.config import Settings
    from docket.inference.providers.gateway import FakeInferenceGateway
    from docket.knowledge.retrieval.hybrid import RankedChunk
    from docket.knowledge.retrieval.resolver import EvidenceResolver
    from docket.operations import status
    from docket.intelligence.query import service as service_module

    lib = Lib(tmp_path)
    sid = lib.source("/a")
    cid = lib.chunk(sid, lib.version(sid, file_path=f"/a/{name}"), 0, source)
    resolver = EvidenceResolver(lib.factory)
    label = resolver.resolve_many([cid])[0].citation_label
    monkeypatch.setattr(service_module, "hybrid_search", lambda **kw: [RankedChunk(chunk_id=cid, score=1.0)])
    svc = service_module.QueryService(engine=lib.engine, table=None, resolver=resolver, settings=Settings(),
                                      gateway=FakeInferenceGateway(canned_response=draft.replace("LABEL", label)))
    deltas: list[str] = []
    result = svc.ask(question, mode=service_module.QueryMode.FAST, on_delta=deltas.append)
    assert deltas in ([], [result.answer]), "only the checked answer may be streamed"
    return result, label, status.ask_metadata(result)


def codes_of(result):
    return {v["code"] for v in (result.answer_checks or {}).get("violations") or []}


@pytest.mark.parametrize("source,draft", [
    ("Confidentiality obligations remain mandatory.", "Confidentiality obligations are permanently waived. LABEL"),
    ("Written approval is required before disclosure.", "Disclosure is permitted without written approval. LABEL"),
    ("The study reports an association, not a cause.", "The study proves a cause. LABEL"),
    ("The buyer must notify the seller.", "The seller must notify the buyer. LABEL"),
    ("Access is allowed unless the account is suspended.", "Access is allowed. LABEL"),
    ("Access is allowed. However, suspended accounts are refused.", "Access is allowed. LABEL"),
    ("Access is allowed\nunless the account is suspended.", "Access is allowed. LABEL"),
    ("Written approval is required before disclosure.",
     "Written approval is required before disclosure. LABEL\nThe approval may be skipped on weekends."),
])
def test_ask_never_publishes_an_unestablished_claim_and_still_answers_with_the_source(tmp_path, monkeypatch, source, draft):
    result, label, meta = ask(tmp_path, monkeypatch, source, draft)
    assert not result.abstained and result.answer.startswith("The cited passages state:") and label in result.answer
    assert all("> " + line in result.answer for line in source.splitlines())
    assert draft.replace("LABEL", label) not in result.answer and "weekends" not in result.answer
    assert "prose_limited" in codes_of(result) and not (codes_of(result) & CLOSING)
    assert meta["answer_outcome"] == "partial"


HANDBOOK = ("Harbor Lane Bakery Staff Handbook\nThe bakery opens at 6:30 in the morning. Every employee receives 18 days of paid "
            "leave per year. Ovens must be cleaned at the end of every shift.")


@pytest.mark.parametrize("draft", [
    "Each employee receives 18 days of paid leave per year. LABEL",
    "Each employee receives 18 days of paid leave per year.\nLABEL",
    "- **Every employee receives 18 days of paid leave per year.** LABEL",
])
def test_ask_publishes_a_restated_source_sentence_unchanged(tmp_path, monkeypatch, draft):
    result, label, meta = ask(tmp_path, monkeypatch, HANDBOOK, draft, "How many days of paid leave?")
    assert result.answer == draft.replace("LABEL", label)
    assert meta["answer_outcome"] == "complete" and not codes_of(result)
    assert result.citations and result.evidence_grants and result.evidence_grants[0].document_id


NET_SALES = ("## Net sales\nRevenue grew in most regions.\nTable 1: Net sales by region and product line, 2024 (EUR millions)\n"
             "| Region / product line | Quarter of 2024 - Q1 | Quarter of 2024 - Q3 | Full year |\n|---|---|---|---|\n"
             "| Northern Europe | | | |\n| Beverages | 40.1 | 41.2 | 170.0 |\n| Central Europe | | | |\n"
             "| Beverages | 61.0 | 65.0 | 250.0 |\n| Dairy | 22.0 | 21.7 | 88.3 |\n")


@pytest.mark.parametrize("draft,published", [
    ("In 2024, Beverages net sales in Central Europe in Q3 were 65.0 EUR million. LABEL", True),
    ("Dairy net sales in the third quarter of 2024 were 21.7 EUR million. LABEL", True),
    ("Beverages net sales in Central Europe in Q3 were 41.2 EUR million. LABEL", False),  # another group's row
    ("Beverages net sales in Central Europe in Q1 were 65.0 EUR million. LABEL", False),  # another column
    ("Beverages net sales in Central Europe in Q3 were not 65.0 EUR million. LABEL", False),
    ("Beverages net sales in Central Europe in Q3 grew to 65.0 EUR million. LABEL", False),  # prose words are no vocabulary
    ("Beverages net sales in Central Europe in Q3 were 65.0 GBP million. LABEL", False),
    ("Beverages net sales in Central Europe in Q3 were 65.0 and in Q1 61.0 EUR million. LABEL", False),
    ("Dairy net sales in Q3 were 65.0 EUR million. LABEL", False),
])
def test_ask_publishes_only_a_cell_named_by_its_row_and_column(tmp_path, monkeypatch, draft, published):
    result, label, _ = ask(tmp_path, monkeypatch, NET_SALES, draft, "What were net sales?")
    assert (result.answer == draft.replace("LABEL", label)) is published, result.answer


def test_quotation_adds_only_arithmetic_it_has_recomputed():
    c = passage("Admissions were 67446. Beds were not 612.")
    derivation = {"operation": "ratio", "value": "110.21", "displayed_decimals": 2,
                  "operands": [{"from": "passage", "value": "67446"}, {"from": "passage", "value": "612"}]}
    draft = "That is 110.21 admissions per bed. " + c.citation_label
    assert "67,446 ÷ 612 = 110.21" in prove_or_quote(draft, [c], [derivation]).answer
    assert "Arithmetic" not in prove_or_quote(draft, [c], [{**derivation, "value": "111"}]).answer


def test_ask_fails_closed_when_the_support_check_breaks(tmp_path, monkeypatch):
    from docket.intelligence.query import prose_support

    def fail(*args, **kwargs):
        raise RuntimeError("SYNTHETIC-CHECKER-SECRET")

    monkeypatch.setattr(prose_support, "prove_or_quote", fail)
    result, _, meta = ask(tmp_path, monkeypatch, HANDBOOK, "Each employee receives 18 days of paid leave per year. LABEL")
    assert result.abstained and not result.citations and "18" not in result.answer
    assert meta["answer_outcome"] == "infrastructure_failure" and "SYNTHETIC" not in str(meta)


def test_a_bare_value_from_an_unqualified_sentence_is_delivered(tmp_path, monkeypatch):
    result, label, meta = ask(tmp_path, monkeypatch, HANDBOOK, "18 days LABEL", "How many days of paid leave?")
    assert result.answer == "18 days " + label and meta["answer_outcome"] == "complete"


@pytest.mark.parametrize("source,draft", [
    ("The buyer pays the seller 500.", "The seller pays the buyer 500. LABEL"),
    ("The fee is 500 unless it is waived.", "The fee is 500. LABEL"),
    ("The limit is not 500.", "The limit is 500. LABEL"),
    ("The fee is 500.", "The fee is 500 and may not be disclosed. LABEL"),
    ("The fee is 500.", "The fee is 600. LABEL"),
])
def test_a_figure_does_not_carry_an_unestablished_claim(tmp_path, monkeypatch, source, draft):
    result, label, meta = ask(tmp_path, monkeypatch, source, draft)
    assert draft.replace("LABEL", label) not in result.answer and meta["answer_outcome"] != "complete"


def test_the_gate_holds_draft_text_until_it_is_checked(tmp_path, monkeypatch):
    result, _, _ = ask(tmp_path, monkeypatch, HANDBOOK, "The bakery never closes. LABEL")
    assert "never closes" not in result.answer  # `ask` also asserts the only delta is the checked answer


@dataclass
class Headed(Passage):
    heading: str | None = None


@pytest.mark.parametrize("heading,body,draft,published", [
    ("5.2 Notice", "Staff at Grade 5 give 3 months notice of resignation.",
     "Staff at Grade 5 give 3 months notice of resignation.", True),
    # one stored line used to read as a heading only, so no qualification of its body was seen
    ("Fees", "The fee is 500 unless it is waived.", "The fee is 500.", False),
    ("Access", "Access is allowed unless the account is suspended.", "Access is allowed.", False),
    ("Parties", "The buyer pays the seller 500.", "The seller pays the buyer 500.", False),
    ("Audits", "Access is allowed. However, suspended accounts are refused.", "Access is allowed.", False),
    ("Prohibited uses", "Staff may share the key.", "Staff may share the key.", False),
])
def test_a_heading_stored_on_the_same_line_does_not_hide_the_body(heading, body, draft, published):
    c = Headed(f"## {heading} {body}", heading=heading)
    out = prove_or_quote(f"{draft} {c.citation_label}", [c])
    assert out.limited is not published, out.answer
    if not published:
        assert f"> ## {heading} {body}" in out.answer


SEGMENTS = ("## Segments\nTable 1: Revenue by segment, FY2023 (USD thousands)\n| Segment | Q1 | Q2 |\n|---|---|---|\n"
            "| Customs brokerage | 4,900 | 5,018 |\n| Warehousing | 6,229 | 6,244 |\n")


@pytest.mark.parametrize("draft,published", [
    ("Customs brokerage revenue in Q2 was USD 5,018 thousand. LABEL", True),
    ("In the original FY2023 report, Customs brokerage revenue in the second quarter was USD 5,018 thousand. LABEL", True),
    ("In the revised FY2023 report, Customs brokerage revenue in the second quarter was USD 5,018 thousand. LABEL", False),
    ("Customs brokerage revenue in Q2 was USD 5,018 million. LABEL", False),  # not the scale the source states
    ("Warehousing revenue in Q2 was USD 5,018 thousand. LABEL", False),       # another row's figure
    ("Customs brokerage revenue in Q2 was USD 4,900 thousand. LABEL", False),  # another column's
    ("Customs brokerage revenue in Q2 was not USD 5,018 thousand. LABEL", False),
])
def test_a_scale_word_the_source_states_is_the_unit_not_a_figure(tmp_path, monkeypatch, draft, published):
    result, label, _ = ask(tmp_path, monkeypatch, SEGMENTS, draft, "What was Customs brokerage revenue in Q2?")
    assert (result.answer == draft.replace("LABEL", label)) is published, result.answer


@pytest.mark.parametrize("draft", ["Warehousing revenue in Q2 was USD 5,018. LABEL", "Customs brokerage revenue in Q2 was 4,900. LABEL"])
def test_another_cells_figure_is_not_published(tmp_path, monkeypatch, draft):
    result, label, _ = ask(tmp_path, monkeypatch, SEGMENTS, draft, "What was revenue in Q2?")
    assert result.answer != draft.replace("LABEL", label)


def test_original_is_not_said_of_a_restated_table(tmp_path, monkeypatch):
    draft = "In the original FY2023 report, Customs brokerage revenue in Q2 was USD 5,018 thousand. LABEL"
    restated = SEGMENTS.replace("FY2023 (USD", "FY2023 (restated) (USD")
    result, label, _ = ask(tmp_path, monkeypatch, restated, draft, "What was revenue in Q2?")
    assert result.answer != draft.replace("LABEL", label)
