"""What may go into an outgoing search query. Built from the current request only; never from documents or answers."""
import re

from .router import mentions_document, strip_wake


class Refused(Exception):
    pass


def search_query(text: str, document_names=(), follows: str = "", fragment: str = "") -> str:
    q = f"{follows} {fragment}".strip() if follows else strip_wake(text)
    q = re.sub(r"^(?:(?:can|could|would) you\s+|please\s+)*(?:search|look up|google|browse|find)\s+(?:(?:on )?the web|online|the internet)?"
               r"\s*(?:for|about)?\s*", "", q, flags=re.I)
    q = re.sub(r"\s+(?:on the web|online|on the internet)\b|\bplease\b", "", q, flags=re.I).strip(" ?.!,")
    if re.search(r"\b(my|our|mine|ours)\b", q, re.I):
        raise Refused("it refers to your own things")
    if mentions_document(q, document_names):
        raise Refused("it names one of your documents")
    if re.search(r"[\w.+-]+@[\w-]+\.\w+|\d[\d\s,-]{7,}\d|[A-Za-z0-9+/_-]{24,}|(?:^|\s)/(?:home|etc|var)/", q):
        raise Refused("it contains something that looks like an identifier, address or secret")
    if not re.search(r"\w", q) or len(q) > 200:
        raise Refused("there is no short public question in it")
    return q
