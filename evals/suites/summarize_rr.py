"""Summarize a run_rr_eval results.jsonl: per-category metrics (separate dimensions) and a per-question table.

    python evals/suites/summarize_rr.py <run_dir>/results.jsonl [--md out.md]
Rates are over runs (question x repeat). 'n/a' dimensions are excluded from that dimension's denominator.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path


def rate(vals):
    vals = [v for v in vals if v is not None]
    return f"{sum(vals)}/{len(vals)}" if vals else "n/a"


def main() -> None:
    path = Path(sys.argv[1])
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    out = [f"Runs: {len(rows)} ({len({r['id'] for r in rows})} questions)\n",
           "| category | runs | retrieval | answer | citation | locator | false-complete |", "|---|---|---|---|---|---|---|"]
    cats = defaultdict(list)
    for r in rows:
        cats[r["category"]].append(r)
    cats["ALL"] = rows
    for c, rs in cats.items():
        out.append(f"| {c} | {len(rs)} | {rate([r['retrieval_ok'] for r in rs])} | {rate([r['answer_ok'] for r in rs])} | "
                   f"{rate([r['citation_ok'] for r in rs])} | {rate([r['locator_ok'] for r in rs])} | "
                   f"{rate([r['false_complete'] for r in rs])} |")
    out += ["", "| question | cat | mode | retr | ans | cite | page | notes |", "|---|---|---|---|---|---|---|---|"]
    by_q = defaultdict(list)
    for r in rows:
        by_q[r["id"]].append(r)
    f = lambda v: "-" if v is None else ("Y" if v else "N")  # noqa: E731
    for qid, rs in by_q.items():
        note = "; ".join(sorted({r["answer_note"] for r in rs if r.get("answer_note")}))[:90]
        out.append(f"| {qid} | {rs[0]['category']} | {'/'.join(sorted({r['mode'] or '?' for r in rs}))} | "
                   f"{''.join(f(r['retrieval_ok']) for r in rs)} | {''.join(f(r['answer_ok']) for r in rs)} | "
                   f"{''.join(f(r['citation_ok']) for r in rs)} | {''.join(f(r['locator_ok']) for r in rs)} | {note} |")
    text = "\n".join(out)
    print(text)
    if "--md" in sys.argv:
        Path(sys.argv[sys.argv.index("--md") + 1]).write_text(text + "\n")


if __name__ == "__main__":
    main()
