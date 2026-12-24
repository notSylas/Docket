"""Writes cases.json: what `intelligence/query/signals.py` and `knowledge/retrieval/id_followup.py` say for these inputs.

    PYTHONPATH=scripts/alpha:agent/python/src python agent/intelligence/knowledge/tests/naming/generate.py
"""
import json, pathlib

from docket.intelligence.query.signals import EligibleFile, extract_signals, find_named_sources, may_name_a_file
from docket.knowledge.documents.reference_resolution import asks_document_metadata, front_chunks
from docket.knowledge.retrieval.id_followup import extract_identifiers

ELIGIBLE = ["team-budget.csv", "site_visit_notes.txt", "Loan Agreement v2.pdf", "Annual Report (draft).docx",
            "regions.txt", "budget.xlsx", "north-region-summary.txt", "north-region-summary-2024.txt"]
INELIGIBLE = ["old-pricing-sheet.csv", "retired-notes.txt"]
QUESTIONS = [
    "What is the total in team-budget.csv?",
    "What is the total in the team budget file?",
    "What is the total in the file team budget?",
    "What does 'site visit notes' say about access?",
    "Compare team-budget.csv with site_visit_notes.txt.",
    "What is the term in the Loan Agreement v2.pdf?",
    "Summarise Annual Report (draft).docx",
    "What is the revenue in regions.txt?",
    "What is in budget.xlsx?",
    "What is our team budget?",
    "Compare north region summary 2024 file and the loan agreement v2 document",
    "What changed in north-region-summary-2024.txt?",
    "What does old-pricing-sheet.csv say?",
    "Compare team-budget.csv with old-pricing-sheet.csv",
    'What is the fee in "missing-fee-schedule.pdf"?',
    "Compare team-budget.csv with Kestrel-2023.pdf",
    'What does the note "see the clause.pdf" mean in team-budget.csv?',
    "How long may laptops be borrowed?",
]
IDENTIFIERS = [
    "What do Clause 4.1 and clauses 7 require under Section 12 for AB-204?",
    "Is SR-9 the same as sr-9 or SR-9?",
    "No identifiers here, only 2024 and Q3.",
]
METADATA = [
    "Who wrote the loan agreement?", "What is the title of the annual report?", "When was this paper published?",
    "What is the title of clause 4?", "What is the total in team-budget.csv?", "What is the framework called?",
]
OPENINGS = [
    [["a", "----"], ["b", "Page 1"], ["c", "Annual Report of the Kestrel Cooperative"], ["d", "Prepared in March by the board"],
     ["e", "More body text follows here"]],
    [["a", "word " * 70], ["b", "second passage with enough words"]],
]


def names(question):
    files = [EligibleFile(name=n, version_id=n) for n in ELIGIBLE]
    signals = extract_signals(question, files)
    found = find_named_sources(question, ELIGIBLE, INELIGIBLE) if may_name_a_file(question) else None
    return {
        "question": question,
        "single": signals.scope_files[0].lower() if signals.scope_files else None,
        "available": list(found.available) if found else [],
        "unavailable": list(found.unavailable) if found else [],
        "unknown": list(found.unknown) if found else [],
    }


out = {
    "eligible": ELIGIBLE, "ineligible": INELIGIBLE, "names": [names(q) for q in QUESTIONS],
    "identifiers": [[q, extract_identifiers(q)] for q in IDENTIFIERS],
    "metadata": [[q, asks_document_metadata(q)] for q in METADATA],
    "front": [[o, front_chunks(o, 2)] for o in OPENINGS],
}
pathlib.Path(__file__).with_name("cases.json").write_text(json.dumps(out, indent=1) + "\n")
