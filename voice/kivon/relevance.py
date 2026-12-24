"""One rule for every place that uses conversation context: context may complete what the user said, never replace it.

`content` is what a sentence is actually about, once politeness, filler and words that only point back are set aside.
`keeps` accepts a context-built request only when all of that survived into it. `only_answers` accepts "yes" to an offer only
when the sentence is nothing but an answer. Neither looks for particular sentences, so a new topic falls through to the
engine as spoken whatever it is about.
"""
import re

FILLER = set("""a an the and or but so of in on at to for from with about within between into over under than then
what which who whom whose when where why how is are was were be been am do does did done can could would should will shall may might
i you he she it we they me him her us them my your his its our their this that these those there here one ones
okay ok yes no yeah yep sure well now also just actually really please right alright hey hi um uh oh hmm
tell show give say know see look let lets let's get got want like need make made take some any all each every both same other another
everyone everybody anyone anybody
have has had having
if not only very much many more most less few again still yet far up out off as by also too""".split())
# Words that ask for an operation on what was already being discussed; they add no new subject.
FOLLOWUP = set("""difference differ gap compare compared comparison versus vs higher lower bigger smaller larger greater
increase increased decrease decreased grew grow growth grown rose rise fell fall drop dropped change changed percent percentage
rate fast instead two three month months year years period periods value values figure figures number numbers amount amounts
first second third last previous earlier former latter back go return switch come continue explain mean means apply applies
applicable exception exceptions exclusion happens happen case cases plain simple simply language words detail more""".split())
SYNONYMS = {"expense": "cost", "spending": "cost", "spend": "cost", "expenditure": "cost", "outgoing": "cost", "overhead": "cost",
            "income": "revenue", "taking": "revenue", "turnover": "revenue", "sale": "revenue"}
AFFIRM = set("""yes yeah yep yup sure ok okay please go ahead do it that this one the option let lets let's why not sounds good great
would be fine right alright thanks then start with first second third last and both""".split())


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower().replace("’", "'"))


def stem(w: str) -> str:
    w = w.removesuffix("'s")
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


def same(a: str, b: str) -> bool:
    a, b = stem(a), stem(b)
    a, b = SYNONYMS.get(a, a), SYNONYMS.get(b, b)
    return a == b or (min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a)))


def content(text: str) -> list[str]:
    """The words that say what a sentence is about."""
    return [w for w in words(text) if w not in FILLER and stem(w) not in FILLER]


def lost(said: str, request: str) -> list[str]:
    """What the user asked about that a rewritten request no longer mentions."""
    have = words(request)
    return [w for w in content(said) if stem(w) not in FOLLOWUP and w not in FOLLOWUP and not any(same(w, h) for h in have)]


def keeps(said: str, request: str) -> bool:
    return not lost(said, request)


def only_answers(said: str, options: list[str] = ()) -> bool:
    """True when the whole sentence is an answer to an offer: an assent, an ordinal or the words of one option."""
    allowed = list(options)
    return all(w in AFFIRM or w in FILLER or any(same(w, o) for o in allowed) for w in words(said))


DEPENDENT = re.compile(r"\b(it|its|they|them|their|that|those|this|these|he|she|his|her|both|same|other|also|instead|previous|earlier|former|latter|there)\b|"
                       r"^\s*(and|but|so what|then|what about|how about|why)\b", re.I)


def depends_on_context(said: str) -> bool:
    """Whether a sentence cannot be understood without what came before it."""
    return bool(DEPENDENT.search(said)) or len(content(said)) == 0 or len(words(said)) <= 3
