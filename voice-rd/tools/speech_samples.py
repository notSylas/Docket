"""Opt-in collection and scoring of YOUR speech, so recognition can be measured on a real voice and accent.
Nothing is recorded unless you run `record`; recordings stay in the directory you choose and are never uploaded.
  record  DIR [--mic SOURCE] [--set core|indian]   shows one sentence at a time; Enter to start, Enter to stop (arecord/parecord)
  score   DIR                                      transcribes every recording with Whisper small.en and Parakeet (local) and prints
                                                   word error rate, number recall, negation kept and Indian-term misses per engine
The sentence lists are fixed below so results from different sessions are comparable."""
import argparse, json, pathlib, re, shutil, subprocess, sys, time

CORE = ["What is the difference between March and April revenue?",
        "The notice period is forty five days, not thirty.",
        "Why should a contract not be signed without reading it?",
        "I have a meeting on the third of March and I still have not finished the budget review.",
        "How much did costs change from March to April?",
        "Hey Kivon, what documents do I have?",
        "Actually, let's look at expenses instead.",
        "What are the payment terms in the supplier agreement?",
        "Is there any exception to early termination?",
        "Read me the total for the fourth quarter of twenty twenty six."]
INDIAN = ["The invoice total is twelve lakh thirty four thousand rupees.",
          "Please pay fifty paise per unit, excluding GST.",
          "The turnover for FY twenty five twenty six was four crore.",
          "The board meets on the twelfth of June at Bengaluru.",
          "Send the TDS certificate to the Mumbai office."]
SETS = {"core": CORE, "indian": INDIAN}
INDIAN_TERMS = ["lakh", "crore", "paise", "rupees", "gst", "tds", "bengaluru", "mumbai"]


def norm(t): return re.findall(r"[a-z0-9']+", t.lower())
NUM = {"forty": "40", "five": "5", "thirty": "30", "three": "3", "third": "3", "twelve": "12", "twelfth": "12", "fifty": "50", "four": "4"}


def wer(ref, hyp):
    r, h = norm(ref), norm(hyp)
    d = list(range(len(h) + 1))
    for i, rw in enumerate(r, 1):
        prev, d[0] = d[0], i
        for j, hw in enumerate(h, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (rw != hw))
    return d[-1] / max(1, len(r))


def record(dir_, mic, which):
    tool = shutil.which("parecord") or shutil.which("arecord")
    if not tool: sys.exit("neither parecord nor arecord is installed")
    out = pathlib.Path(dir_); out.mkdir(parents=True, exist_ok=True, mode=0o700)
    man = {}
    for i, text in enumerate(SETS[which]):
        input(f"\n[{i+1}/{len(SETS[which])}] Say:  {text}\n   press Enter to start recording... ")
        f = out / f"{which}_{i:02d}.wav"
        cmd = [tool, "--rate=16000", "--channels=1", "--format=s16le", *( [f"--device={mic}"] if mic and "parecord" in tool else []), str(f)] \
            if "parecord" in tool else [tool, "-q", "-f", "S16_LE", "-r", "16000", "-c", "1", *( ["-D", mic] if mic else []), str(f)]
        p = subprocess.Popen(cmd); input("   recording; press Enter when you have finished... "); p.terminate(); p.wait()
        man[f.name] = text
    (out / "manifest.json").write_text(json.dumps(man, indent=1))
    print(f"\nsaved {len(man)} recordings and manifest.json in {out}. Score them with: speech_samples.py score {out}")


def score(dir_):
    d = pathlib.Path(dir_); man = json.loads((d / "manifest.json").read_text())
    sys.path.insert(0, str(pathlib.Path(__file__).parent)); import parakeet_server as P
    pk = P.load(8)
    ws = shutil.which("curl")
    root = pathlib.Path(__file__).resolve().parents[1]
    srv = subprocess.Popen([str(root / "build/whisper.cpp/build/bin/whisper-server"), "-m", str(root / "models/whisper/ggml-small.en.bin"), "-t", "8",
                            "--host", "127.0.0.1", "--port", "38777"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(6)
        rows = []
        for name, ref in man.items():
            f = d / name
            t0 = time.perf_counter(); pt = P.transcribe(pk, f.read_bytes()); pdt = time.perf_counter() - t0
            t0 = time.perf_counter()
            wt = json.loads(subprocess.run(["curl", "-s", "127.0.0.1:38777/inference", "-F", f"file=@{f}", "-F", "response_format=json", "-F", "temperature=0"],
                                           capture_output=True, text=True).stdout or "{}").get("text", "").strip()
            wdt = time.perf_counter() - t0
            rows.append((name, ref, wt, wdt, pt, pdt))
        for eng, k in (("whisper small.en", 2), ("parakeet 0.6b", 4)):
            ws_ = [wer(r[1], r[k]) for r in rows]
            neg = [("not" in norm(r[1])) == ("not" in norm(r[k])) for r in rows if "not" in norm(r[1])]
            nums = [r for r in rows if re.search(r"forty|thirty|third|twelve|fifty|four", r[1], re.I)]
            miss = [t for r in rows for t in INDIAN_TERMS if t in norm(r[1]) and t not in norm(r[k])]
            lat = sorted(r[k + 1] for r in rows)[len(rows) // 2]
            print(f"{eng}: mean WER {sum(ws_)/len(ws_):.3f}  negation kept {sum(neg)}/{len(neg)}  Indian terms missed: {sorted(set(miss))}  median decode {lat:.2f}s  (n={len(rows)})")
        for r in rows: print(f"  {r[0]}\n    said : {r[1]}\n    whisper : {r[2]}\n    parakeet: {r[4]}")
    finally:
        srv.terminate()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record"); r.add_argument("dir"); r.add_argument("--mic"); r.add_argument("--set", default="core", choices=SETS)
    s = sub.add_parser("score"); s.add_argument("dir")
    a = ap.parse_args()
    record(a.dir, a.mic, a.set) if a.cmd == "record" else score(a.dir)
