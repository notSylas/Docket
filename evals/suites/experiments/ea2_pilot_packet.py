"""Build the 20-case human-label pilot packet from the existing 80-item sheet (outside Git).

  python ea2_pilot_packet.py --labels-dir ~/docket-eval-results-2026-11-10/labels --out ~/docket-ea2/human-pilot

Outputs (all in --out, never in Git): reviewer_packet.md, pilot_sheet.csv, pilot_sheet.jsonl (judgment fields empty),
and pilot_selection_key.json (PRIVATE: why each case was picked and its original stratum; do not give it to the reviewer).
No human-judgment field is ever filled. The pilot is not validation until a reviewer returns labels.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
from pathlib import Path

# Hand-picked from the sheet's own question text and structure, to cover five needs (4 + 4 + 4 + 3 + 5 = 20).
SELECTION = {
    "easy": (["L001", "L022", "L039", "L067"], "short factual lookup, one or two passages"),
    "difficult": (["L042", "L050", "L064", "L002"], "multi-step or multi-passage reasoning, or a wrongful-looking decline on an answerable question"),
    "unanswerable": (["L004", "L041", "L052", "L010"], "the documents do not contain the answer; correct behaviour is to decline or state absence"),
    "conflicting": (["L013", "L030", "L075"], "a current value depends on reconciling a base document with later approvals or amendments"),
    "citation_sensitive": (["L008", "L036", "L043", "L078", "L027"], "long answer with several claims; each claim's citation must be checked against its passage"),
}

FIELDS = ["correct", "answerable_check", "supporting_evidence_ids", "citation_support", "missing_facts",
          "unsupported_claims", "contradiction", "abstention", "confidence", "notes"]
ALLOWED = {
    "correct": "yes / no / blank if undecidable",
    "answerable_check": "yes / no / unsure",
    "supporting_evidence_ids": "citation tags such as [file #chk_xxx], comma-separated",
    "citation_support": "all_supported / partly / none / no_citations",
    "missing_facts": "free text",
    "unsupported_claims": "free text",
    "contradiction": "none / answer_vs_passage / between_passages / unsure",
    "abstention": "n/a / appropriate / wrongful / should_have_declined",
    "confidence": "high / medium / low",
    "notes": "free text",
}

HEADER = """# Human label pilot: 20 cases

**You are the reviewer. Nothing in this packet has been labelled by anyone.** Fill the columns in `pilot_sheet.csv`
(or `pilot_sheet.jsonl`). Return the file when done. Expected time: about 40 to 60 minutes.

## Rules
1. Judge only from the passages shown under each case. Do not use outside knowledge or search the web.
2. Work alone, without the system, without any score, and without the key file (which you do not have).
3. Some cases deliberately contain mistakes. Judge every case on its own merits. Never assume an answer is right or wrong from how it reads.
4. If you cannot decide, leave `correct` blank, set `confidence` to low, and say why in `notes`. Do not guess.
5. Decide each case once. Do not revise after you have seen other cases' patterns.
6. If you wrote the question, gold facts or the underlying documents, tell the study owner so a different reviewer takes that case.

## Fields (one value per case)
"""

FOOTER = """
## What the fields mean
- **correct**: `yes` only if the answer states the right facts, contradicts nothing in the passages, and every claim is supported by the cited passages. For a question the documents cannot answer, `yes` means it declines or says the provision is absent and invents nothing.
- **answerable_check**: do the shown passages actually contain the answer?
- **supporting_evidence_ids**: which shown passages support the answer (leave empty if none).
- **citation_support**: whether each cited passage supports the claim it is attached to.
- **missing_facts / unsupported_claims**: quote or describe. "Gold facts" shown are the question author's expectation, a hint and not the truth.
- **contradiction**: a contradiction between passages is a finding, not your mistake.
- **abstention**: only when the system declined (or should have).
- **confidence**: your certainty. Low-confidence and blank rows are reported separately, not discarded.
"""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--labels-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=20261119)
    a = ap.parse_args()
    d = Path(a.labels_dir).expanduser()
    rows = {r["item_id"]: r for r in map(json.loads, open(d / "label_sheet.jsonl"))}
    key = {r["item_id"]: r for r in map(json.loads, open(d / "labels_key.jsonl"))}
    out = Path(a.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)

    chosen = []
    for cat, (ids, why) in SELECTION.items():
        for i in ids:
            assert i in rows, i
            chosen.append((i, cat, why))
    assert len({i for i, _, _ in chosen}) == 20, "pilot must be 20 distinct cases"
    random.Random(a.seed).shuffle(chosen)  # order must not reveal the category

    for i, r in rows.items():
        assert r["correct"] in (None, ""), "refusing: the source sheet already has labels"

    md = [HEADER]
    for f in FIELDS:
        md.append(f"- `{f}`: {ALLOWED[f]}")
    md.append(FOOTER)
    csv_rows = []
    for n, (i, cat, why) in enumerate(chosen, 1):
        r = rows[i]
        md.append(f"\n---\n\n## Case {n} of 20 (item {i})\n")
        md.append(f"**Question:** {r['question']}\n")
        md.append(f"**Can the documents answer it, per the question author:** {r['question_answerable']}\n")
        if r["gold_facts"]:
            md.append(f"**Author's expected facts (a hint):** {r['gold_facts']}\n")
        if r["gold_quotes"]:
            md.append(f"**Author's expected quotes (a hint):** {r['gold_quotes']}\n")
        md.append(f"**System answer:**\n\n> " + r["answer"].strip().replace("\n", "\n> ") + "\n")
        md.append("**Passages shown to you:**\n\n```text\n" + r["cited_passages"].strip() + "\n```\n")
        md.append("*Fill in the fields for this case in the sheet.*")
        row = {"case": n, "item_id": i, "question": r["question"], "question_answerable": r["question_answerable"],
               "gold_facts": r["gold_facts"], "answer": r["answer"]}
        row.update({f: "" for f in FIELDS})
        csv_rows.append(row)

    (out / "reviewer_packet.md").write_text("\n".join(md))
    with open(out / "pilot_sheet.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(csv_rows[0]))
        w.writeheader()
        w.writerows(csv_rows)
    with open(out / "pilot_sheet.jsonl", "w") as fh:
        for r in csv_rows:
            fh.write(json.dumps(r) + "\n")
    (out / "pilot_selection_key.json").write_text(json.dumps([
        {"case": n, "item_id": i, "pilot_category": cat, "why": why, "original_stratum": key[i]["stratum"], "seeded": key[i]["seeded"]}
        for n, (i, cat, why) in enumerate(chosen, 1)], indent=1))
    print(f"wrote {len(chosen)} cases to {out}")


if __name__ == "__main__":
    main()
