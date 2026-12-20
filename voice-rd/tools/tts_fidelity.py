"""Does the synthesized AUDIO carry the figures and negations? Synthesizes critical sentences through the same
normalizer and Pocket server the runtime uses, then re-transcribes with two Whisper models. A recognizer can be wrong,
so this flags takes for listening; it does not grade speech."""
import collections, glob, json, os, pathlib, re, subprocess, sys, time, urllib.parse, urllib.request
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from norm_worker import handle
from stt_correct import correct
import jiwer

SENT = [
 "The total is ₹12,34,567.50 including GST.", "Revenue was Rs 2.5 crore in FY2025-26.", "The fee is ₹75,000 and not ₹57,000.",
 "The margin fell by -5.5% this quarter.", "Interest is charged at 18% per annum.", "Payment of ₹0.75 was not received.",
 "The invoice dated 2026-03-13 has not been paid.", "No penalty applies if you pay within 15 days.",
 "Expect 10-12% growth, not 20%.", "The balance is -₹1,500.", "Send Invoice_2024-03.pdf before 10:05 am.",
 "We never approved the 13 lakh budget, only 30 lakh.", "The server uses 16 GB of RAM and 3.5 GHz.",
 "Neither the GSTIN nor the PAN was verified.",
]
TAKES = int(next((a for a in sys.argv[1:] if a.isdigit()), 3))
ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = {w: (i + 2) * 10 for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}
SCALE = {"thousand": 10**3, "lakh": 10**5, "million": 10**6, "crore": 10**7, "billion": 10**9}
ORD = dict(zip("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth thirtieth".split(),
               ONES[1:] + ["twenty", "thirty"]))
NEG = re.compile(r"\b(?:not|no|never|none|nothing|neither|nor|without|cannot|\w+n't)\b", re.I)


def values(text):
    """Every quantity in the text, whether written in words, digits or both ('12 lakh 34,567' == 1234567)."""
    t = re.sub(r"(?<=\d),(?=\d)", "", text.lower())
    t = re.sub(r"(\d+)(?:st|nd|rd|th)\b", r"\1", t).replace("-", " ")
    t = re.sub(r"\b(\d{1,2})[.:](\d\d)(?=\s*[ap]\.?\s?m\b)", r"\1 \2", t)   # clock time, not a decimal
    toks = [ORD.get(w, w) for w in re.findall(r"\d+(?:\.\d+)?|[a-z']+", t)]
    out, total, cur, active, i = [], 0, 0, False, 0
    def flush():
        nonlocal total, cur, active
        if active:
            out.append(round(total + cur, 4))
        total, cur, active = 0, 0, False
    while i < len(toks):
        w = toks[i]
        v = float(w) if w[0].isdigit() else ONES.index(w) if w in ONES else TENS.get(w)
        if v == 0:   # a zero is never part of a larger spoken number
            flush(); out.append(0)
        elif v is not None:
            small = 0 < v < 100 and float(v).is_integer()
            if active and cur:
                fits = (cur % 100 == 0 and v < 100) or (cur % 10 == 0 and cur % 100 and v < 10)
                if not fits and small and cur in (19, 20) and v >= 10:   # spoken year: "twenty twenty-six"
                    cur = cur * 100 + v; i += 1; continue
                # two numerals side by side ("10 05") are two numbers, never a sum
                if not fits or (w[0].isdigit() and toks[i - 1][0].isdigit()):
                    flush()
            cur += v; active = True
        elif w == "hundred" and active:
            cur *= 100
        elif w in SCALE and active:
            total += cur * SCALE[w]; cur = 0
        elif w == "point" and active:
            digits = ""
            while i + 1 < len(toks) and (toks[i + 1] in ONES[:10] or toks[i + 1].isdigit()):
                i += 1; digits += toks[i] if toks[i].isdigit() else str(ONES.index(toks[i]))
            cur += float("0." + (digits or "0"))
        elif not (w == "and" and active and i + 1 < len(toks) and (toks[i + 1] in ONES or toks[i + 1] in TENS)):
            flush()
        i += 1
    flush()
    return out


def same_values(a, b):
    """Equal as quantities, or equal once digits read one by one ('2 0 2 4') are joined."""
    x, y = values(a), values(b)
    joined = lambda v: "".join(str(int(n)) if float(n).is_integer() else str(n) for n in v)
    return x == y or joined(x) == joined(y)


def words(t):
    return " ".join(re.findall(r"[a-z0-9']+", re.sub(r"(?<=\d),(?=\d)", "", t.lower())))


def repeats(ref, hyp, n=3):
    c = lambda t: collections.Counter(tuple(t.split()[i:i + n]) for i in range(len(t.split()) - n + 1))
    r, h = c(ref), c(hyp)
    return [" ".join(g) for g, k in h.items() if k > max(1, r[g])]


def main():
    out = ROOT / "samples/fidelity"; out.mkdir(parents=True, exist_ok=True)
    spoken = [handle({"op": "tts", "text": s}) for s in SENT]
    for s, r in zip(SENT, spoken):
        if r["spoken"] is None:
            print("WITHHELD by normalizer:", s, r["issues"])
    binary = glob.glob(str(ROOT / "bin/pocket-rust/*/pocket-tts"))[0]
    cfg = glob.glob(str(ROOT / ".venv-pocket/lib/python*/site-packages/pocket_tts/config/english_2026-10.yaml"))[0]
    voice = glob.glob(str(ROOT / "models/hf/hub/models--kyutai--pocket-tts-without-voice-cloning/snapshots/a7056f5*/languages/english_2026-10/embeddings/marius.safetensors"))[0]
    env = dict(os.environ, HF_HOME=str(ROOT / "models/hf"), HF_HUB_OFFLINE="1")
    engines = {"default": ["--config", cfg, "--default-voice", voice], "7m": ["--language", "english_7m_2026-10", "--default-voice", "marius"]}
    clips = []
    for name, args in engines.items():
        srv = subprocess.Popen([binary, "serve", "--port", "8127"] + args, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(600):
                try: urllib.request.urlopen("http://localhost:8127/", timeout=1); break
                except Exception: time.sleep(0.1)
            for i, r in enumerate(spoken):
                if r["spoken"] is None: continue
                form = {"text": r["spoken"]}
                if name == "7m": form["voice_url"] = "marius"
                for k in range(TAKES):
                    p = out / f"{name}_{i:02d}_{k}.wav"
                    raw = bytearray(urllib.request.urlopen("http://localhost:8127/tts", urllib.parse.urlencode(form).encode(), timeout=120).read())
                    data = raw.find(b"data") + 8
                    import wave
                    with wave.open(str(p), "wb") as w:
                        w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(bytes(raw[data:]))
                    clips.append((name, i, k, p))
        finally:
            srv.terminate(); srv.wait(10)
    hyps = {}
    for asr in ("small.en", "large-v3-turbo"):
        for name, i, k, p in clips:
            r = subprocess.run([str(ROOT / "build/whisper.cpp/build/bin/whisper-cli"), "-m", str(ROOT / f"models/whisper/ggml-{asr}.bin"),
                                "-f", str(p), "-nt", "-np", "-l", "en", "-t", "8"], capture_output=True, text=True, check=True)
            hyps[(asr, name, i, k)] = " ".join(r.stdout.split())
    report(clips, spoken, hyps, engines)


def report(clips, spoken, hyps, engines):
    rows = []
    for name, i, k, p in clips:
        ref = spoken[i]["spoken"]
        row = {"engine": name, "id": i, "take": k, "source": SENT[i], "spoken": ref, "wav": str(p.relative_to(ROOT))}
        for asr in ("small.en", "large-v3-turbo"):
            h = correct(hyps[(asr, name, i, k)])["text"]
            m = jiwer.process_words(words(ref), words(h))
            row[asr] = {"hyp": h, "values_ok": same_values(ref, h), "negation_ok": len(NEG.findall(ref)) == len(NEG.findall(h)),
                        "repeats": repeats(words(ref), words(h)), "deleted": m.deletions, "inserted": m.insertions}
        rows.append(row)
    (ROOT / "results/tts_fidelity.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    a, b = "small.en", "large-v3-turbo"
    lines = ["| Pocket model | takes | figures differ (both recognizers) | (one only) | negation differs (both) | repeated phrase (both) |", "|---|---|---|---|---|---|"]
    for name in engines:
        rs = [r for r in rows if r["engine"] == name]
        lines.append(f"| {name} | {len(rs)} | {sum(not r[a]['values_ok'] and not r[b]['values_ok'] for r in rs)} | "
                     f"{sum(r[a]['values_ok'] != r[b]['values_ok'] for r in rs)} | {sum(not r[a]['negation_ok'] and not r[b]['negation_ok'] for r in rs)} | "
                     f"{sum(bool(r[a]['repeats']) and bool(r[b]['repeats']) for r in rs)} |")
    lines.append("\n## Takes to listen to (both recognizers disagree with the intended figures or negations)")
    for r in rows:
        bad = [x for x in ("values_ok", "negation_ok") if not r[a][x] and not r[b][x]]
        if bad:
            lines.append(f"* `{r['wav']}` {bad}\n  - intended: {r['spoken']}\n  - small.en: {r[a]['hyp']}\n  - large-v3-turbo: {r[b]['hyp']}")
    (ROOT / "results/tts_fidelity_summary.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


def rescore():
    """Re-score saved transcripts without synthesizing again."""
    old = [json.loads(l) for l in open(ROOT / "results/tts_fidelity.jsonl")]
    spoken = {r["id"]: {"spoken": r["spoken"]} for r in old}
    hyps = {(a, r["engine"], r["id"], r["take"]): r[a]["hyp"] for r in old for a in ("small.en", "large-v3-turbo")}
    report([(r["engine"], r["id"], r["take"], ROOT / r["wav"]) for r in old], spoken, hyps, ["default", "7m"])


if __name__ == "__main__":
    rescore() if "--rescore" in sys.argv else main()
