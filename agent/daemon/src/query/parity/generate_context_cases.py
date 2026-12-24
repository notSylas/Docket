"""Writes context_cases.json from the Python implementations, so the Rust ones are compared on identical inputs.

Run with PYTHONPATH=agent/python/src. Every table and question here is invented; no model is called.
"""

import json
from pathlib import Path
from types import SimpleNamespace

from docket.intelligence.query import referents
from docket.intelligence.query.classifier import HeuristicQueryClassifier
from docket.intelligence.query.conversation import ConversationTurn, format_history_block, trim_history
from docket.intelligence.query.service import QueryService
from docket.prompts.query import rewrite_prompt

QUESTIONS = [
    "What is the notice period?", "Compare the two leases", "Comparison of Q1 and Q2 costs",
    "What is the difference between gross and net?", "Differences between the drafts", "North versus South",
    "A vs B", "A vs. B", "Which is better, plan A or plan B?", "Which are recommended?", "History of the pricing",
    "How the policy evolved", "What changed over time?", "Revenue over the years", "Timeline of the incident",
    "Why did margins fall?", "Why does it fail?", "Why is it late?", "What led to the recall?",
    "What caused the outage?", "Root cause of the defect", "Impact of the delay", "Effects of the tariff",
    "How does the fee affect renewals?", "Relationship between inflation and unemployment",
    "Trace the shipment", "What is downstream of the pump?", "All instances of the word penalty",
    "Every time the clause appears", "Each place where a fee is set", "List all vendors",
    "Which clauses across the contracts mention audit?", "Is it mentioned throughout?",
    "Is it in every document?", "Which sources mention Kestrel?", "What is the potential difference between A and B?",
    "Temperature difference between the two rooms", "Relationship between V and I according to Ohm's law",
    "What is the voltage across the resistor?", "Potential difference across the membrane",
    "Induced emf across the ends of a rod", "Where is the tracer stored?", "How many vsync events were there?",
    "Why was it approved?", "What is the comparative advantage?",
]

GROUPED = """## Sales
| Region / line | Quarter - Q1 | Quarter - Q2 | Full year |
|---|---|---|---|
| North | | | |
| Widgets | 22.0 | 19.7 | 88.3 |
| Assets | 1 | 2 | 3 |
| Gadgets | 70.8 | 76.9 | 297.3 |
| South | | | |
| Widgets | 10.1 | 11.2 | 40.0 |
| Assets | 4 | 5 | 6 |
| Totals | 1 | 2 | 3 |
"""
ONE_VALUE = """| Item | Fee | Notes |
|:---|---:|---|
| Plan A | | |
| Setup | 5 | |
| Plan B | | |
| Setup | | waived |
"""
FLAT = "| Line | Q1 | Q2 |\n|---|---|---|\n| Widgets | 1 | 2 |\n| Gadgets | 3 | 4 |\n"
THREE = "| Team | Headcount |\n|--|--|\n| East Office | |\n| Support staff | 4 |\n| West Office | |\n| Support staff | |\n| Head Office | |\n| Support staff | 9 |\n"

REFERENTS = [
    ("What were Widgets sales in Q2?", "Widgets sales in Q2 were 19.7.", [GROUPED]),
    ("What were Widgets sales in the North in Q2?", "19.7", [GROUPED]),
    ("What were Widgets in Q2?", "North Widgets 19.7 and South Widgets 11.2", [GROUPED]),
    ("What were Widgets in Q2?", "2", [FLAT]),
    ("What were Totals in Q2?", "2", [GROUPED]),
    ("What was the weather?", "x", [GROUPED]),
    ("What was North?", "x", [GROUPED]),
    ("What were Widgets?", "x", ["Widgets were fine in the North and the South."]),
    ("What were Widgets?", "x", [GROUPED]),
    ("What were the net assets?", "x", [GROUPED]),
    ("What were the assets?", "x", [GROUPED]),
    ("What is the Setup fee?", "5", [ONE_VALUE]),
    ("What is Setup?", "5", [ONE_VALUE]),
    ("How many support staff are there?", "4", [THREE]),
    ("Support staff headcount?", "4", [THREE]),
    ("Support staff headcount at the Head Office?", "9", [THREE]),
    ("What were Widgets in Q2?", "19.7", [FLAT, GROUPED]),
    ("?", "x", [GROUPED]),
]

HISTORIES = [
    [],
    [("What is the notice period in Kestrel?", "30 days. [Kestrel.pdf #c1]")],
    [(f"question {i}", f"answer {i} [a.pdf #c{i}] more") for i in range(9)],
    [("long one", "x" * 7000)],
    [("q" * 100, "a" * 2000), ("second", "b" * 3000), ("third", "c" * 2000)],
    [("\u00e9" * 3000, "\u00fc" * 4000)],
    [("about [n.txt #c2] this", "see [n.txt #c2] and [1] too")],
]

REPLIES = [
    ("And the notice period in Nettle?", "and Nettle?"), ("  padded query  ", "q"), ("", "q"), ("same", " same "),
    ("two\nlines", "q"), ("two\rlines", "q"), ("x" * 300, "q"), ("x" * 301, "q"),
    ("I don't have enough information to answer that question.", "q"),
]


def main() -> None:
    from docket.prompts.shared import ABSTENTION_PHRASE

    classifier = HeuristicQueryClassifier()
    intent = [{"question": q, "mode": classifier.classify(q).value} for q in QUESTIONS]
    refs = []
    for question, answer, cited in REFERENTS:
        found = referents.check(question, answer, [SimpleNamespace(text=t) for t in cited])
        refs.append({"question": question, "answer": answer, "cited": cited,
                     "clarification": None if found is None else referents.clarification(found)})

    seen: list[str] = []

    class Gateway:
        def __init__(self, reply):
            self.reply = reply

        def generate(self, *, system, prompt, **opts):
            seen.append(prompt)
            return self.reply

    def rewrite(reply, question, turns):
        service = QueryService.__new__(QueryService)
        service._gateway = Gateway(reply)
        service._settings = SimpleNamespace(rewrite_temperature=0.0, rewrite_num_predict=128, rewrite_think=False,
                                            rewrite_model=None, deterministic_generation=True, generation_seed=7)
        return service._rewrite_with_history(question, turns)

    histories = []
    for history in HISTORIES:
        turns = [ConversationTurn(question=q, answer=a) for q, a in history]
        kept = trim_history(turns)
        case = {"history": history, "question": "and then?", "kept": [[t.question, t.answer] for t in kept], "prompt": None}
        if kept:
            seen.clear()
            rewrite("anything", "and then?", kept)
            case["prompt"] = seen[0]
            assert seen[0].startswith(rewrite_prompt("", "")[:20]) and format_history_block(kept)
        histories.append(case)

    turns = [ConversationTurn(question="q", answer="a")]
    replies = [r for r, _ in REPLIES] + [ABSTENTION_PHRASE, ABSTENTION_PHRASE.upper()]
    questions = [q for _, q in REPLIES] + ["q", "q"]
    rewrites = [{"reply": r, "question": q, "used": rewrite(r, q, turns)} for r, q in zip(replies, questions)]

    out = {"intent": intent, "referents": refs, "history": histories, "rewrites": rewrites}
    Path(__file__).with_name("context_cases.json").write_text(json.dumps(out, indent=1) + "\n")


if __name__ == "__main__":
    main()
