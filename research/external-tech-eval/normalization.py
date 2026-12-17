"""Research-only Recognizers adapter: proposals cannot invent source dates.
Compatibility shim is process-local; installed packages are unmodified.
"""
import re
from datetime import datetime
import emoji
if not hasattr(emoji, 'UNICODE_EMOJI'):
    emoji.UNICODE_EMOJI = set(emoji.EMOJI_DATA)
from recognizers_date_time import recognize_datetime
from recognizers_text import Culture
from docket.services.tables import periods

REFERENCE = datetime(2000, 1, 1)

def raw(text, reference=REFERENCE):
    return [dict(text=x.text,start=x.start,end=x.end,resolution=x.resolution) for x in recognize_datetime(text, Culture.English, reference=reference)]

def canonical(text):
    # Numeric slash dates are locale ambiguous; relative dates/FY need source context.
    if re.search(r'\d/\d|\bfy\b|\bfy\d|last|next|yesterday|today|tomorrow', text, re.I):
        return None
    proposals = raw(text)
    keys=set()
    for p in proposals:
        for v in p['resolution'].get('values',[]):
            t=v.get('timex','')
            # Never use resolved start/value year for XXXX. A month without a year stays unknown.
            if re.fullmatch(r'(?:\d{4}|XXXX)-\d{2}(?:-\d{2})?', t):
                year=t[:4]
                if year!='XXXX' and year not in text:
                    continue
                keys.add(t)
    return next(iter(keys)) if len(keys)==1 else None

def hybrid_grounded(label, question):
    # This standalone adapter has no source-backed inherited year. Do not let
    # the legacy month-label helper authorize a year it cannot establish.
    if periods.asked_years(question) and not re.search(r'\b(?:19|20)\d{2}\b', label):
        return False
    if periods.row_label_grounded(label, question):
        return True
    a,b=canonical(label),canonical(question)
    return bool(a and b and a==b)
