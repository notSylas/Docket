#!/bin/sh
# EXPERIMENTAL TinyASR probe (not part of Docket or KIVON). Fetches the pinned upstream source (Apache-2.0) and the
# English model into ./vendor and ./models (both ignored by git), then builds. About 40 MB of downloads.
#   sh setup.sh
#   target/release/tinyasr-probe serve  models/en-ru-uk.tzf models/silero_vad.onnx en 4 8790    # POST /inference, loopback
#   KIVON live previews (off unless asked): DOCKET_VOICE_PREVIEW=tinyasr, or docket-voice-rd ... --partials on --stream-stt tinyasr
#   target/release/tinyasr-probe stream models/en-ru-uk.tzf models/silero_vad.onnx en 4 a.wav   # live pass, paced in real time
#   target/release/tinyasr-probe lid    tinylid.bin models/silero_vad.onnx en,hi,kn 0 a.wav     # which language
# WAV input: 16 kHz mono 16-bit. TINYASR_CONTEXT="Name|Other name" biases "serve" towards those words.
# Other languages: add models/<file>.tzf.gz to the sparse list below (e.g. hi-mr-ur, ta-te-kn-ml, tinylid.bin.gz).
set -eu
cd "$(dirname "$0")"
REV=82df8aaa266baacd80f54f80459028dd24e55b31
if [ ! -d vendor/tinyasr/.git ]; then
    git init -q vendor/tinyasr
    git -C vendor/tinyasr remote add origin https://github.com/dkaraush/tinyasr.git
    git -C vendor/tinyasr sparse-checkout set --no-cone '/src/' '/include/' '/Cargo.toml' '/LICENSE' \
        '/models/en-ru-uk.tzf.gz' '/models/silero_vad.onnx.gz'
fi
git -C vendor/tinyasr fetch -q --depth 1 --filter=blob:none origin "$REV"
git -C vendor/tinyasr checkout -q "$REV"
mkdir -p models
for f in en-ru-uk.tzf silero_vad.onnx; do gzip -dc "vendor/tinyasr/models/$f.gz" > "models/$f"; done
cargo build --release
