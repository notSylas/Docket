"""Recogniser comparison on real Indian-English speech (CMU ARCTIC aup/axb/gka/ksp/slp; permissive licence).

Split: `arctic_a0001-0024` = development, `arctic_a0101-0148` = held out (different sentences; only ksp recorded list b). Every system is driven through the same `/inference` HTTP protocol
the voice runtime uses. Noise conditions mix babble made from *other* speakers' utterances. No microphone, no network.
  python tools/stt_eval.py --split dev --systems small-cpu,turbo-hip [--per-speaker N]
"""
import argparse, io, json, pathlib, re, statistics, subprocess, sys, time, urllib.request, wave

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
DATA = ROOT / "data/arctic-indian"
WB = ROOT / "build/whisper.cpp"
CPU, HIP = WB / "build/bin/whisper-server", WB / "build-hip/bin/whisper-server"
W = ROOT / "models/whisper"
SYSTEMS = {
    "small-cpu": (CPU, "ggml-small.en.bin"),        # what the alpha runs today
    "small-hip": (HIP, "ggml-small.en.bin"),
    "turbo-hip": (HIP, "ggml-large-v3-turbo.bin"),
    "turboq5-hip": (HIP, "ggml-large-v3-turbo-q5_0.bin"),
    "parakeet-cpu": (None, None),
}
SPEAKERS = ["aup", "axb", "gka", "ksp", "slp"]


def refs():
    out = {}
    for line in (DATA / "cmuarctic.data").read_text().splitlines():
        m = re.match(r'\(\s*(\S+)\s+"(.*)"\s*\)', line)
        if m:
            out[m[1]] = m[2]
    return out


def wav_path(spk, uid):
    if spk == "ksp":
        return DATA / "ksp" / f"{uid}.wav"
    hits = list((DATA / f"x_{spk}").glob(f"*/wav/{uid}.wav"))
    return hits[0] if hits else None


def read_wav(p):
    with wave.open(str(p), "rb") as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1, p
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768


def wav_bytes(x):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
    return b.getvalue()


ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "x x twenty thirty forty fifty sixty seventy eighty ninety".split()
ORD = {"1st": "first", "2nd": "second", "3rd": "third", "20th": "twentieth", "4th": "fourth", "5th": "fifth", "10th": "tenth"}


def num_words(n):
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + ("" if n % 10 == 0 else " " + ONES[n % 10])
    if n < 1000:
        return ONES[n // 100] + " hundred" + ("" if n % 100 == 0 else " " + num_words(n % 100))
    if n < 1_000_000:
        return num_words(n // 1000) + " thousand" + ("" if n % 1000 == 0 else " " + num_words(n % 1000))
    return str(n)


def words(s):
    s = s.lower().replace("’", "'").replace("mr.", "mister").replace("mrs.", "missus").replace("dr.", "doctor")
    for k, v in ORD.items():
        s = s.replace(k, v)
    s = re.sub(r"(?<=\d),(?=\d)", "", s)
    s = re.sub(r"\d+", lambda m: " " + num_words(int(m[0])) + " ", s)
    s = re.sub(r"[^a-z0-9' ]", " ", s)
    return [w.strip("'") for w in s.split() if w.strip("'")]


def edits(r, h):
    d = list(range(len(h) + 1))
    for i, a in enumerate(r, 1):
        prev, d[0] = d[0], i
        for j, b in enumerate(h, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (a != b))
    return d[-1]


NEG = {"not", "no", "never", "nothing", "none", "nobody", "cannot", "can't", "don't", "didn't", "won't", "isn't", "wasn't", "couldn't", "wouldn't", "doesn't"}


class Server:
    def __init__(self, name, port):
        exe, model = SYSTEMS[name]
        if name == "parakeet-cpu":
            cmd = [str(ROOT / ".venv/bin/python"), "-I", str(ROOT / "tools/parakeet_server.py"), "--port", str(port)]
        else:
            cmd = [str(exe), "-m", str(W / model), "-t", "16", "--host", "127.0.0.1", "--port", str(port)]
        self.port = port
        t = time.time()
        self.p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        silence = np.zeros(16000, np.float32)
        while True:
            assert self.p.poll() is None, f"{name} server exited"
            try:
                self.ask(silence)
                break
            except OSError:
                time.sleep(0.1)
                assert time.time() - t < 90, f"{name} did not start"
        self.load_s = time.time() - t

    def ask(self, x):
        B = "stteval"
        body = (f'--{B}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode()
                + wav_bytes(x) + f'\r\n--{B}\r\nContent-Disposition: form-data; name="response_format"\r\n\r\njson\r\n--{B}--\r\n'.encode())
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/inference", body, {"Content-Type": f"multipart/form-data; boundary={B}"})
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.load(r)["text"].strip()

    def rss_mb(self):
        for line in open(f"/proc/{self.p.pid}/status"):
            if line.startswith("VmRSS"):
                return int(line.split()[1]) // 1024

    def stop(self):
        self.p.terminate()
        self.p.wait(10)


def vram_mb():
    for d in sorted(pathlib.Path("/sys/class/drm").glob("card[0-9]/device")):
        total = d / "mem_info_vram_total"
        if total.exists() and int(total.read_text()) > 8e9:
            return int((d / "mem_info_vram_used").read_text()) // (1 << 20)


def babble(spk, n, rng, pool):
    others = [p for s, p in pool if s != spk]
    mix = np.zeros(n, np.float32)
    for _ in range(4):
        x = read_wav(others[rng.integers(len(others))])
        x = np.tile(x, n // len(x) + 2)
        o = rng.integers(len(x) - n)
        mix += x[o:o + n]
    return mix


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--split", choices=["dev", "heldout"], required=True)
    a.add_argument("--systems", default="small-cpu,turbo-hip")
    a.add_argument("--per-speaker", type=int, default=24)
    a.add_argument("--snr", default="clean,10,5")
    a.add_argument("--out")
    args = a.parse_args()
    text = refs()
    lo, hi = (1, 24) if args.split == "dev" else (101, 148)
    items, pool = [], []
    for s in SPEAKERS:
        ids = [f"arctic_a{n:04d}" for n in range(lo, hi + 1)]
        ids = [u for u in ids if u in text and wav_path(s, u) and wav_path(s, u).exists()]
        for u in ids[:args.per_speaker]:
            items.append((s, u, wav_path(s, u)))
            pool.append((s, wav_path(s, u)))
    conds = args.snr.split(",")
    report = {"split": args.split, "utterances": len(items), "systems": {}}
    for k, name in enumerate(args.systems.split(",")):
        before = vram_mb()
        srv = Server(name, 8790 + k)
        row = {"load_s": round(srv.load_s, 2), "conditions": {}}
        try:
            for cond in conds:
                rng = np.random.default_rng(7)
                errs = ref_n = neg_ref = neg_kept = exact = short_err = short_n = long_err = long_n = 0
                lat = []
                for spk, uid, path in items:
                    x = read_wav(path)
                    if cond != "clean":
                        noise = babble(spk, len(x), rng, pool)
                        g = np.sqrt(np.mean(x ** 2) / (np.mean(noise ** 2) * 10 ** (float(cond) / 10)))
                        x = x + g * noise
                    t = time.time()
                    hyp = srv.ask(x)
                    lat.append(time.time() - t)
                    r, h = words(text[uid]), words(hyp)
                    e = edits(r, h)
                    errs, ref_n, exact = errs + e, ref_n + len(r), exact + (e == 0)
                    negs = [w for w in r if w in NEG]
                    neg_ref += len(negs)
                    neg_kept += sum(min(r.count(w), h.count(w)) for w in set(negs))
                    if len(r) <= 6:
                        short_err, short_n = short_err + e, short_n + len(r)
                    if len(r) >= 11:
                        long_err, long_n = long_err + e, long_n + len(r)
                lat.sort()
                row["conditions"][cond] = {
                    "wer": round(errs / ref_n, 4), "utterance_exact": round(exact / len(items), 3),
                    "negations_kept": f"{neg_kept}/{neg_ref}",
                    "wer_short": round(short_err / short_n, 4) if short_n else None,
                    "wer_long": round(long_err / long_n, 4) if long_n else None,
                    "latency_p50_s": round(statistics.median(lat), 3), "latency_p95_s": round(lat[int(len(lat) * .95)], 3)}
            # Hallucination: nothing is said, so any words are invented.
            rng = np.random.default_rng(3)
            clips = [np.zeros(32000, np.float32)] + [rng.standard_normal(32000).astype(np.float32) * g for g in (0.002, 0.01, 0.05, 0.1)]
            clips += [(np.sin(2 * np.pi * f * np.arange(32000) / 16000) * 0.05).astype(np.float32) for f in (50, 440)]
            said = [srv.ask(c) for c in clips]
            row["invented_on_non_speech"] = [s for s in said if words(re.sub(r"\[[^\]]*\]|\([^)]*\)", "", s))]
            row["non_speech_clips"] = len(clips)
            row["rss_mb"], after = srv.rss_mb(), vram_mb()
            row["vram_added_mb"] = after - before if before is not None else None
        finally:
            srv.stop()
        report["systems"][name] = row
        print(name, json.dumps(row), flush=True)
    if args.out:
        pathlib.Path(args.out).write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
