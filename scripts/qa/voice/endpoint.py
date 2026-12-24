"""End-of-turn evaluation through the real voice program on the private audio stack (synthetic speech only).

  services/voice/.venv/bin/python tooling/qa/voice/endpoint.py --split dev|held --out FILE.json [--only SUBSTR] [--gaps 1.0,2.0]

The set and its acceptance criteria are tooling/qa/voice/endpoint_set.json, committed before tuning. Each case is played
into the virtual microphone in real time; what is counted is the committed turns (the pipeline entering 'Thinking') and when
they happened relative to the last word arriving.
"""
import argparse, json, pathlib, re, statistics, subprocess, sys, tempfile, time

HERE = pathlib.Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[1]), str(HERE.parent)]
import numpy as np

import audio
import harness as H

SET = json.loads((HERE.parent / "endpoint_set.json").read_text())
ALT_PY = H.VOICE / ".venv-supertonic/bin/python"


def supertonic(texts_voices, speed_of):
    """{(text, voice): 16 kHz float} for the 'st:' voices, synthesized in that engine's own environment."""
    with tempfile.TemporaryDirectory() as d:
        req = [[t, v, speed_of[(t, v)]] for t, v in texts_voices]
        code = ("import sys,json,numpy as np; sys.path.insert(0, sys.argv[1]); import supertonic_server as s\n"
                "req=json.load(open(sys.argv[2])); made={}; out={}\n"
                "for i,(t,v,sp) in enumerate(req):\n"
                "    k=(v,sp)\n"
                "    if k not in made: made[k]=s.load(v[3:], sp, 8)\n"
                "    for _ in range(5):\n"   # the engine draws random noise and now and then returns silence for one short word
                "        out[str(i)]=made[k](t)\n"
                "        if np.abs(out[str(i)]).max()>0.05: break\n"
                "np.savez(sys.argv[3], **out)\n")
        pathlib.Path(d, "r.json").write_text(json.dumps(req))
        subprocess.run([str(ALT_PY), "-c", code, str(H.VOICE / "tools"), f"{d}/r.json", f"{d}/o.npz"], check=True)
        z = np.load(f"{d}/o.npz")
        return {(t, v): trim(to16k(z[str(i)], 24000)) for i, (t, v, _) in enumerate(req)}


def to16k(x, rate):
    m = int(len(x) * H.IN_RATE / rate)
    return np.interp(np.arange(m) * rate / H.IN_RATE, np.arange(len(x)), x).astype(np.float32)


def trim(x):
    loud = np.flatnonzero(np.abs(x) > 0.01)
    return x[loud[0]: loud[-1] + 1] if len(loud) else x


class Synth:
    def __init__(self):
        from kokoro_onnx import Kokoro
        import sherpa_onnx
        self.k = Kokoro(str(H.VOICE / "models/kokoro/model.onnx"), str(H.VOICE / "models/kokoro/voices.npz"))
        d = H.VOICE / "models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
        self.rec = sherpa_onnx.OfflineRecognizer.from_transducer(encoder=str(d / "encoder.int8.onnx"), decoder=str(d / "decoder.int8.onnx"),
                                                                 joiner=str(d / "joiner.int8.onnx"), tokens=str(d / "tokens.txt"),
                                                                 model_type="nemo_transducer", num_threads=8)
        self.cache = {}

    def prepare(self, items):
        other = {(t, v): s for t, v, s in items if v.startswith("st:")}
        if other:
            self.cache.update(supertonic(list(other), other))

    def say(self, text, voice, speed):
        if voice.startswith("st:"):
            return self.cache[(text, voice)] * 0.8
        if (text, voice, speed) not in self.cache:
            x, rate = self.k.create(text, voice=voice, speed=speed, lang="en-gb" if voice[0] == "b" else "en-us")
            self.cache[(text, voice, speed)] = trim(to16k(np.asarray(x, np.float32), rate))
        return self.cache[(text, voice, speed)] * 0.8

    def cut(self, first, second, voice, speed):
        """The sentence spoken whole, divided where the first word of `second` starts (mid-sentence intonation kept)."""
        x = self.say(f"{first} {second}", voice, speed)
        st = self.rec.create_stream()
        st.accept_waveform(H.IN_RATE, x)
        self.rec.decode_stream(st)
        words = []
        for token, at in zip(st.result.tokens, st.result.timestamps):
            if token.startswith((" ", "▁")) or not words:
                words.append(at)
        at = words[-len(second.split())] - 0.03
        i = int(at * H.IN_RATE)
        # move the cut to the quietest point nearby so that no phoneme is split audibly
        lo, hi = max(0, i - 1200), min(len(x), i + 800)
        step = 160
        i = min(range(lo, hi - step, step), key=lambda j: float(np.abs(x[j:j + step]).mean()))
        return x[:i], x[i:]


def cases(split, gaps=None):
    s = SET[split]
    wake, voices, speeds = SET["wake"], s["voices"], s["speeds"]
    out, n = [], 0
    for kind in ("complete", "incomplete", "hesitation", "ambiguous"):
        for i, entry in enumerate(s[kind]):
            if kind == "complete":
                out.append(dict(id=f"{kind}{i}", kind=kind, first=f"{wake} {entry}", second=None, gap=0.0, style="whole",
                                voice=voices[i % len(voices)], speed=speeds[(i // 2) % len(speeds)]))
                continue
            first, second = entry
            for j, gap in enumerate(gaps or s["gaps"]):
                style = SET["styles"][(i + j) % 2]
                out.append(dict(id=f"{kind}{i}-g{gap}-{style}", kind=kind, first=f"{wake} {first}", second=second, gap=gap, style=style,
                                voice=voices[(i + j) % len(voices)], speed=speeds[(i + 2 * j) % len(speeds)]))
    return out


def norm(t):
    t = (t or "").lower().replace(",", "")
    return re.sub(r"[^a-z0-9 ]+", " ", t).split()


ALIKE = {"2": "to", "two": "to", "4": "for", "four": "for"}


def carries(transcripts, text):
    """The last content word of `text` appears in the transcript."""
    want = norm(text)[-1]
    heard = [w for t in transcripts for w in norm(t)]
    same = {"third": {"3rd", "third", "q3"}, "quarter": {"quarter", "q3"}, "2nd": {"second", "2nd", "2"}, "second": {"second", "2nd", "2"}}
    return any(w == want or w in same.get(want, ()) or (len(want) > 4 and w.startswith(want[:5])) for w in heard)


class Run:
    def __init__(self, logs, name="endpoint", extra=()):
        self.stack = audio.AudioStack(logs / f"audio-{name}").start()
        self.spk = H.Recorder(self.stack, f"{audio.SINK}.monitor", H.OUT_RATE)
        self.mic = H.Recorder(self.stack, audio.MIC, H.IN_RATE)
        self.feed = H.Feeder(self.stack)
        self.daemon = H.Daemon(logs)
        self.v = H.Voice(self.stack, self.daemon, H.make_prefix(self.daemon.dir), logs, name, extra)
        self.v.ready()

    def close(self):
        self.v.quit()
        self.feed.close()
        self.spk.close()
        self.mic.close()
        self.daemon.stop()
        self.stack.stop()

    def commits(self, t):
        return [e for e in self.v.since(t, "phase_change") if e["data"]["to"] == "Thinking"]

    def one(self, c, synth):
        if c["second"] is None:
            x = synth.say(c["first"], c["voice"], c["speed"])
        else:
            if c["style"] == "cut":
                a, b = synth.cut(c["first"], c["second"], c["voice"], c["speed"])
            else:
                a, b = synth.say(c["first"], c["voice"], c["speed"]), synth.say(c["second"], c["voice"], c["speed"])
            x = np.concatenate([a, H.silence(c["gap"]), b])
        # quiet and back to idle before the next case
        end = time.monotonic() + 30
        while time.monotonic() < end and (self.spk.sounding(time.monotonic() - 1.2) or self.busy()):
            time.sleep(0.1)
        time.sleep(0.6)
        t0 = time.monotonic()
        self.feed.say(x)
        time.sleep(0.3)
        loud = self.mic.sounding(t0, threshold=250)
        speech_end = loud[-1] if loud else time.monotonic() - 0.3
        while time.monotonic() < speech_end + 7.0 or ((self.spk.sounding(time.monotonic() - 1.5) or self.busy()) and time.monotonic() < speech_end + 20):
            time.sleep(0.1)
        commits = self.commits(t0)
        transcripts = [e["data"].get("raw_transcript") for e in self.v.since(t0, "transcript", "transcript_discarded")]
        holds = [e["data"] for e in self.v.since(t0, "utterance_held")]
        r = dict(c, commits=len(commits), transcripts=transcripts, holds=holds,
                 premature=any(e["wall"] < speech_end - 0.05 for e in commits),
                 latency_ms=round((commits[-1]["wall"] - speech_end) * 1000) if commits else None,
                 endpoint=[e["data"] for e in self.v.since(t0, "endpoint")])
        whole = c["second"] is None
        r["one_turn"] = len(commits) == 1 and not r["premature"] and (carries(transcripts, c["first"] if whole else c["second"]))
        return r

    def busy(self):
        last = self.v.since(0, "phase_change")
        return bool(last) and last[-1]["data"]["to"] in ("Thinking", "Speaking", "Endpointing") and time.monotonic() - last[-1]["wall"] < 12


def summarize(rows):
    def pct(xs, q):
        return round(float(np.percentile(xs, q))) if xs else None
    paused = [r for r in rows if r["kind"] in ("incomplete", "hesitation")]
    crit = [r for r in paused if r["gap"] in (1.0, 1.5, 2.0)]
    req = [r for r in rows if r["kind"] != "ambiguous" and r["gap"] <= 2.0]
    whole = [r["latency_ms"] for r in rows if r["kind"] == "complete" and r["latency_ms"] is not None]
    joined = [r["latency_ms"] for r in paused if r["one_turn"] and r["latency_ms"] is not None]
    by_gap = {}
    for r in rows:
        if r["kind"] == "complete":
            continue
        g = by_gap.setdefault(f"{r['kind']} {r['gap']}", dict(n=0, premature=0, one_turn=0))
        g["n"] += 1
        g["premature"] += r["premature"]
        g["one_turn"] += r["one_turn"]
    return dict(cases=len(rows), premature_1_to_2s=sum(r["premature"] for r in crit), of=len(crit),
                one_turn=sum(r["one_turn"] for r in req), one_turn_of=len(req),
                complete_latency_ms=dict(n=len(whole), median=pct(whole, 50), p95=pct(whole, 95), max=max(whole, default=None)),
                resumed_latency_ms=dict(n=len(joined), median=pct(joined, 50), p95=pct(joined, 95)),
                complete_missed=sum(r["kind"] == "complete" and not r["one_turn"] for r in rows), by_kind_and_gap=by_gap)


def run(split, logs, only="", gaps=None, progress=True, name="endpoint", extra=()):
    synth = Synth()
    todo = [c for c in cases(split, gaps) if only in c["id"]]
    synth.prepare([(t, c["voice"], c["speed"]) for c in todo if c["voice"].startswith("st:")
                   for t in ([c["first"]] if c["second"] is None else [c["first"], c["second"], f"{c['first']} {c['second']}"])])
    r = Run(logs, name, extra)
    rows = []
    try:
        for c in todo:
            row = r.one(c, synth)
            rows.append(row)
            if progress:
                print(f"{row['id']:34} commits={row['commits']} premature={int(row['premature'])} ok={int(row['one_turn'])} "
                      f"lat={row['latency_ms']} held={[h.get('complete') and round(h['complete'], 2) for h in row['holds']]} {row['transcripts']}", flush=True)
    finally:
        r.close()
    return rows


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--split", default="dev")
    a.add_argument("--out", required=True)
    a.add_argument("--only", default="")
    a.add_argument("--gaps")
    a.add_argument("--end-silence-ms", help="for the latency / premature-cut trade-off: the quiet that proposes an end of turn")
    args = a.parse_args()
    out = pathlib.Path(args.out).resolve()
    logs = out.parent / (out.stem + "-logs")
    logs.mkdir(parents=True, exist_ok=True)
    import qalib
    with qalib.gpu_lock():
        rows = run(args.split, logs, args.only, [float(g) for g in args.gaps.split(",")] if args.gaps else None,
                   extra=("--end-silence-ms", args.end_silence_ms) if args.end_silence_ms else ())
    out.write_text(json.dumps(dict(split=args.split, summary=summarize(rows), rows=rows), indent=1))
    print(json.dumps(summarize(rows), indent=1))
