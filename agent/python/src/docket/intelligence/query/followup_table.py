"""Bounded conversational references from prior USER requests, never assistant figures.
Only a one-period substitution in an analytical request is supported.
The expanded request still passes normal source, ambiguity and execution checks.
"""
import re
from docket.intelligence.tables import periods

_FILE = re.compile(r'[^\s"\'<>]+\.(?:csv|tsv|xlsx|xlsm)\b', re.I)
_PERIOD = re.compile(rf'(?<![a-z])({periods._MONTH})\.?(?:\s+((?:19|20)\d{{2}}))?(?![a-z])', re.I)
_SHORT = re.compile(rf'\s*(?:(?:and|what about|how about|what of)\s+)?({periods._MONTH})\.?(?:\s+((?:19|20)\d{{2}}))?\s*[?.!]*\s*', re.I)
_REFERENCE = re.compile(r'\b(that|those|it|them|same|instead|previous|above)\b|^\s*(and\b|what about\b|how about\b)', re.I)
_EXPLANATION = re.compile(r'\b(?:why|explain|summari[sz]e|describe|interpret|meaning|reason)\b|\bwhat does\b.+\bmean\b|\bwhat (?:are|is) (?:the )?(?:available )?(?:columns|contents)\b', re.I)
_EXPLICIT_CALC = re.compile(r'\b(?:sum of|average of|difference between|ratio of|percent(?:age)? (?:change|of)|calculate|compute|add\b.+\b(?:to|and)|compare that)\b', re.I)

# Plain arithmetic wording that _EXPLICIT_CALC does not name. It counts only with a tabular source or
# two periods to operate on, and never for explanatory wording, so ordinary prose stays conversational.
_ARITHMETIC = re.compile(
    r'\bhow much (?:more|less|higher|lower|larger|smaller|greater|bigger)\b.+\bthan\b|\bsubtract\b|\bminus\b|\bplus\b'
    r'|\bcombined\b|\baltogether\b|\badded together\b|\btotal\b.+\b(?:and|plus)\b', re.I)

def temporal_periods(question):
    """Month mentions in temporal positions, independent of capitalization.

    File names, modal 'may', and verbs such as 'march forward' are not periods.
    This is an intent signal only; the engine still binds the source period.
    """
    text = _FILE.sub(lambda m: ' ' * len(m[0]), question)
    return [m for m in _PERIOD.finditer(text) if m[2] or re.search(
        r'\b(?:in|for|of|during|from|to|between|and|about|was|were|is|report|compare|difference)\s+$', text[:m.start()], re.I)]

def _month_mentions(question):
    # Operands of an arithmetic request: a lower-case "may" is the verb, not the month.
    return sum(1 for m in _PERIOD.finditer(_FILE.sub(' ', question)) if m[1].casefold() != 'may' or m[1][0].isupper())

def analytical_request(question):
    named_file = bool(_FILE.search(question))
    question = _FILE.sub(' ', question)  # file identifiers are not analytical intent
    if (_ARITHMETIC.search(question) and not _EXPLANATION.search(question)
            and (named_file or _month_mentions(question) >= 2)):
        return True
    # A stored headcount, policy total or dated fact is not an instruction to
    # calculate. Ordinary lookup routing remains the existing router's job.
    return bool(_EXPLICIT_CALC.search(question) or
                (re.search(r'\bcompare\b', question, re.I) and
                 periods.scenarios_asked(question) >= {'actual', 'budget'}))

def lookup_context(question):
    # Only the bounded period substitution needs a prior scalar-style request.
    # Its operands will still be read and validated against current evidence.
    return bool(re.match(r'\s*what\s+(?:was|is|were|are)\b', question, re.I) and
                temporal_periods(question) and not _EXPLANATION.search(question))

def analytical_followup(question, history):
    if analytical_request(question):
        return True
    if history and _SHORT.fullmatch(question):
        context = resolve(history[-1].question, history[:-1])
        return context is not None and (analytical_request(context) or lookup_context(context))
    return False

def resolve(question, history):
    if not history:
        return question
    short = _SHORT.fullmatch(question)
    if short:
        context = None
        for turn in history:
            prior = resolve(turn.question, [] if context is None else [_Request(context)])
            if prior is None:
                return None  # do not skip an unresolved intervening request and reuse stale intent
            context = prior
        if (context is None or not (analytical_request(context) or lookup_context(context)) or
                len(_FILE.findall(context)) > 1 or len(temporal_periods(context)) != 1):
            return None
        replacement = short[1] + (' ' + short[2] if short[2] else '')
        old = temporal_periods(context)[0]
        if not short[2] and old[2]:
            replacement += ' ' + old[2]
        return context[:old.start()] + replacement + context[old.end():]
    if _REFERENCE.search(question):
        return None  # the caller may reconstruct a bounded scalar reference from original evidence
    return question

class _Request:
    def __init__(self, question):
        self.question = question
