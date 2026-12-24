"""Writes what Python's publication proof says about a fixed set of drafts; the Rust proof may be stricter, never looser.

    PYTHONPATH=agent/python/src python agent/daemon/tests/fixtures/query/export_support.py"""
import json
from dataclasses import dataclass
from pathlib import Path

from docket.intelligence.query.prose_support import prove_or_quote


@dataclass(frozen=True)
class Passage:
    text: str
    citation_label: str = "[policy.txt #c1]"
    chunk_id: str = "c1"
    heading: str | None = None


TAG = " [policy.txt #c1]"
SETS = {
    "Laptops may be borrowed for 14 days. Late returns cost 5 GBP per day.": [
        "Laptops may be borrowed for 14 days.", "A laptop may be borrowed for 14 days.", "Laptops must be borrowed for 14 days.",
        "Late returns cost 5 GBP per day.", "Late returns cost 5 GBP for each day.", "The late returns cost per day is 5 GBP.",
        "Late returns cost 5 GBP per week.", "Returns cost 5 GBP.", "Late returns cost 14 GBP per day.",
        "Borrowed laptops cost 5 GBP per day.", "Per day, late returns cost 5 GBP.", "Returns late cost 5 GBP per day.",
        "Late returns do not cost 5 GBP per day.", "Here is the policy:\nLate returns cost 5 GBP per day.",
        "Late returns cost 5 GBP per day, and staff may waive it.", "The fee is 5 GBP.",
    ],
    "Visitors are admitted on weekdays. However, contractors are not admitted on Fridays.": [
        "Visitors are admitted on weekdays.", "Contractors are admitted on Fridays.",
        "However, contractors are not admitted on Fridays.",
    ],
    "## 5.2 Notice Employees must give 30 days notice.": [
        "Employees must give 30 days notice.", "Employees give 30 days notice.", "Employees must give 60 days notice.",
    ],
    "# Laptops\n\nLoans are approved by Maria Lopez.": [
        "Maria Lopez approves laptop loans.", "Maria Lopez approves loans.", "Maria Lopez approves all loans.",
    ],
    "# Sales 2024\n\n| Month | Units sold | Revenue GBP |\n|---|---|---|\n| May | 10 | 1,200 |\n| June | 20 | 300 |": [
        "May units sold were 10.", "In May the revenue was 1,200 GBP.", "May revenue GBP was 1200.", "June units sold were 10.",
        "June units sold were 20 in 2024.", "May units sold were not 10.", "May revenue was 300.",
    ],
    "Sheet: Staff | Row: 2\nName: Asha Rao\nGrade: 5\nLeave days: 24": [
        "Asha Rao leave days: 24.", "The grade of Asha Rao is 5.", "Asha Rao has grade 24.",
    ],
}

cases = []
for text, claims in SETS.items():
    heading = "5.2 Notice" if "5.2 Notice" in text else ("Laptops" if "# Laptops" in text else None)
    for claim in claims:
        answer = claim + TAG
        proven = prove_or_quote(answer, [Passage(text, heading=heading)], None)
        cases.append({"text": text, "section": heading, "answer": answer, "published": proven is not None and not proven.limited})
out = Path(__file__).with_name("support_cases.json")
out.write_text(json.dumps(cases, indent=1) + "\n", encoding="utf-8")
print(len(cases), "cases;", sum(c["published"] for c in cases), "published by Python")
