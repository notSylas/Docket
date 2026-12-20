"""Conversation listening set (2026-12-18): eight realistic spoken replies, normalised exactly as the runtime does.

  gen ENGINE VOICE   (run with that engine's venv)  -> samples/voices_raw/<engine>-<voice>/*.wav + timing.json
  blind SEED         -> samples/voice_blind/<n>/<letter>.wav, KEY.json (do not open first), scores.csv
ENGINE: pocket | kokoro | kokoro-int8 | kitten-mini | chatterbox-nano | chatterbox-turbo | qwen"""
import json, pathlib, random, shutil, sys, time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
TEXTS = {
    "s1_greeting": "Hi, I'm Kivon. I'm here whenever you need me. What would you like to look at?",
    "s2_short_fact": "The notice period in the supplier agreement is forty-five days.",
    "s3_financial": "April's revenue was 11,200 dollars, which is 750 dollars higher than March's. Costs rose by 300 dollars over the same months, so the gap between them widened a little.",
    "s4_summary": "The staff handbook covers working hours, paid leave and the notice period. Staff get twelve days of paid leave a year, and either side can end the agreement with forty-five days' notice.",
    "s5_clarify": "Just to be sure, did you mean March, or May?",
    "s6_apology": "Sorry, I didn't catch that. Could you say it once more?",
    "s7_proactive": "That's the figure from the sales report. I can also compare it with March, if you'd like.",
    "s8_long": "Here's how it works out. Revenue was 10,450 dollars in March and 11,200 dollars in April, so April was 750 dollars higher. Costs were 6,500 dollars in March and 6,800 dollars in April. That leaves a margin of 3,950 in March and 4,400 in April, so profit grew faster than costs.",
}


def engine(name: str, voice: str):
    """-> (synth(text) -> float32 array, sample_rate)"""
    import numpy as np
    if name == "pocket":
        from pocket_tts import TTSModel
        m = TTSModel.load_model(language="english_2026-10")
        st = m.get_state_for_audio_prompt(voice)
        return lambda t: m.generate_audio(st, t).numpy().astype(np.float32), m.sample_rate
    if name.startswith("kokoro"):
        from kokoro_onnx import Kokoro
        k = Kokoro(str(ROOT / f"models/kokoro/{'model_quantized' if name.endswith('int8') else 'model'}.onnx"), str(ROOT / "models/kokoro/voices.npz"))
        return lambda t: np.asarray(k.create(t, voice=voice, lang="en-us")[0], np.float32), 24000
    if name == "kitten-mini":
        from kittenml.kittentts2_tiny import KittenTTS2Tiny
        d = ROOT / "models/kitten2-mini"
        m = KittenTTS2Tiny.__new__(KittenTTS2Tiny)
        m._resolved = (str(d), None, json.loads((d / "config.json").read_text()))
        m.__init__(str(d))
        return lambda t: m.generate(t, voice=voice), m.sample_rate
    if name == "qwen":
        import torch
        from qwen_tts import Qwen3TTSModel
        torch.set_num_threads(8)
        snap = sorted((ROOT / "models/hf/hub/models--Qwen--Qwen3-TTS-12Hz-0.6B-CustomVoice/snapshots").iterdir())[-1]
        m = Qwen3TTSModel.from_pretrained(str(snap), device_map="cpu", dtype=torch.float32)
        return lambda t: np.asarray(m.generate_custom_voice(text=t, speaker=voice, language="English", do_sample=True)[0][0], np.float32), 24000
    if name.startswith("chatterbox"):
        import torch
        sys.path.insert(0, str(next((ROOT / "build/chatterbox-src").iterdir()) / "src"))
        from chatterbox.tts_turbo import ChatterboxTurboTTS
        torch.set_num_threads(8)
        nano = name.endswith("nano")
        m = ChatterboxTurboTTS.from_local(ROOT / f"models/{name}", "cpu", nano=nano)
        if voice != "builtin":
            m.prepare_conditionals(str(ROOT / f"models/voice_refs/{voice}.wav"))
        return lambda t: m.generate(t).squeeze(0).numpy().astype(np.float32), m.sr
    raise SystemExit(f"unknown engine {name}")


def gen(name: str, voice: str):
    import soundfile as sf
    from norm_worker import handle
    out = ROOT / "samples/conversation_raw" / f"{name}-{voice}"
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    synth, rate = engine(name, voice)
    timing = {"load_s": round(time.perf_counter() - t0, 1), "rows": {}}
    synth("Warming up.")
    for key, text in TEXTS.items():
        said = handle({"op": "tts", "text": text})["spoken"]
        assert said, f"{key} is not speakable"
        t0 = time.perf_counter()
        audio = synth(said)
        dt = time.perf_counter() - t0
        sf.write(out / f"{key}.wav", audio, rate, subtype="PCM_16")
        timing["rows"][key] = {"synth_s": round(dt, 2), "audio_s": round(len(audio) / rate, 2), "rtf": round(dt / (len(audio) / rate), 3), "said": said}
    (out / "timing.json").write_text(json.dumps(timing, indent=1))
    print(name, voice, "load", timing["load_s"], "s; rtf", [r["rtf"] for r in timing["rows"].values()])


def blind(seed: int):
    import numpy as np, soundfile as sf
    raw, out = ROOT / "samples/conversation_raw", ROOT / "samples/conversation_blind"
    voices = sorted(p.name for p in raw.iterdir() if (p / "timing.json").exists())
    random.Random(seed).shuffle(voices)
    codes = {v: f"V{i + 1:02d}" for i, v in enumerate(voices)}
    shutil.rmtree(out, ignore_errors=True)
    for v, code in codes.items():
        (out / code).mkdir(parents=True)
        for key in TEXTS:
            x, sr = sf.read(raw / v / f"{key}.wav", dtype="float32")
            # equal loudness, so the louder voice does not win on loudness
            x = x * 10 ** ((-23 - 20 * np.log10(max(np.sqrt(np.mean(x[np.abs(x) > 0.01] ** 2)), 1e-6))) / 20)
            sf.write(out / code / f"{key}.wav", np.clip(x, -0.99, 0.99), sr, subtype="PCM_16")
    (out / "KEY.json").write_text(json.dumps({c: v for v, c in codes.items()}, indent=1))
    (out / "scores.csv").write_text("voice,natural_1to5,clear_1to5,pronunciation_1to5,pace_rhythm_1to5,tiring_to_listen_to_yn,would_use_yn,notes\n" + "".join(f"{c},,,,,\n" for c in sorted(codes.values())))
    print(len(voices), "voices ->", out)


if __name__ == "__main__":
    {"gen": lambda: gen(sys.argv[2], sys.argv[3]), "blind": lambda: blind(int(sys.argv[2]))}[sys.argv[1]]()
