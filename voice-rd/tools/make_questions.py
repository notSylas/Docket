"""Synthetic spoken questions for pipeline timing (NOT an accuracy set). Voices: CC-BY VCTK jane/george."""
import pathlib, numpy as np, soundfile as sf
from pocket_tts import TTSModel
OUT = pathlib.Path(__file__).resolve().parents[1] / "samples/questions"; OUT.mkdir(parents=True, exist_ok=True)
Q = {"capital": "What is the capital of Karnataka?",
     "gst": "Can you explain what a G S T invoice is?",
     "interest": "What is eighteen percent of five lakh rupees?",
     "negation": "Why should a contract not be signed without reading it?",
     "plan": "Give me two tips for planning my week.",
     "long": "I have a meeting on the third of March and I still have not finished the budget review, what should I do first?"}
m = TTSModel.load_model(language="english_2026-10")
states = {v: m.get_state_for_audio_prompt(v) for v in ("jane", "george")}
for i, (name, text) in enumerate(Q.items()):
    v = ("jane", "george")[i % 2]
    a = m.generate_audio(states[v], text).numpy().astype(np.float32)
    sf.write(OUT / f"{name}_{v}.wav", a, m.sample_rate, subtype="PCM_16")
    print(name, v, round(len(a) / m.sample_rate, 2), "s")
