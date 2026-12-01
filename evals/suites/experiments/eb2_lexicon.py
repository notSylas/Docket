"""E-B2 deterministic question-side clause lexicon (arm C). No model. Frozen before the confirmation questions were written.

Clause names are the production tag names in kag_document_clauses. Order matters (first match wins). `detect()` first applies this
extended lexicon (formal AND colloquial forms), then falls back to production `kag.detect_clause_type`."""
from __future__ import annotations

import re


def _c(p: str) -> re.Pattern[str]:
    return re.compile(p, re.I)


EXTENDED: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("audit_rights", _c(r"\baudit|\b(?:inspect|examin|check|review|look\s+(?:at|through)|see)\w*\b[^?]{0,40}\b(?:books|records|accounts|ledgers)\b|\bbooks\s+and\s+records\b|\bright\s+to\s+(?:inspect|examine)")),
    ("insurance", _c(r"\binsur|\bcoverage\s+(?:limit|amount)|\b(?:carry|maintain|keep)\b[^?]{0,30}\b(?:liability\s+)?polic(?:y|ies)\b|\bindemnity\s+cover")),
    ("exclusivity", _c(r"exclusiv|\bsole[-\s]+(?:supplier|source|vendor|provider|distributor)|\bonly\s+(?:supplier|source|vendor|distributor|provider)\b|\block(?:ed)?[-\s]?in\b|\bno\s+other\s+(?:supplier|vendor|distributor|provider)|\bbuy\s+only\s+from|\bsell\s+only\s+through|\btied\s+to\b")),
    ("non_compete", _c(r"\bnon-?compet|\bcompet(?:e|es|ing|ition|itor|itors|itive)\b|\brival\w*\b|\bbarred\s+from\s+(?:doing|working|operating|selling)|\b(?:work|do\s+business|operate)\s+(?:for|with)\s+(?:a\s+)?(?:competitor|rival)")),
    ("anti_assignment", _c(r"\bassign|\bhand\s+(?:over\s+)?(?:its|their|his|her|the)?\s*(?:rights|obligations|contract|agreement)|\b(?:transfer|pass\s+on|sign\s+over|delegate|subcontract)\w*\b[^?]{0,40}\b(?:rights|obligations|agreement|contract)\b|\bchange\s+of\s+control|\bnovat")),
    ("liability_cap", _c(r"(?:cap|caps|capped|limit\w*|ceiling)\b[^?]{0,40}\b(?:liabilit|damages)|\b(?:liabilit|damages)\w*\s+(?:cap|ceiling|limit)|maximum\s+(?:liabilit|damages)|\bin\s+no\s+event")),
    ("termination_for_convenience", _c(r"terminat\w*[^?]{0,80}(?:convenience|without\s+(?:cause|reason)|any\s+reason|no\s+reason|at\s+will)|(?:convenience|without\s+cause)[^?]{0,60}terminat|\b(?:want|wants|wanted|wish\w*)\s+out\b|\bwalk\s+away\b|\bcancel\w*[^?]{0,50}(?:without|any\s+reason|no\s+reason|notice)|\bnotice\b[^?]{0,40}\b(?:to\s+)?(?:quit|exit|end\s+early)")),
    ("renewal", _c(r"\brenew|\bkeeps?\s+going|\bcontinues?\s+(?:past|after|beyond)|\bextension|\bextend|\broll\w*\s+over|\bautomatic\w*\s+(?:continu|extend)|\bsuccessive\s+(?:term|period)")),
    ("expiration", _c(r"\bexpir|\brun\s+out|\bruns\s+out|\bend\s+date\b|\binitial\s+term|\bfirst\s+term|\bhow\s+long\s+(?:does|is|will)\b[^?]{0,40}\b(?:last|run|stay\s+in\s+force|in\s+force)|\bterm\s+of\s+the\s+(?:agreement|contract)")),
    ("governing_law", _c(r"governing\s+law|\bgovern(?:ed|s|ing)?\b|\bwhose\s+(?:laws?|courts?)|\bwhich\s+(?:state|country|jurisdiction|law)\w*(?:'s)?\s+(?:law|courts?)?|\bwhat\s+law\b|\blaws?\s+(?:of\s+which|apply|applies|that\s+apply)|\bjurisdiction|\bvenue\b|\bdisputes?\b[^?]{0,40}\b(?:law|court)")),
    ("effective_date", _c(r"effective\s+date|\btake\s+effect|\bbecome\s+effective|\bkick\w*\s+in|\bstart\s+(?:date|on|to\s+apply)|\bfrom\s+what\s+date")),
)


def detect(question: str) -> str | None:
    for name, rx in EXTENDED:
        if rx.search(question):
            return name
    try:
        from docket.services.documents import kag

        c = kag.detect_clause_type(question)
        return c.name if c else None
    except Exception:  # noqa: BLE001
        return None
