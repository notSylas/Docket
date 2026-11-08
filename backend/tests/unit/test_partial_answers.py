from qs_harness import ScriptGateway, ev, make_service

from docket.prompts.query import PARTIAL_NOTE
from docket.services.query.prompts import ABSTENTION_PHRASE

CH = [ev(0, "The fee is 40 USD."), ev(1, "other")]


def _svc(mp, gw, flag):
    return make_service(mp, CH, gw, partial_answers=flag)


def test_off_keeps_abstention(monkeypatch):
    gw = ScriptGateway(ABSTENTION_PHRASE)
    res = _svc(monkeypatch, gw, "off")._ask_fast("What is the fee and the due date?")
    assert res.abstained and len(gw.generate_calls) == 1 and not res.partial


def test_on_answers_supported_part_with_citation(monkeypatch):
    gw = ScriptGateway(ABSTENTION_PHRASE, "The fee is 40 USD. [doc.txt #c0] Not found in the context: the due date.")
    res = _svc(monkeypatch, gw, "on")._ask_fast("What is the fee and the due date?")
    assert not res.abstained and res.partial
    assert res.citations and res.citations[0].chunk_id == "c0"
    assert PARTIAL_NOTE in gw.generate_calls[1]["system"]


def test_on_but_still_unsupported_stays_abstained(monkeypatch):
    gw = ScriptGateway(ABSTENTION_PHRASE)
    res = _svc(monkeypatch, gw, "on")._ask_fast("Who is the CEO?")
    assert res.abstained and not res.partial


def test_uncited_partial_is_rejected(monkeypatch):
    gw = ScriptGateway(ABSTENTION_PHRASE, "The fee is 40 USD with no citation.")
    res = _svc(monkeypatch, gw, "on")._ask_fast("fee?")
    assert res.abstained


def test_invented_citation_is_rejected(monkeypatch):
    gw = ScriptGateway(ABSTENTION_PHRASE, "The fee is 40 USD. [doc.txt #zzz]")
    res = _svc(monkeypatch, gw, "on")._ask_fast("fee?")
    assert res.abstained


def test_normal_answer_untouched(monkeypatch):
    gw = ScriptGateway("The fee is 40 USD. [doc.txt #c0]")
    res = _svc(monkeypatch, gw, "on")._ask_fast("fee?")
    assert not res.abstained and len(gw.generate_calls) == 1
