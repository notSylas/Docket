"""Synthetic readings of the control sentences (Kitten mini voices, then Pocket/Kokoro voices via their venvs)."""
import pathlib, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "bench"))  # appended: bench/concurrent.py would shadow the stdlib
sys.path.insert(0, str(ROOT / "tools"))
import soundfile as sf
from norm_worker import handle
from voice_set import engine

for name, voice in [tuple(a.split(":")) for a in sys.argv[1:]]:
    synth, rate = engine(name, voice)
    out = ROOT / "samples/stt_controls" / f"{name}-{voice}"
    out.mkdir(parents=True, exist_ok=True)
    for i, line in enumerate((ROOT / "bench/stt_controls.txt").read_text().splitlines(), 1):
        said = handle({"op": "tts", "text": line})["spoken"] or line
        sf.write(out / f"{i:02d}.wav", synth(said), rate, subtype="PCM_16")
    print(out)
