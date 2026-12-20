# exec()'d by tts_worker.py: defines stream(text, cancel_evt), SR, load_s. Runs in .venv-qwen (CPU torch).
import re, glob, torch
torch.set_num_threads(a.threads)
from qwen_tts import Qwen3TTSModel
_snap = sorted(glob.glob(str(ROOT / "models/hf/hub/models--Qwen--Qwen3-TTS-12Hz-0.6B-CustomVoice/snapshots/*")))[-1]
_m = Qwen3TTSModel.from_pretrained(_snap, device_map="cpu", dtype=torch.float32)
load_s = time.perf_counter() - t0
SR = 24000
def _sentences(t):
    return [x for x in re.split(r"(?<=[.!?])\s+", t.strip()) if x]
def stream(text, cancel_evt):
    # The local qwen-tts package has no streaming API: we synthesize sentence by sentence (the first
    # sentence defines 'first playable audio'). Cancellation can only take effect BETWEEN sentences.
    global SR
    for sent in _sentences(text):
        if cancel_evt.is_set(): return
        wavs, sr = _m.generate_custom_voice(text=sent, speaker=a.voice, language="English", do_sample=True)
        SR = sr
        yield np.asarray(wavs[0], dtype=np.float32).reshape(-1)
