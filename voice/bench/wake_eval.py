"""Wake phrase on SYNTHETIC speech: no substitute for people in a room.
  gen   (.venv)        Kokoro voices, used for tuning
  gen-held (.venv-pocket)  a different engine, scored once
  run   (.venv-kivon)  -> results/wake_eval.json   tune voices choose the settings, held-out voices are scored once"""
import json, pathlib, sys
import numpy as np, soundfile as sf

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "samples/wake"
TUNE = ["af_heart", "am_michael", "bf_emma", "bm_george", "af_bella", "am_adam"]
HELD = ["george", "marius", "anna", "jane", "javert", "charles"]   # seen once, then used to add spellings: no longer held out
FRESH = ["Eleanor", "Danny", "Grace", "Bella", "Jasper", "Luna"]        # third engine, scored once after all choices
POS = ["Hey Kivon.", "Hey Kivon, what was our revenue last quarter?", "Hey Kivon, list all documents.", "Hey, Kivon! What's the weather?"]
NEG = ["Hey Kevin, can you send the file?", "Hey, keep on going.", "He gave on the second try.", "Hey given the budget, what now?",
       "I'm listening.", "What was our revenue last quarter?", "They live on the fifth floor.", "Hey Simon, lunch at one?",
       "We can talk about it tonight.", "Okay, even so, carry on."]


def save(kind, name, x, sr):
    (OUT / kind).mkdir(parents=True, exist_ok=True)
    x = np.interp(np.arange(0, len(x), sr / 16000), np.arange(len(x)), x).astype(np.float32)
    sf.write(OUT / kind / f"{name}.wav", np.concatenate([np.zeros(4800, np.float32), x, np.zeros(9600, np.float32)]), 16000, subtype="PCM_16")


def gen(held=False, fresh=False):
    if fresh:
        from kittenml.kittentts2_tiny import KittenTTS2Tiny
        d = ROOT / "models/kitten2-mini"
        km = KittenTTS2Tiny.__new__(KittenTTS2Tiny)
        km._resolved = (str(d), None, json.loads((d / "config.json").read_text()))
        km.__init__(str(d))
    elif held:
        import os
        os.environ.update(HF_HUB_OFFLINE="1", HF_HOME=str(ROOT / "models/hf"))
        from pocket_tts import TTSModel
        m = TTSModel.load_model(language="english_2026-10")
    else:
        from kokoro_onnx import Kokoro
        k = Kokoro(str(ROOT / "models/kokoro/model.onnx"), str(ROOT / "models/kokoro/voices.npz"))
    for v in FRESH if fresh else HELD if held else TUNE:
        state = m.get_state_for_audio_prompt(v) if held else None
        for kind, texts in (("pos", POS), ("neg", NEG)):
            for i, t in enumerate(texts):
                x, sr = ((km.generate(t, voice=v), km.sample_rate) if fresh else (m.generate_audio(state, t).numpy(), m.sample_rate) if held
                         else k.create(t, voice=v, lang="en-us"))
                save(kind, f"{v}_{i}", np.asarray(x, np.float32), sr)


def load(path):
    x, sr = sf.read(path, dtype="float32")
    if x.ndim > 1:
        x = x.mean(1)
    if sr != 16000:
        x = np.interp(np.arange(0, len(x), sr / 16000), np.arange(len(x)), x).astype(np.float32)
    return x


def run():
    import subprocess
    sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "bench")]
    import parakeet_server as pk, wake_kws as kws
    rec, spotter = pk.load(), kws.load()
    rng = np.random.default_rng(0)

    def clips(kind, names, snr=None):
        out = [load(p) for p in sorted((OUT / kind).glob("*.wav")) if p.stem.rsplit("_", 1)[0] in names]
        return out if snr is None else [c + rng.standard_normal(len(c)).astype(np.float32) * (np.sqrt(np.mean(c ** 2)) * 10 ** (-snr / 20))
                                        for c in out]

    def transcripts(audio):
        for c in audio:
            s = rec.create_stream()
            s.accept_waveform(16000, c)
            rec.decode_stream(s)
            yield s.result.text.replace("\n", " ")

    def by_text(audio):  # the matcher is the runtime's own
        r = subprocess.run([ROOT / "runtime/target/release/docket-voice-rd", "wake-match"], input="".join(t + "\n" for t in transcripts(audio)),
                           capture_output=True, text=True, check=True)
        return r.stdout.split().count("1")

    def by_kws(audio):
        return sum(kws.spot(spotter, c)["detected"] for c in audio)
    other = [load(p) for d in ("stt_controls", "stt_synth", "voices_raw", "replies") for p in sorted((ROOT / "samples" / d).rglob("*.wav"))]
    report = {"other_speech_and_assistant_audio": {"clips": len(other), "hours": round(sum(map(len, other)) / 16000 / 3600, 3)}}
    for label, hit in (("parakeet_text_match", by_text), ("sherpa_kws", by_kws)):
        report["other_speech_and_assistant_audio"][label + "_false"] = hit(other)
        for split, names in (("tune", TUNE), ("held_out_then_tuned", HELD), ("fresh", FRESH)):
            r = report.setdefault(label, {}).setdefault(split, {})
            for snr in (None, 20, 10, 5):
                pos = clips("pos", names, snr)
                r[f"missed_{'clean' if snr is None else str(snr) + 'dB'}"] = f"{len(pos) - hit(pos)}/{len(pos)}"
            neg = clips("neg", names)
            r["false_near_miss"] = f"{hit(neg)}/{len(neg)}"
    (ROOT / "results/wake_eval.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    {"gen": gen, "gen-held": lambda: gen(True), "gen-fresh": lambda: gen(fresh=True), "run": run}[sys.argv[1]]()
