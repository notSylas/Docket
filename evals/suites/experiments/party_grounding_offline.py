"""Offline experiment: are the party names an answer states present in the passages it cites?

Deterministic, no model calls, not part of the product. Input is a recorded run: one JSON object per line with
`id`, `result.answer` and `reads` (the text of each cited passage). Citation tags, file names and location lines
are never support: only cited passage text is.

Two variants:
  party-sentence  names in sentences that talk about parties (party, parties, counterparty, between, among)
  all-names       every name-like phrase in the answer

A name is unsupported when its words do not appear, in order, in any cited passage. Names the question itself used
and document or section titles are not claims about who a party is, so they are skipped.

Usage (from the repository root, with the backend environment):
  python evals/suites/experiments/party_grounding_offline.py RUNS.jsonl [OUT.json]
"""
from __future__ import annotations

import json
import re
import sys

from docket.knowledge.documents.identity_first import normalise, question_names

TAG = re.compile(r"\[[^\[\]]*#[^\[\]]*\]")
PARTY_SENTENCE = re.compile(r"\b(?:part(?:y|ies)|counter-?part(?:y|ies)|between|among)\b", re.I)
#: A single token written as an organisation name: "GopageCorp", "AcmeHoldingsInc".
CAMEL = re.compile(r"\b[A-Z][a-z]+(?:[A-Z][A-Za-z]*)+\b")
TITLE_END = {"agreement", "agreements", "contract", "contracts", "section", "article", "law", "act", "clause",
             "context", "document", "appendix", "exhibit", "date", "term"}
NOT_A_NAME = {"yes", "no", "specifically", "the", "this", "these", "it", "state", "united states"}


def sentences(answer: str) -> list[str]:
    plain = TAG.sub(" ", answer).replace("*", "").replace("`", "")
    # A full stop inside "Inc." or "S.A." does not end a sentence: only one before a capital after a lower-case word.
    return [s for s in re.split(r"(?<=[a-z\)\"][.!?])\s+(?=[A-Z])|\n+", plain) if s.strip()]


def stated_names(answer: str, question: str, party_only: bool) -> list[str]:
    asked = " " + " ".join(normalise(question)) + " "
    found: dict[str, None] = {}
    for sentence in sentences(answer):
        if party_only and not PARTY_SENTENCE.search(sentence):
            continue
        candidates = [name.tokens for name in question_names(sentence)]
        candidates += [tuple(normalise(m.group(0))) for m in CAMEL.finditer(sentence)]
        for tokens in candidates:
            if not tokens or tokens[-1] in TITLE_END or " ".join(tokens) in NOT_A_NAME:
                continue
            phrase = " ".join(tokens)
            if f" {phrase} " not in asked:
                found.setdefault(phrase)
    return list(found)


def supported(phrase: str, passages: list[str]) -> bool:
    return any(f" {phrase} " in " " + " ".join(normalise(p)) + " " for p in passages)


def check(answer: str, question: str, passages: list[str], party_only: bool) -> dict:
    names = stated_names(answer, question, party_only)
    return {"checked": names, "unsupported": [n for n in names if not supported(n, passages)]}


def main(argv: list[str]) -> int:
    runs = [json.loads(line) for line in open(argv[0], encoding="utf-8")]
    questions = {r["id"]: r for r in json.load(open(argv[2], encoding="utf-8"))} if len(argv) > 2 else {}
    out = []
    for run in runs:
        result = run.get("result") or {}
        if not result or result.get("abstained"):
            continue
        question = questions.get(run["id"], {}).get("question") or run.get("question", "")
        passages = [c.get("text") or "" for c in run.get("reads", [])]
        out.append({"id": run["id"], "arm": run.get("arm"),
                    **{variant: check(result["answer"], question, passages, variant == "party_sentence")
                       for variant in ("party_sentence", "all_names")}})
    if len(argv) > 1:
        json.dump(out, open(argv[1], "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    for row in out:
        print(row["id"], "| party:", row["party_sentence"]["unsupported"], "| all:", row["all_names"]["unsupported"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
