from qs_harness import ScriptGateway, ev, make_service

from docket.services.query import multistep as ms


def test_extract_entities():
    e = ms.extract_entities('Who is the spouse of the performer of "Blue Moon" from Acme Holdings Ltd?')
    assert "Blue Moon" in e and "Acme Holdings Ltd" in e
    assert "Who" not in e


def test_gate_skips_simple_single_hop():
    assert not ms.should_run("What is the notice period in the lease?", ["The notice period is 30 days."])


def test_gate_runs_on_chain_or_missing_entity():
    assert ms.looks_chained("Who is the spouse of the person who founded Acme?")
    assert ms.should_run("When was Zorblax Corp founded?", ["Acme was founded in 1990."])


def test_plan_queries_bounded_and_distinct():
    qs = ms.plan_queries("Where was the performer of Blue Moon born?",
                         ["Blue Moon is a song by Ella Fitz. Ella Fitz sang."], max_rounds=2)
    assert 1 <= len(qs) <= 2 and len(set(qs)) == len(qs)
    assert any("Ella Fitz" in q for q in qs)


def test_llm_subquery_used_first_and_none_ignored():
    gw = ScriptGateway("Ella Fitz birthplace")
    qs = ms.plan_queries("Where was the performer of Blue Moon born?", ["Blue Moon is a song by Ella Fitz."],
                         gateway=gw, use_llm=True)
    assert qs[0] == "Ella Fitz birthplace"
    assert gw.generate_calls[0]["think"] is False
    gw2 = ScriptGateway("NONE")
    assert ms.llm_subquery(gw2, "q", ["t"]) is None


def test_extend_caps_extra_chunks():
    base = [ev(0, "Blue Moon is a song by Ella Fitz.")]
    pool = [ev(i, f"Ella Fitz fact {i}") for i in range(1, 12)]
    out, info = ms.extend("Where was the performer of Blue Moon born?", base, lambda q: pool,
                          max_extra=4)
    assert len(out) == 5 and info["added"] == 4


def test_extend_never_raises():
    def bad(q):
        raise RuntimeError("x")

    out, info = ms.extend("Where was the performer of Blue Moon born?", [ev(0, "t")], bad)
    assert len(out) == 1


def test_service_adds_bridge_chunk_and_flag_off_does_not(monkeypatch):
    chunks = [ev(0, "Blue Moon is a song by Ella Fitz."), ev(1, "unrelated"), ev(2, "unrelated2"),
              ev(3, "Ella Fitz was born in Newport News.")]

    def search(kw):
        return ["c3"] if "Ella Fitz" in kw["query"] and kw["query"] != "x" else ["c0", "c1", "c2"]

    q = "Where was the performer of Blue Moon born?"
    gw = ScriptGateway("Born in Newport News. [doc.txt #c3]")
    svc = make_service(monkeypatch, chunks, gw, search=search, multistep="on", multistep_llm=False)
    svc._ask_fast(q)
    assert "[doc.txt #c3]" in gw.generate_calls[-1]["prompt"]
    gw2 = ScriptGateway("I don't know based on the available evidence.")
    svc2 = make_service(monkeypatch, chunks, gw2, search=search, multistep="off")
    svc2._ask_fast(q)
    assert "[doc.txt #c3]" not in gw2.generate_calls[-1]["prompt"]
