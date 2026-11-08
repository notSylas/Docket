from qs_harness import ScriptGateway, ev, make_service

from docket.infra.retrieval.rerank import rerank


def _cands(n=6):
    return [ev(i, f"text {i}") for i in range(n)]


def test_rerank_orders_by_score_and_cuts():
    c = _cands()
    out, info = rerank("q", c, lambda q, p: 1.0 if "text 4" in p else 0.0, top_k=3)
    assert out[0].chunk_id == "c4"
    assert [x.chunk_id for x in out[1:]] == ["c0", "c1"]  # stable ties keep RRF order
    assert info["fallback"] is None


def test_rerank_error_falls_back_to_rrf_order():
    def boom(q, p):
        raise RuntimeError("ollama down")

    out, info = rerank("q", _cands(), boom, top_k=3)
    assert [x.chunk_id for x in out] == ["c0", "c1", "c2"]
    assert info["fallback"].startswith("error")


def test_rerank_timeout_falls_back():
    import time

    out, info = rerank("q", _cands(), lambda q, p: time.sleep(1) or 1.0, top_k=2, timeout_s=0.05)
    assert [x.chunk_id for x in out] == ["c0", "c1"]
    assert info["fallback"] == "timeout"


def test_service_off_uses_plain_topk(monkeypatch):
    chunks = _cands()
    gw = ScriptGateway("The answer is text 4. [doc.txt #c4]")
    svc = make_service(monkeypatch, chunks, gw, rerank="off")
    svc._ask_fast("q")
    assert svc.search_calls[0]["top_k"] == 3


def test_service_rerank_promotes_candidate(monkeypatch):
    chunks = _cands()
    gw = ScriptGateway("The answer is text 4. [doc.txt #c4]")
    svc = make_service(monkeypatch, chunks, gw, rerank="ollama", rerank_candidates=6,
                       rerank_workers=1)
    svc._rerank_scorer = lambda q, p: 5.0 if "text 4" in p else 0.0
    res = svc._ask_fast("q")
    assert svc.search_calls[0]["top_k"] == 6
    assert "[doc.txt #c4]" in gw.generate_calls[0]["prompt"]
    assert "[doc.txt #c5]" not in gw.generate_calls[0]["prompt"]
    assert not res.abstained


def test_service_rerank_failure_keeps_rrf(monkeypatch):
    chunks = _cands()
    gw = ScriptGateway("ok [doc.txt #c0]")
    svc = make_service(monkeypatch, chunks, gw, rerank="ollama", rerank_candidates=6)

    def boom(q, p):
        raise RuntimeError("x")

    svc._rerank_scorer = boom
    res = svc._ask_fast("q")
    assert not res.abstained
    assert "[doc.txt #c2]" in gw.generate_calls[0]["prompt"]
    assert "[doc.txt #c3]" not in gw.generate_calls[0]["prompt"]
