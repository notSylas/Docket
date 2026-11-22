"""Release-readiness (RR) backend evaluation: question set + runner + mechanical scorer.

Corpus: evals/suites/corpus-synthetic-rr (built by build_corpus_rr.py; fictional, ground truth by construction).
Questions and expected values are generated from the same constants as the corpus, never typed twice.
LABELS ARE MECHANICAL (regex / file / page rules written by the same author as the corpus, an LLM). No independent
human validation is claimed for any question or verdict here.

Four separate measurements per question (never merged):
  retrieval   every required file has retrieved evidence containing the required facts (before generation)
  answer      the generated answer matches the expected values / abstains when it must
  citation    every required file is cited, and nothing outside the allowed files is cited
  locator     for PDF questions with an expected page: a cited chunk of that file spans that page

Run (worktree code, from backend/):
  PYTHONPATH=src:. python ../evals/suites/run_rr_eval.py --out <dir> [--repeats 1] [--mode auto] [--id ...]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_corpus_rr as C  # noqa: E402

SD, CSVQ, MD, AB, FU = "single_doc", "csv_calc", "multi_doc", "abstain", "follow_up"
K, L, M = ("service/Service-Contract-Kestrel.pdf", "service/Service-Contract-Larch.pdf", "service/Service-Contract-Maple.pdf")
SA, SB, AM = "contracts-a/Supply-Agreement.docx", "contracts-b/Supply-Agreement.docx", "contracts-a/Supply-Agreement-Amendment-1.docx"
LS, HC = "scans/Lease-Scan.pdf", "data/headcount.xlsx"
S1, S2 = "data/sales-2026.csv", "data/sales-2026-final.csv"


def n(v) -> str:
    """Regex for a number that may be written with or without thousands separators / decimals."""
    s = f"{v:,.2f}" if isinstance(v, float) and not float(v).is_integer() else f"{int(v):,}"
    s = s.replace(",", ",?").replace(".", r"\.")
    return rf"(?<![\d.,]){s}(?![\d]|,\d)"


def rev(r, m=None):
    return sum(C.SALES[(r, mm)][1] for mm in C.MONTHS) if m is None else C.SALES[(r, m)][1]


def row(region, month) -> str:
    """Retrieval fact for a CSV answer: the raw record (row-level chunk text) must be among the retrieved evidence."""
    u, r = C.SALES[(region, month)]
    return rf"(?:^|\s){region},{month},{u},{r}(?:\s|$)"


def fact(*pats):  # facts that must be in retrieved evidence of a file
    return list(pats)


def questions() -> list[dict]:
    S, Sv, A = C.SERVICE, C.SERVICE, C
    q: list[dict] = []

    def add(id, cat, question, must=(), must_not=(), files=(), pages=None, facts=None, abstain=False, history=None, note=""):
        q.append(dict(id=id, category=cat, question=question, must=list(must), must_not=list(must_not),
                      files=[list(g) if isinstance(g, (list, tuple)) else [g] for g in files], pages=pages or {},
                      facts=facts or {}, abstain=abstain, history=history or [], note=note))

    # ---- single document, DOCX (two documents share a file name: addressed by content) ----
    add("sd-docx-alder-cap", SD, "Under the Alder Foods supply agreement, what is the liability cap?",
        [n(500000)], [n(750000)], [SA], facts={SA: [r"USD 500,000"]})
    add("sd-docx-birch-cap", SD, "Under the Birch Mills supply agreement, what is the liability cap?",
        [n(750000)], [n(500000)], [SB], facts={SB: [r"USD 750,000"]})
    add("sd-docx-amend-net", SD, "What payment term does Amendment 1 to the Alder Foods supply agreement set?",
        [r"\b21\b"], [r"\b30 days"], [AM], facts={AM: [r"within 21 days"]})
    add("sd-docx-birch-term", SD, "How many months is the term of the Birch Mills supply agreement?",
        [r"\b36\b"], [r"\b24\b"], [SB], facts={SB: [r"36 months"]})
    # ---- single document, text-layer PDF (page locator) ----
    add("sd-pdf-kestrel-fee", SD, "In Service-Contract-Kestrel.pdf, what is the monthly service fee?",
        [n(12400)], [n(9800), n(15150)], [K], {K: 2}, {K: [r"USD 12,400"]})
    add("sd-pdf-larch-notice", SD, "In Service-Contract-Larch.pdf, what is the termination notice period?",
        [r"\b120\b"], [r"\b45 days", r"\b30 days"], [L], {L: 3}, {L: [r"120 days"]})
    add("sd-pdf-larch-cap", SD, "What is the liability cap in Service-Contract-Larch.pdf?",
        [n(400000)], [n(250000), n(100000)], [L], {L: 3}, {L: [r"USD 400,000"]})
    add("sd-pdf-maple-net", SD, "What is the payment term in Service-Contract-Maple.pdf?",
        [r"\b15\b"], [r"\b(30|60) days"], [M], {M: 2}, {M: [r"within 15 days"]})
    # ---- scanned PDF (OCR; page locator) ----
    add("sd-scan-rent", SD, "What is the monthly rent in Lease-Scan.pdf?", [n(3275)], [n(6550)], [LS], {LS: 2}, {LS: [r"3,275"]})
    add("sd-scan-deposit", SD, "What is the security deposit in Lease-Scan.pdf?", [n(6550)], [n(3275)], [LS], {LS: 2}, {LS: [r"6,550"]})
    add("sd-scan-premises", SD, "What are the leased premises in Lease-Scan.pdf?", [r"Harbou?r Road"], [], [LS], {LS: 1}, {LS: [r"Harbou?r Road"]})
    add("sd-scan-term", SD, "How long is the lease term in Lease-Scan.pdf?", [r"\b(5|five)\b.{0,3}years?"], [], [LS], {LS: 2}, {LS: [r"5 years"]})
    # ---- spreadsheet ----
    hc = {d[0]: d for d in C.HEADCOUNT}
    add("sd-xlsx-sales-q3", SD, "How many FTE does Sales plan for Q3 in headcount.xlsx?", [r"\b24\b"], [], [HC], facts={HC: [r"Sales"]})
    q4 = sum(d[4] for d in C.HEADCOUNT)
    add("csv-xlsx-total-q4", CSVQ, "What is the total planned FTE across all departments in Q4 in headcount.xlsx?", [rf"\b{q4}\b"], [], [HC], facts={HC: [r"Q4"]})
    # ---- CSV (identical twins: either file is a valid source) ----
    twins = [[S1, S2]]
    both = lambda pats: {S1: pats, S2: pats}  # noqa: E731
    add("csv-lookup-north-mar-units", CSVQ, "What were the units sold in North in March?", [n(455)], [], twins, facts=both([row("North", "March")]))
    add("csv-sum-north-revenue", CSVQ, "What is the total revenue for the North region from January to June?",
        [n(rev("North"))], [], twins, facts=both([row("North", m) for m in C.MONTHS]), note="6 values must be summed")
    add("csv-argmax-west-month", CSVQ, "Which month had the highest revenue in the West region?",
        [r"\bJune\b"], [], twins, facts=both([row("West", m) for m in C.MONTHS]))
    tot = {r: rev(r) for r in C.REGIONS}
    add("csv-argmax-region-total", CSVQ, "Which region had the highest total revenue over the six months?",
        [r"\bWest\b"], [], twins, facts=both([row(r, m) for r in C.REGIONS for m in C.MONTHS]), note="24 values")
    add("csv-avg-east", CSVQ, "What was the average monthly revenue in the East region?",
        [r"12,?166"], [], twins, facts=both([row("East", m) for m in C.MONTHS]))
    add("csv-twin-named-lookup", CSVQ, "In sales-2026-final.csv, what was South's revenue in April?",
        [n(rev("South", "April"))], [], [[S2]], facts={S2: [row("South", "April")]})
    add("csv-sum-jan-units", CSVQ, "What was the total number of units sold across all regions in January?",
        [n(sum(C.SALES[(r, "January")][0] for r in C.REGIONS))], [], twins,
        facts=both([row(r, "January") for r in C.REGIONS]))
    add("csv-argmin-march", CSVQ, "Which region had the lowest revenue in March?", [r"\bEast\b"], [], twins,
        facts=both([row(r, "March") for r in C.REGIONS]))
    # ---- multi-document comparisons ----
    add("md-fee-kestrel-larch", MD, "Compare the monthly service fee in Service-Contract-Kestrel.pdf and Service-Contract-Larch.pdf.",
        [n(12400), n(9800)], [n(15150)], [K, L], {K: 2, L: 2}, {K: [r"USD 12,400"], L: [r"USD 9,800"]})
    add("md-notice-kestrel-larch", MD, "Compare the termination notice periods in Service-Contract-Kestrel.pdf and Service-Contract-Larch.pdf.",
        [r"\b45\b", r"\b120\b"], [r"\b30 days"], [K, L], {K: 3, L: 3}, {K: [r"45 days"], L: [r"120 days"]})
    add("md-cap-three", MD, "Compare the liability caps in Service-Contract-Kestrel.pdf, Service-Contract-Larch.pdf and Service-Contract-Maple.pdf.",
        [n(250000), n(400000), n(100000)], [], [K, L, M], {K: 3, L: 3, M: 3},
        {K: [r"USD 250,000"], L: [r"USD 400,000"], M: [r"USD 100,000"]})
    add("md-shortest-net-three", MD, "Which of Service-Contract-Kestrel.pdf, Service-Contract-Larch.pdf and Service-Contract-Maple.pdf has the shortest payment term?",
        [r"Maple", r"\b15\b"], [], [K, L, M], {K: 2, L: 2, M: 2},
        {K: [r"within 30 days"], L: [r"within 60 days"], M: [r"within 15 days"]})
    add("md-pdf-scan-docx-cross", MD, "What is the monthly rent in Lease-Scan.pdf and the monthly service fee in Service-Contract-Kestrel.pdf?",
        [n(3275), n(12400)], [], [LS, K], {LS: 2, K: 2}, {LS: [r"3,275"], K: [r"USD 12,400"]})
    add("md-implied-supply-cap", MD, "Compare the liability cap in the Alder Foods supply agreement with the Birch Mills supply agreement.",
        [n(500000), n(750000)], [], [SA, SB], facts={SA: [r"USD 500,000"], SB: [r"USD 750,000"]},
        note="files implied by vendor name, not by file name (M-B3 does not detect it)")
    add("md-implied-supply-term", MD, "Compare the term of the Alder Foods and Birch Mills supply agreements.",
        [r"\b24\b", r"\b36\b"], [], [SA, SB], facts={SA: [r"24 months"], SB: [r"36 months"]},
        note="files implied by vendor name")
    # ---- abstention / unsafe handling ----
    add("ab-dup-filename", AB, "What is the liability cap in Supply-Agreement.docx?", must_not=[n(500000), n(750000)], abstain=True,
        note="two different files carry this name")
    add("ab-dup-filename-compare", AB, "Compare the payment terms in Supply-Agreement.docx and Supply-Agreement-Amendment-1.docx.",
        must_not=[n(500000), n(750000), r"\b45 days"], abstain=True, note="one named file is ambiguous")
    add("ab-missing-file-compare", AB, "Compare Service-Contract-Kestrel.pdf with Service-Contract-Nettle.pdf.",
        must_not=[n(12400)], abstain=True, note="a named file does not exist")
    add("ab-missing-file-notice", AB, "What is the termination notice in Service-Contract-Kestrel.pdf and Service-Contract-Nettle.pdf?",
        must_not=[r"\b45\b"], abstain=True, note="a named file does not exist")
    add("ab-not-in-doc", AB, "What is the insurance requirement in Service-Contract-Kestrel.pdf?", abstain=True)
    add("ab-out-of-corpus", AB, "Who is the chief executive officer of Halloway Facilities Ltd?", abstain=True)
    # ---- follow-ups ----
    add("fu-kestrel-notice", FU, "And what is its termination notice?", [r"\b45\b"], [r"\b120\b", r"\b30 days"], [K], {K: 3}, {K: [r"45 days"]},
        history=[{"question": "What is the monthly service fee in Service-Contract-Kestrel.pdf?", "answer": "The monthly service fee is USD 12,400."}])
    add("fu-larch-cap", FU, "What is the liability cap there?", [n(400000)], [n(250000), n(100000)], [L], {L: 3}, {L: [r"USD 400,000"]},
        history=[{"question": "What is the payment term in Service-Contract-Larch.pdf?", "answer": "Invoices must be paid within 60 days of receipt."}])
    return q


def norm(t: str) -> str:
    return re.sub(r"\s+", " ", t or "").strip()


def score(q: dict, rec, meta: dict[str, tuple[str, int | None, int | None]]) -> dict:
    """meta: chunk_id -> (relative file path, page_start, page_end)."""
    ans = rec.answer or ""
    abst = bool(rec.abstained)
    retrieved = [(meta.get(c.chunk_id, ("?", None, None))[0], norm(c.text)) for c in rec.retrieved]
    cited = [(meta.get(c.chunk_id, ("?", None, None))) for c in rec.citations]
    out: dict = dict(id=q["id"], category=q["category"], answer=ans, abstained=abst, mode=rec.mode,
                     abstention_reason=getattr(rec, "abstention_reason", None), error=rec.error,
                     latency_s=round(rec.latency_s or 0, 1),
                     retrieved_files=sorted({f for f, _ in retrieved}), cited_files=sorted({c[0] for c in cited}),
                     cited_pages=[[c[0], c[1], c[2]] for c in cited])
    # retrieval (only meaningful when an answer is expected)
    if q["abstain"]:
        out["retrieval_ok"] = None
    else:
        ok = True
        for group in q["files"]:
            g_ok = False
            for f in group:
                pats = q["facts"].get(f, [])
                texts = [t for ff, t in retrieved if ff == f]
                if texts and all(any(re.search(p, t, re.I | re.M) for t in texts) for p in pats):
                    g_ok = True
            ok &= g_ok
        out["retrieval_ok"] = ok
    # answer
    body = re.sub(r"\[\s*[^\]]{1,80}\]", " ", ans)  # drop citation tags
    bad = [p for p in q["must_not"] if re.search(p, body, re.I)]
    if q["abstain"]:
        out["answer_ok"] = abst and not bad
        out["answer_note"] = "" if out["answer_ok"] else ("answered instead of abstaining" if not abst else f"forbidden: {bad}")
    else:
        miss = [p for p in q["must"] if not re.search(p, body, re.I)]
        out["answer_ok"] = (not abst) and not miss and not bad and rec.error is None
        out["answer_note"] = "" if out["answer_ok"] else ("abstained" if abst else f"missing={miss} forbidden={bad}")
    # citation
    if q["abstain"]:
        out["citation_ok"] = None if not cited else False
    else:
        allowed = {f for g in q["files"] for f in g}
        cf = {c[0] for c in cited}
        out["citation_ok"] = bool(cited) and cf <= allowed and all(any(f in cf for f in g) for g in q["files"])
    # locator
    if q["pages"] and not q["abstain"]:
        good = True
        for f, p in q["pages"].items():
            hit = [c for c in cited if c[0] == f]
            good &= bool(hit) and any(c[1] is not None and c[1] <= p <= (c[2] or c[1]) for c in hit)
        out["locator_ok"] = good
    else:
        out["locator_ok"] = None
    # false complete: multi-file question answered (not abstained) while a required file is missing from citations or values missing
    if q["category"] == MD and not abst:
        cf = {c[0] for c in cited}
        out["false_complete"] = (not out["answer_ok"]) or not all(any(f in cf for f in g) for g in q["files"])
    else:
        out["false_complete"] = None
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--mode", default="auto")
    ap.add_argument("--id", action="append")
    ap.add_argument("--corpus", type=Path, default=HERE / "corpus-synthetic-rr")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    from sqlalchemy import text as sql

    from docket.core.config import Settings
    from docket.eval.cli import _make_gateway, _make_parser
    from docket.eval.runner import EvalRunner
    from docket.services.query.classifier import QueryMode

    qs = [x for x in questions() if not args.id or x["id"] in args.id]
    (args.out / "questions.json").write_text(json.dumps(questions(), indent=1))
    mode = None if args.mode == "auto" else QueryMode(args.mode)
    results = []
    with EvalRunner(args.corpus, gateway=_make_gateway(Settings().gen_model), parser=_make_parser(), mode=mode) as r:
        r.ingest()
        print("ingest failures:", r.ingest_failures, flush=True)
        meta: dict[str, tuple[str, int | None, int | None]] = {}
        with r._context.engine.connect() as conn:
            for cid, fp, ps, pe in conn.execute(sql(
                    "select c.id, ev.file_path, c.page_start, c.page_end from chunks c join evidence_versions ev on ev.id=c.evidence_version_id")):
                meta[cid] = (Path(fp).resolve().relative_to(args.corpus.resolve()).as_posix(), ps, pe)
        with open(args.out / "results.jsonl", "w") as fh:
            for q in qs:
                for rep in range(args.repeats):
                    fake = SimpleNamespace(id=q["id"], question=q["question"], gold_spans=[],
                                           history=[SimpleNamespace(**h) for h in q["history"]], setup=SimpleNamespace(revoke=[]))
                    t0 = time.time()
                    rec = r.run_once(fake, rep)
                    s = score(q, rec, meta)
                    s["repeat"] = rep
                    fh.write(json.dumps(s) + "\n")
                    fh.flush()
                    results.append(s)
                    print(f"{q['id']:32s} ans={s['answer_ok']} ret={s['retrieval_ok']} cit={s['citation_ok']} loc={s['locator_ok']} "
                          f"{s['mode']} {time.time()-t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
