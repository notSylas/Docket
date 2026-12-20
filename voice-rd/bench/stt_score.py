"""Score STT result JSONL (from stt_worker.py). Manifest rows may carry: ref, entities (list of strings that MUST survive),
numbers (list of canonical numeric strings), negations (int count expected). Usage: stt_score.py results.jsonl [more.jsonl ...]
Metrics: WER (jiwer, after canonicalization), entity recall, number recall, negation preservation (exact count of negation
tokens), latency medians. Canonicalization maps spoken-number word runs and digit forms to the same digit string so that
'forty two' == '42' and '$1,234' == 'one thousand two hundred thirty four'."""
import json, re, sys, statistics as st, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
from speech_norm import words_to_number, ONES, TENS, _SCALE
import jiwer
NUMW = set(ONES) | {t for t in TENS if t} | set(_SCALE) | {"and", "point", "minus"}
NEG = re.compile(r"\b(not|no|never|none|cannot|nothing|neither|nor|without|isn't|wasn't|aren't|weren't|don't|doesn't|didn't|won't|can't|couldn't|shouldn't|hasn't|haven't|hadn't)\b")
def canon(t: str) -> str:
    t = t.lower().replace("’", "'")
    t = re.sub(r"(?<=\d),(?=\d)", "", t)
    t = re.sub(r"₹|\brs\b\.?|\binr\b", " zzcur ", t); t = re.sub(r"[$€]", " ", t); t = t.replace("%", " percent")
    t = re.sub(r"[^a-z0-9.' \-]", " ", t); t = re.sub(r"(?<![0-9])\.|\.(?![0-9])", " ", t); t = t.replace("-", " ")
    t = re.sub(r"\b(\d+)(?:st|nd|rd|th)\b", r"\1", t)
    ORD = {"first":"one","second":"two","third":"three","fourth":"four","fifth":"five","sixth":"six","seventh":"seven","eighth":"eight","ninth":"nine",
           "tenth":"ten","eleventh":"eleven","twelfth":"twelve","thirteenth":"thirteen","fourteenth":"fourteen","fifteenth":"fifteen","sixteenth":"sixteen",
           "seventeenth":"seventeen","eighteenth":"eighteen","nineteenth":"nineteen","twentieth":"twenty","thirtieth":"thirty","thirty-first":"thirty one"}
    t = " ".join(ORD.get(w, w) for w in t.replace("thirty first", "thirty-first").replace("twenty ", "twenty ").split())
    # spoken years: 'twenty twenty five' -> 2025, 'twenty twenty six' -> 2026
    def _yr(m):
        rest = m[1].split()
        v = words_to_number(" ".join(rest))
        return str(2000 + int(v)) if v is not None and 10 <= v < 100 else m[0]
    t = re.sub(r"\btwenty ((?:(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?: (?:one|two|three|four|five|six|seven|eight|nine))?|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen))\b", _yr, t.replace("-", " "))
    toks = t.split(); out = []; i = 0
    while i < len(toks):
        if toks[i] in NUMW and toks[i] not in ("and", "point", "minus"):
            j = i
            while j < len(toks) and toks[j] in NUMW and not (toks[j] == "and" and (j + 1 >= len(toks) or toks[j+1] not in NUMW)): j += 1
            v = words_to_number(" ".join(toks[i:j]))
            if v is not None: out.append(format(v.normalize(), "f")); i = j; continue
        out.append(toks[i]); i += 1
    from decimal import Decimal
    # '2.5 crore' / '3 lakh' / '4 million' written with digits -> same numeric form as spoken words
    sc = {"lakh": 10**5, "crore": 10**7, "thousand": 10**3, "million": 10**6, "billion": 10**9}
    o2 = []
    for w in out:
        if w in sc and o2 and re.fullmatch(r"\d+(\.\d+)?", o2[-1]): o2[-1] = format(Decimal(o2[-1]) * sc[w], "f")
        else: o2.append(w)
    out = o2
    res = []
    for w in out:
        if re.fullmatch(r"\d+(\.\d+)?", w): w = format(Decimal(w).normalize(), "f")
        res.append(w)
    # currency symbol/word are interchangeable for matching purposes
    return " ".join(w for w in res if w not in ("zzcur", "rupees", "dollars", "euros"))
def pct(v, p):
    v = sorted(v); k = (len(v)-1)*p/100; f = int(k); c = min(f+1, len(v)-1); return v[f] + (v[c]-v[f])*(k-f)
ANN = {}
for _m in pathlib.Path(__file__).resolve().parent.glob("manifests/*.jsonl"):
    for _l in open(_m):
        _r = json.loads(_l); ANN[_r["id"]] = _r
def score(path):
    rows = [json.loads(l) for l in open(path)]
    for r in rows:
        a = ANN.get(r["id"], {}); r.setdefault("numbers", a.get("numbers")); r.setdefault("entities", a.get("entities"))
    refs = [canon(r["ref"]) for r in rows]; hyps = [canon(r["hyp"]) for r in rows]
    wer = jiwer.wer(refs, hyps)
    ent = [(e, canon(e) in h) for r, h in zip(rows, hyps) for e in (r.get("entities") or [])]
    num = [(n, n in h.split()) for r, h in zip(rows, hyps) for n in (r.get("numbers") or [])]
    neg = [len(NEG.findall(r["ref"].lower().replace("’", "'"))) == len(NEG.findall(r["hyp"].lower().replace("’", "'"))) for r in rows]
    fl = [r["final_latency_s"] for r in rows if r.get("final_latency_s") is not None]
    fp = [r["first_partial_audio_s"] for r in rows if r.get("first_partial_audio_s") is not None]
    rt = [r["rt_equiv"] for r in rows]
    f = lambda x: "-" if x is None else f"{x:.3f}"
    return dict(system=rows[0]["system"], n=len(rows), wer=wer, entity=sum(b for _, b in ent)/len(ent) if ent else None,
                number=sum(b for _, b in num)/len(num) if num else None, negation=sum(neg)/len(neg),
                final_med=st.median(fl) if fl else None, final_p95=pct(fl, 95) if fl else None, partial_med=st.median(fp) if fp else None, rt=st.median(rt))
if __name__ == "__main__":
    print("| system | n | WER | entity recall | number recall | negation kept | final latency p50 s | p95 s | first partial (audio s) p50 | wall/audio p50 |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    f = lambda x: "-" if x is None else f"{x:.3f}"
    for p in sys.argv[1:]:
        s = score(p); print(f"| {s['system']} | {s['n']} | {f(s['wer'])} | {f(s['entity'])} | {f(s['number'])} | {f(s['negation'])} | {f(s['final_med'])} | {f(s['final_p95'])} | {f(s['partial_med'])} | {f(s['rt'])} |")
