"""Opt-in Recognizers adapter: proposals cannot invent source dates.
Compatibility shim is process-local; installed packages are unmodified.
"""
import re
from datetime import datetime
from decimal import localcontext
from functools import lru_cache

@lru_cache(maxsize=1)
def _recognizer():
    import emoji
    if not hasattr(emoji, 'UNICODE_EMOJI'):
        emoji.UNICODE_EMOJI = set(emoji.EMOJI_DATA)
    # recognizers_number sets the thread's decimal precision to 15 when it is imported, which would make later table
    # arithmetic on large figures lose digits or be refused. The import runs in a context that is thrown away.
    with localcontext():
        from recognizers_date_time import recognize_datetime
        from recognizers_text import Culture
    return recognize_datetime, Culture.English

REFERENCE = datetime(2000, 1, 1)

def raw(text, reference=REFERENCE):
    recognize_datetime, culture = _recognizer()
    with localcontext():
        return [dict(text=x.text,start=x.start,end=x.end,resolution=x.resolution) for x in recognize_datetime(text, culture, reference=reference)]

def canonical(text, *, source=False):
    # Numeric slash dates are locale ambiguous; relative dates/FY need source context.
    if re.search(r'\d/\d|\bfy\b|\bfy\d|last|next|yesterday|today|tomorrow', text, re.I):
        return None
    # Do not run a temporal extractor over arbitrary quantities/entity labels.
    from docket.intelligence.tables.periods import _MONTH
    if not re.search(rf"(?<![a-z]){_MONTH}(?![a-z])|\b\d{{4}}-\d{{2}}(?:-\d{{2}})?\b", text, re.I):
        return None
    text = text.strip()
    proposals = raw(text)
    keys=set()
    for p in proposals:
        if source and (text[:p['start']] + text[p['end'] + 1:]).strip(' .'):
            continue  # a date word inside an entity label is not a date-valued cell
        for v in p['resolution'].get('values',[]):
            t=v.get('timex','')
            # Never use resolved start/value year for XXXX. A month without a year stays unknown.
            if re.fullmatch(r'(?:\d{4}|XXXX)-\d{2}(?:-\d{2})?', t):
                year=t[:4]
                if year!='XXXX' and year not in text:
                    continue
                keys.add(t)
    return next(iter(keys)) if len(keys)==1 else None

def equivalent(source: str, requested: str, *, both_labels: bool = False) -> bool:
    """Only exact source-backed date/TIMEX equivalence, never inferred defaults."""
    a, b = canonical(source, source=True), canonical(requested, source=both_labels)
    return bool(a and b and a == b)

def validate_source_year(question, record, table, values):
    """A normalizer never completes an unknown source year from the question."""
    requested = canonical(question)
    if not requested or requested.startswith('XXXX'):
        return
    from docket.intelligence.tables import periods
    from docket.intelligence.tables.errors import Refusal
    for value in values:
        stated = canonical(value, source=True)
        if stated and stated.startswith('XXXX'):
            years = periods.period_years(record, table, [value])
            if stated[4:] != requested[4:] or years != {requested[:4]}:
                raise Refusal('plan_mismatch', 'the requested year is not established for the selected source period')
        elif stated and stated != requested:
            raise Refusal('plan_mismatch', 'the selected source date differs from the requested period')
