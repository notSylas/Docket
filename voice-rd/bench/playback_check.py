"""Is the voice damaged between the synthesizer and the loudspeaker? Plays through the runtime into a temporary silent
sink, records what arrives, and compares it with the engine's own WAV. No sound is made; the sink is removed after."""
import io, json, pathlib, socket, subprocess, sys, time, urllib.parse, urllib.request

import numpy as np, soundfile as sf
from scipy.signal import correlate, resample_poly

ROOT = pathlib.Path(__file__).resolve().parents[1]
TEXT = "Actual Marigold Chai revenue in July was four thousand seven hundred twenty-five. The sources are on your screen."
out = ROOT / "samples/playback_check"
out.mkdir(parents=True, exist_ok=True)


def pactl(*a):
    return subprocess.run(["pactl", *a], capture_output=True, text=True, check=True).stdout.strip()


module = pactl("load-module", "module-null-sink", "sink_name=docket_voice_probe", "sink_properties=device.description=DocketProbe")
try:
    rec = subprocess.Popen(["parecord", "--device=docket_voice_probe.monitor", "--rate=48000", "--channels=1", "--file-format=wav", str(out / "arrived.wav")])
    time.sleep(0.5)
    env = {**__import__("os").environ, "PULSE_SINK": "docket_voice_probe"}
    subprocess.run([str(ROOT / "runtime/target/release/docket-voice-rd"), "say", TEXT, "--answerer", "ollama", "--gain", "1.0",
                    "--stt-check", "off", "--speaker", "DocketProbe"], cwd=ROOT, env=env, check=True, capture_output=True)
    time.sleep(4)
    rec.terminate()
    rec.wait()
finally:
    pactl("unload-module", module)

# the engine's own output for the same words, same binary, config and voice as the runtime
tts = next((ROOT / "bin/pocket-rust").glob("pocket-tts-*"))
config = next((ROOT / ".venv-pocket/lib").glob("python*")) / "site-packages/pocket_tts/config/english_2026-10.yaml"
snap = next((ROOT / "models/hf/hub/models--kyutai--pocket-tts-without-voice-cloning/snapshots").glob("a7056f5*"))
with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
server = subprocess.Popen([str(tts / "pocket-tts"), "serve", "--host", "127.0.0.1", "--port", str(port), "--config", str(config),
                           "--default-voice", str(snap / "languages/english_2026-10/embeddings/marius.safetensors")],
                          env={**__import__("os").environ, "HF_HOME": str(ROOT / "models/hf"), "HF_HUB_OFFLINE": "1"},
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    for _ in range(200):
        try:
            data = urllib.request.urlopen(f"http://127.0.0.1:{port}/tts", urllib.parse.urlencode({"text": TEXT}).encode(), timeout=60).read()
            break
        except OSError:
            time.sleep(0.1)
finally:
    server.kill()
# the stream's WAV header carries a placeholder length: read the samples after the data chunk header
rate = int.from_bytes(data[24:28], "little")
direct = np.frombuffer(data[data.index(b"data") + 8:][: (len(data) // 2) * 2 - 44], dtype="<i2").astype(np.float32) / 32768
sf.write(out / "direct.wav", direct, rate)

a = resample_poly(direct, 48000, rate)
b = sf.read(out / "arrived.wav", dtype="float32")[0]
lag = int(np.argmax(correlate(b, a, mode="full", method="fft"))) - (len(a) - 1)
seg = b[max(lag, 0): max(lag, 0) + len(a)]
a = a[:len(seg)]
gain = float(np.dot(seg, a) / np.dot(a, a))
resid = seg - gain * a
db = lambda x: round(float(20 * np.log10(max(np.sqrt(np.mean(x ** 2)), 1e-9))), 1)
corr = float(np.corrcoef(a, seg)[0, 1])
print(json.dumps({"direct_rate": rate, "direct_seconds": round(len(direct) / rate, 2), "compared_seconds": round(len(a) / 48000, 2),
                  "level_gain": round(gain, 3), "correlation": round(corr, 4), "signal_to_difference_db": round(db(gain * a) - db(resid), 1),
                  "clipped_samples": int((np.abs(seg) >= 0.999).sum())}))
