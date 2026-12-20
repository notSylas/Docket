"""Deterministic speech-normalization layer (R&D prototype, isolated from production Docket).

Contract
--------
normalize(text) -> (spoken_text, ledger)

* The verified ANSWER TEXT is never modified. Only a derived *spoken rendering* is produced.
* Every critical token (number, currency, percentage, date, unit) that is rewritten is recorded in
  `ledger` as (kind, source_span, spoken, value), where `value` is the canonical value.
* verify(text, spoken, ledger) re-parses the spoken words back to values and checks they equal the
  values parsed from the source. Any mismatch => the caller must NOT speak (fall back to text only).
* Anything the layer cannot parse unambiguously is left to the ledger as 'unparsed' and verify()
  fails closed (returns issues) instead of guessing.

Number system: Indian grouping (lakh / crore) is used when the source writes Indian grouping
(1,00,000) or uses an Indian currency marker (Rs, INR, rupee sign) with a value >= 100000;
otherwise international (thousand / million / billion).  Both are lossless and reversible.
"""
from __future__ import annotations
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
        "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]
ORD_ONES = {1: "first", 2: "second", 3: "third", 5: "fifth", 8: "eighth", 9: "ninth", 12: "twelfth"}
UNITS = {  # symbol -> (singular, plural)
    "km": ("kilometre", "kilometres"), "kg": ("kilogram", "kilograms"), "mg": ("milligram", "milligrams"),
    "ms": ("millisecond", "milliseconds"), "GB": ("gigabyte", "gigabytes"), "MB": ("megabyte", "megabytes"),
    "KB": ("kilobyte", "kilobytes"), "TB": ("terabyte", "terabytes"), "GHz": ("gigahertz", "gigahertz"),
    "MHz": ("megahertz", "megahertz"), "kW": ("kilowatt", "kilowatts"), "°C": ("degree Celsius", "degrees Celsius"),
    "m": ("metre", "metres"), "g": ("gram", "grams"), "s": ("second", "seconds"), "L": ("litre", "litres"),
}
# Technical vocabulary -> pronunciation respelling that every engine reads the same way.
# Applied only on whole-token matches, never inside numbers.
TECH = {
    "GST": "G S T", "GSTIN": "G S T I N", "PAN": "P A N", "TDS": "T D S", "PDF": "P D F", "OCR": "O C R",
    "API": "A P I", "CPU": "C P U", "GPU": "G P U", "RAM": "ram", "SQL": "S Q L", "JSON": "jay-son",
    "CSV": "C S V", "XLSX": "X L S X", "IMAP": "I-map", "LLM": "L L M", "RAG": "R A G", "STT": "S T T",
    "TTS": "T T S", "Docket": "Docket", "Qwen3": "Qwen three", "ROCm": "rock-em", "ONNX": "onyx",
    "SHA-256": "S H A two fifty-six", "EBITDA": "ee-bit-dah", "FY": "financial year", "Q1": "Q one",
    "Q2": "Q two", "Q3": "Q three", "Q4": "Q four", "H1": "first half", "H2": "second half", "vs": "versus", "e.g.": "for example", "i.e.": "that is",
    "etc.": "et cetera", "No.": "number", "Pvt.": "private", "Ltd.": "limited",
}

_num_re = r"\d{1,3}(?:,\d{2,3})*(?:\.\d+)?|\d+(?:\.\d+)?"


def _two(n: int) -> str:
    if n < 20:
        return ONES[n]
    t, o = divmod(n, 10)
    return TENS[t] + ("-" + ONES[o] if o else "")


def _three(n: int) -> str:
    h, r = divmod(n, 100)
    parts = []
    if h:
        parts.append(ONES[h] + " hundred")
    if r:
        parts.append(("and " if h and False else "") + _two(r))
    return " ".join(parts)


def int_to_words(n: int, indian: bool = False) -> str:
    if n < 0:
        return "minus " + int_to_words(-n, indian)
    if n == 0:
        return "zero"
    parts = []
    if indian:
        scales = [(10**7, "crore"), (10**5, "lakh"), (10**3, "thousand")]
        for v, name in scales:
            q, n = divmod(n, v)
            if q:
                parts.append(int_to_words(q, True) + " " + name)
        if n:
            parts.append(_three(n))
    else:
        scales = [(10**12, "trillion"), (10**9, "billion"), (10**6, "million"), (10**3, "thousand")]
        for v, name in scales:
            q, n = divmod(n, v)
            if q:
                parts.append(int_to_words(q, False) + " " + name)
        if n:
            parts.append(_three(n))
    return " ".join(parts)


def digits_to_words(s: str) -> str:
    return " ".join(ONES[int(c)] for c in s)


def decimal_to_words(d: Decimal, indian: bool = False) -> str:
    sign = "minus " if d < 0 else ""
    d = abs(d)
    ip, _, fp = format(d, "f").partition(".")
    out = int_to_words(int(ip), indian)
    if fp:
        out += " point " + digits_to_words(fp)
    return sign + out


def ordinal(n: int) -> str:
    if n in ORD_ONES:
        return ORD_ONES[n]
    w = int_to_words(n)
    if n % 10 == 0 and n < 100:
        return w[:-1] + "ieth"
    if 20 < n < 100 and n % 10:
        t, o = divmod(n, 10)
        return TENS[t] + "-" + (ORD_ONES.get(o) or ONES[o] + "th")
    return w + "th"


@dataclass
class Item:
    kind: str
    source: str
    spoken: str
    value: str  # canonical, machine-comparable


def _parse_num(tok: str) -> Decimal:
    return Decimal(tok.replace(",", ""))


def _is_indian_grouped(tok: str) -> bool:
    return bool(re.fullmatch(r"\d{1,2}(?:,\d{2})+,\d{3}(?:\.\d+)?|\d{1,2},\d{2},\d{3}", tok))


def normalize(text: str) -> tuple[str, list[Item]]:
    ledger: list[Item] = []
    s = text

    def put(kind, src, spoken, value):
        ledger.append(Item(kind, src, spoken, value))
        return spoken

    s = s.replace("\u2212", "-")
    # Spellings that only need rewriting into a form handled below; no figure changes.
    s = s.replace("½", "half").replace("US$", "$")
    s = re.sub(r"(?<=\d)\s?/\s?(?=(?:unit|item|month|day|year|hour|week|kg|litre|person|piece)s?\b)", " per ", s)
    s = re.sub(r"(?<![\w.])\+(?=\d)", "plus ", s)
    # "7.50 USD" / "7.50 dollars" is money: say it as money ("seven dollars and fifty cents"), not digit by digit.
    s = re.sub(r"(?<![\w.,$₹€-])(\d{1,3}(?:,\d{2,3})*\.\d{2}|\d+\.\d{2})\s?(?:(USD|dollars)|(INR|rupees)|(EUR|euros))\b",
               lambda m: ("$" if m[2] else "₹" if m[3] else "€") + m[1], s)
    # 0. Document/file names: digits are read one by one so no figure is re-interpreted
    def fname(m):
        spoken = re.sub(r"\d", lambda d: " " + ONES[int(d[0])] + " ", m[1]).replace("_", " ").replace("-", " ")
        spoken = f"{' '.join(spoken.split())} dot {' '.join(m[2].upper())}"
        return put("filename", m[0], spoken, f"file:{m[0]}")
    s = re.sub(r"(?<![\w.])([\w][\w-]*)\.(pdf|docx|xlsx|csv|txt|md|pptx)\b", fname, s, flags=re.I)

    # 0b. Clock times
    def clock(m):
        h, mi = int(m[1]), int(m[2])
        mins = "o'clock" if mi == 0 else ("oh " + ONES[mi] if mi < 10 else _two(mi))
        ap = (" " + " ".join(m[3].replace(".", "").upper())) if m[3] else ""
        return put("time", m[0], f"{int_to_words(h)} {mins}{ap}", f"time:{h:02d}:{mi:02d}")
    s = re.sub(r"(?<![\w:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])(?:\s?([ap]\.?m\.?))?", clock, s, flags=re.I)
    # "3.30 pm" is a time only because am/pm follows; without it the same digits stay a decimal.
    s = re.sub(r"(?<![\w.:,])(1[0-2]|0?[1-9])\.([0-5]\d)\s?([ap]\.m\.|[ap]m\b)", clock, s, flags=re.I)

    # 0c. "9am", "5 pm"
    def hour(m):
        return put("time", m[0], f"{int_to_words(int(m[1]))} {' '.join(m[2].replace('.', '').upper())}", f"hour:{m[1]}{m[2][0].lower()}")
    s = re.sub(r"(?<![\w.:,])(1[0-2]|[1-9])\s?([ap]\.m\.|[ap]m\b)", hour, s, flags=re.I)
    s = re.sub(r"(?<=\bA M)\s?[-\u2013]\s?|(?<=\bP M)\s?[-\u2013]\s?", " to ", s)
    # 0d. Version numbers
    s = re.sub(r"(?<![\w.])[vV](\d+(?:\.\d+)+)(?![\w.]*\d)", lambda m: put(
        "version", m[0], "version " + " point ".join(int_to_words(int(x)) for x in m[1].split(".")), f"version:{m[1]}"), s)

    # 1. ISO / dd-mm-yyyy / "3 March 2026" / "March 3, 2026" / "3rd March 2026" dates
    def year_words(y: int) -> str:
        if 2000 <= y <= 2009:
            return "two thousand" + ("" if y == 2000 else " and " + ONES[y - 2000])
        if 2010 <= y <= 2099:
            return "twenty " + _two(y - 2000) if y - 2000 >= 10 else int_to_words(y)
        if 1900 <= y <= 1999:
            return "nineteen " + (_two(y - 1900) if y % 100 else "hundred")
        return int_to_words(y)

    def d_iso(m):
        y, mo, d = int(m[1]), int(m[2]), int(m[3])
        if not (1 <= mo <= 12 and 1 <= d <= 31):
            return m[0]
        return put("date", m[0], f"{MONTHS[mo-1]} {ordinal(d)}, {year_words(y)}", f"{y:04d}-{mo:02d}-{d:02d}")
    s = re.sub(r"\b(\d{4})-(\d{2})-(\d{2})\b", d_iso, s)

    def d_dmy(m):  # dd/mm/yyyy interpreted day-first (Indian convention); ambiguous -> flag
        d, mo, y = int(m[1]), int(m[2]), int(m[3])
        if not (1 <= mo <= 12 and 1 <= d <= 31):
            return m[0]
        sp = f"{ordinal(d)} {MONTHS[mo-1]}, {year_words(y)}"
        it = put("date", m[0], sp, f"{y:04d}-{mo:02d}-{d:02d}")
        if d <= 12:  # ambiguous between dd/mm and mm/dd: record, verify() will warn
            ledger[-1].kind = "date_ambiguous"
        return it
    s = re.sub(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", d_dmy, s)

    mon = "|".join(MONTHS)
    # "Mar 3rd" / "3rd Mar" / "3 March" without a year: expand the month and say the day as an ordinal.
    short = {m[:3]: m for m in MONTHS} | {"Sept": "September"}
    abbr = "|".join(sorted(short, key=len, reverse=True))
    s = re.sub(rf"\b({abbr})\.?(?=\s\d{{1,2}}(?:st|nd|rd|th)?\b)|(?<=\d )({abbr})\b\.?|(?<=(?:st|nd|rd|th) )({abbr})\b\.?",
               lambda m: short[m[1] or m[2] or m[3]], s)

    def day_month(m):
        d, mo = int(m[1] or m[4]), (m[2] or m[3])
        if not 1 <= d <= 31:
            return m[0]
        spoken = f"{ordinal(d)} of {mo}" if m[1] else f"{mo} {ordinal(d)}"
        return put("date", m[0], spoken, f"day:{MONTHS.index(mo)+1:02d}-{d:02d}")
    s = re.sub(rf"(?<![\w.,/-])(\d{{1,2}})(?:st|nd|rd|th)?\s+({mon})\b(?!,?\s+\d{{4}})|\b({mon})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?![\w.,]*\d)(?!,?\s+\d{{4}})",
               day_month, s)

    def d_long1(m):  # 3rd March 2026 / 3 March 2026
        d, mo, y = int(m[1]), MONTHS.index(m[2].capitalize()) + 1, int(m[3])
        return put("date", m[0], f"{ordinal(d)} {MONTHS[mo-1]}, {year_words(y)}", f"{y:04d}-{mo:02d}-{d:02d}")
    s = re.sub(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({mon})\s+(\d{{4}})\b", d_long1, s, flags=re.I)

    def d_long2(m):  # March 3, 2026 / March 3rd, 2026
        mo, d, y = MONTHS.index(m[1].capitalize()) + 1, int(m[2]), int(m[3])
        return put("date", m[0], f"{MONTHS[mo-1]} {ordinal(d)}, {year_words(y)}", f"{y:04d}-{mo:02d}-{d:02d}")
    s = re.sub(rf"\b({mon})\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", d_long2, s, flags=re.I)

    # 1b. Financial years: FY2026 / FY26 / FY2025-26
    def fy(m):
        a = m[1]; y = int(a if len(a) == 4 else "20" + a)
        lead = m[0][:m.start(1) - m.start()].strip()  # keep the source's own wording when it was spelled out
        sp = ("financial year" if lead == "FY" else lead) + " " + year_words(y)
        if m[2]:
            b = m[2]; y2 = int(b if len(b) == 4 else a[:2] + b if len(a) == 4 else "20" + b)
            sp += " to " + year_words(y2)
        return put("fy", m[0], sp, f"fy:{y}")
    s = re.sub(r"\b(?:FY\s?|(?:[Ff]inancial|[Ff]iscal) [Yy]ear\s+)(\d{4}|\d{2})(?:\s?[-–/]\s?(\d{4}|\d{2}))?\b", fy, s)

    # 1b2. Decades: "1950s" -> "nineteen fifties" (general explanations are full of them)
    def decade(m):
        sp = year_words(int(m[1]))
        sp = sp[:-1] + "ies" if sp.endswith("y") else sp + "s"
        return put("date", m[0], sp, f"decade:{m[1]}")
    s = re.sub(r"(?<![\w.,$₹€-])((?:1[5-9]|20)\d0)(?:'|’)?s\b", decade, s)

    # 1c. Ranges before a unit or percent sign: "10-12%" -> "10 to 12%"
    s = re.sub(rf"(?<![\w.,-])({_num_re})\s?[-\u2013]\s?({_num_re})(?=\s?(?:%|percent\b|lakhs?\b|crores?\b|days\b|months\b|years\b))",
               r"\1 to \2", s)

    # 2. Currency (Rs. / Rs / INR / ₹ / $ / USD / €), optional lakh/crore/million suffix
    cur = {"₹": "rupees", "rs.": "rupees", "rs": "rupees", "inr": "rupees", "$": "dollars", "usd": "dollars",
           "€": "euros", "eur": "euros"}
    cur_re = (rf"(?P<neg1>(?<![\w.])-)?(?<![A-Za-z])(₹|Rs\.?|INR|\$|USD|€|EUR)\s?(?P<neg2>-)?({_num_re})"
              rf"(?:\s?(lakhs|lakh|crores|crore|million|billion|thousand|k|L|Cr)\b)?")

    def c(m):
        sym, tok, suf = m[2], m[4], (m[5] or "")
        if suf.lower() in ("lakhs", "crores"):
            suf = suf[:-1]
        sign = -1 if (m["neg1"] or m["neg2"]) else 1
        name = cur[sym.lower()]
        val = _parse_num(tok)
        mult = {"lakh": 10**5, "l": 10**5, "crore": 10**7, "cr": 10**7, "million": 10**6, "billion": 10**9,
                "thousand": 10**3, "k": 10**3, "": 1}[suf.lower()]
        indian = name == "rupees" and (_is_indian_grouped(tok) or suf.lower() in ("lakh", "l", "crore", "cr")
                                       or val * mult >= 100000)
        if suf:
            spoken = f"{decimal_to_words(val, indian)} {({'l':'lakh','cr':'crore','k':'thousand'}.get(suf.lower(), suf.lower()))} {name}"
        else:
            tot = val
            if tot == tot.to_integral_value():
                spoken = f"{int_to_words(int(tot), indian)} {name}"
            else:  # paise / cents
                ip, fp = format(tot, "f").split(".")
                minor = {"rupees": "paise", "dollars": "cents", "euros": "cents"}[name]
                spoken = f"{int_to_words(int(ip), indian)} {name} and {int_to_words(int((fp+'0')[:2]))} {minor}"
                if len(fp) > 2:  # cannot express exactly -> keep exact digits
                    spoken = f"{decimal_to_words(tot, indian)} {name}"
        if sign < 0:
            spoken = "minus " + spoken
        return put("currency", m[0], spoken, f"{name}:{sign * val * mult}")
    s = re.sub(cur_re, c, s, flags=re.I)

    # 3. Percentages
    def p(m):
        v = _parse_num(m[1].lstrip("-")) * (-1 if m[1].startswith("-") else 1)
        return put("percent", m[0], decimal_to_words(v) + " percent", f"percent:{v}")
    s = re.sub(rf"((?:(?<![\w.])-)?(?:{_num_re}))\s?%", p, s)

    # 4. Units  (number + unit token)
    def u(m):
        v = _parse_num(m[1].lstrip("-")) * (-1 if m[1].startswith("-") else 1); unit = m[2]
        sing, plur = UNITS[unit]
        return put("unit", m[0], decimal_to_words(v) + " " + (sing if v == 1 else plur), f"{unit}:{v}")
    s = re.sub(rf"((?:(?<![\w.])-)?(?:{_num_re}))\s?(°C|GHz|MHz|GB|MB|KB|TB|kW|km|kg|mg|ms)\b", u, s)

    # 4b. Ordinals outside dates: "due by the 5th".
    s = re.sub(r"(?<![\w.,$₹€-])(\d{1,3})(st|nd|rd|th)\b", lambda m: put("ordinal", m[0], ordinal(int(m[1])), f"ordinal:{int(m[1])}"), s)

    # 5. Remaining bare numbers (not part of identifiers like SHA-256 / Q1 / file names)
    def n(m):
        tok = m[0]
        before = s[max(0, m.start() - 1):m.start()]
        v = _parse_num(tok.lstrip("-")) * (-1 if tok.startswith("-") else 1)
        indian = _is_indian_grouped(tok)
        if re.fullmatch(r"\d+", tok) and len(tok) > 1 and tok.startswith("0"):
            return put("digits", tok, digits_to_words(tok), f"digits:{tok}")  # IDs, codes
        return put("number", tok, decimal_to_words(v, indian), f"num:{v}")
    # protect tokens glued to letters (Q1, SHA-256, B12, x86): leave those to TECH / ledger as-is
    s = re.sub(rf"(?<![\w-])-?(?:{_num_re})(?![\w])", n, s)

    # 6. Technical vocabulary / abbreviations (word-boundary, case-sensitive)
    for k in sorted(TECH, key=len, reverse=True):
        s = re.sub(rf"(?<![\w]){re.escape(k)}(?![\w])", lambda m, k=k: TECH[k], s)
    s = re.sub(r"\s+", " ", s).strip()
    return s, ledger


# ---------------------------------------------------------------- verifier
_W2N = {w: i for i, w in enumerate(ONES)}
_W2N.update({t: i * 10 for i, t in enumerate(TENS) if t})
_SCALE = {"hundred": 100, "thousand": 10**3, "lakh": 10**5, "million": 10**6, "crore": 10**7, "billion": 10**9,
          "trillion": 10**12}


def words_to_number(words: str) -> Decimal | None:
    """Inverse of decimal_to_words (for verification). Returns None if not parseable.
    Supports Indian and international scales, 'point' decimals, and a trailing scale word after a decimal
    ('two point five crore')."""
    toks = [t for t in re.split(r"[\s-]+", words.strip().lower()) if t]
    neg = False
    if toks and toks[0] == "minus":
        neg, toks = True, toks[1:]

    def whole(ts):
        groups, cur = [], 0  # (scale, value); a scale also multiplies any earlier group no larger than itself
        for t in ts:
            if t == "and":
                continue
            if t in _W2N:
                cur += _W2N[t]
            elif t == "hundred":
                cur = (cur or 1) * 100
            elif t in _SCALE:
                k = _SCALE[t]
                inner = cur + sum(v for g, v in groups if g <= k)  # "four thousand ... twenty-five thousand"
                groups = [(g, v) for g, v in groups if g > k] + [(k, (inner or 1) * k)]
                cur = 0
            else:
                return None
        return sum(v for _, v in groups) + cur

    if "point" in toks:
        i = toks.index("point"); ip, rest = toks[:i], toks[i + 1:]
        j = 0
        while j < len(rest) and rest[j] in ONES[:10]:
            j += 1
        frac, tail = rest[:j], rest[j:]
        iv = whole(ip)
        if iv is None or not frac:
            return None
        v = Decimal(f"{iv}." + "".join(str(ONES.index(t)) for t in frac))
        if tail:
            if any(t not in _SCALE or t == "hundred" for t in tail):
                return None
            for t in tail:
                v *= _SCALE[t]
    else:
        iv = whole(toks)
        if iv is None:
            return None
        v = Decimal(iv)
    return -v if neg else v


def verify(source: str, spoken: str, ledger: list[Item]) -> list[str]:
    """Return a list of problems. Empty list => the spoken text is faithful for every critical token."""
    issues: list[str] = []
    # (a) every digit-bearing token in the source must be accounted for in the ledger or be an identifier we keep
    covered = " ".join(i.source for i in ledger)
    # digits that are part of a known technical identifier (e.g. Qwen3, Q1, SHA-256) are spoken by the vocabulary table
    for k in TECH:
        if re.search(r"\d", k) and re.search(rf"(?<![\w]){re.escape(k)}(?![\w])", source):
            covered += " " + k
    for m in re.finditer(r"\d[\d,\.]*", source):
        if m[0].strip(",.") not in covered:
            issues.append(f"uncovered numeric token: {m[0]!r}")
    # (b) spoken text may not contain digits at all (engines mis-read them differently)
    if re.search(r"\d", spoken):
        issues.append("digits remain in spoken text")
    # (c) each ledger item must round-trip (numbers/currency/percent/unit only)
    for it in ledger:
        if it.kind in ("number", "percent", "unit", "currency"):
            core = it.spoken
            for strip in (" percent", " rupees", " dollars", " euros"):
                core = core.replace(strip + " and ", " and ").replace(strip, "") if " paise" in core or " cents" in core else core.replace(strip, "")
            for u in ("kilometre", "kilogram", "milligram", "millisecond", "gigabyte", "megabyte", "kilobyte",
                      "terabyte", "gigahertz", "megahertz", "kilowatt", "degree Celsius", "metre", "gram",
                      "second", "litre"):
                core = re.sub(rf"\s+{u}s?\b", "", core)
            core = re.sub(r"\s+degrees Celsius\b", "", core)
            # scale suffixes written separately in the source (e.g. 'Rs 2.5 crore') are spoken as words too
            val = it.value.split(":", 1)[-1]
            negative = core.startswith("minus ")
            if it.kind == "currency" and negative:
                core, val = core[6:], str(-Decimal(val))
            if it.kind == "currency" and (" paise" in core or " cents" in core):
                ip, tail = core.split(" and ", 1)
                ipv = words_to_number(ip)
                minor = words_to_number(re.sub(r"\s+(paise|cents).*", "", tail))
                got = None if ipv is None or minor is None else ipv + minor / 100
            else:
                got = words_to_number(core)
            if got is None:
                issues.append(f"unparseable spoken number for {it.source!r}: {it.spoken!r}")
            elif Decimal(str(got)) != Decimal(val):
                issues.append(f"round-trip mismatch for {it.source!r}: spoken={it.spoken!r} -> {got}, expected {val}")
        if it.kind == "date_ambiguous":
            issues.append(f"ambiguous date read day-first: {it.source!r}")
    # (d) negations must survive one-for-one
    before, after = len(_NEG.findall(source)), len(_NEG.findall(spoken))
    if before != after:
        issues.append(f"negation count changed: {before} -> {after}")
    # (e) "(1,200)" is accounting notation for a negative amount in statements, but also a plain aside
    for m in re.finditer(r"\((?:₹|Rs\.?\s?|\$)?\s?\d{1,3}(?:,\d{2,3})+(?:\.\d+)?\)", source):
        issues.append(f"parenthesised amount may be negative: {m[0]!r}")
    return issues


_NEG = re.compile(r"\b(?:not|no|never|none|nothing|neither|nor|without|cannot|\w+n't)\b", re.I)


if __name__ == "__main__":
    import sys
    for line in sys.stdin:
        sp, led = normalize(line.rstrip("\n"))
        print(sp, "\n  issues:", verify(line, sp, led))
