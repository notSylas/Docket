# voice-rd — isolated speech R&D harness (not part of Docket production)
Everything lives under `voice-rd/`. Heavy dirs (`models/`, `.venv*`, `build/`, `bin/`) are gitignored. No tokens are stored anywhere.

## Environments (CPU only)
* `.venv`        sherpa-onnx, onnxruntime, kokoro-onnx, jiwer, scipy, psutil
* `.venv-pocket` pocket-tts + CPU-only torch (`--extra-index-url https://download.pytorch.org/whl/cpu`)
* `.venv-qwen`   qwen-tts + CPU-only torch
* `build/whisper.cpp` (c331e9c) built with `cmake -DGGML_NATIVE=ON -DGGML_HIP=OFF -DGGML_VULKAN=OFF`; `bin/pocket-rust/` = official release v4.0.1 x86_64 (sha256 3bb8962b…)
* Models: `models/whisper`, `models/sherpa`, `models/kokoro` (+ `python tools/make_kokoro_voices.py models/kokoro`), `models/hf` (Pocket TTS no-voice-cloning repo, Qwen3-TTS)

## Reproduce (all offline once models are cached)
    bash bench/run_tts_independent.sh        # Kokoro + Pocket Python  -> results/tts_ind_*.jsonl     (REPEATS=4)
    bash bench/run_rust.sh                   # Pocket Rust cold/warm   -> results/tts_rust_*.jsonl
    bash bench/run_qwen.sh                   # Qwen3-TTS 0.6B on CPU   -> results/tts_ind_qwen_*.jsonl (~35 min)
    bash bench/run_concurrent.sh             # speech while qwen3:14b generates (local Ollama) -> results/llm_con_*.json, tts_con_*.jsonl
    bash bench/run_underrun.sh               # streaming underrun simulation
    .venv/bin/python -I bench/summarize_tts.py ; .venv/bin/python -I bench/summarize_rust.py ; .venv/bin/python -I bench/summarize_concurrent.py
    python tools/make_stt_synth_manifest.py && bash bench/run_stt.sh     # STT on synthetic manifest; swap in a real manifest (jsonl: id, wav, ref, numbers)
    .venv/bin/python -I bench/whisper_server_latency.py models/whisper/ggml-small.en.bin bench/manifests/synth.jsonl
    .venv/bin/python -I tools/roundtrip.py   # supplemental TTS round-trip
    bash tools/offline_check.sh              # inference inside an empty network namespace
    .venv/bin/python -I -m unittest discover -s tests -v    # normalization + parity tests
    .venv/bin/python -I tools/make_blind_set.py SEED ENGINE_DIRS SCRIPT_IDS   # anonymized listening set

Run benchmarks one at a time: they compete for CPU. Pocket TTS note: the official Rust v4.0.1 asset needs `--config <python pkg yaml> --voice <local .safetensors>` for the default `english_2026-10` model (see REPORT §8).
For real Indian-English accuracy, build a manifest from AI4Bharat Svarah after you accept its terms on Hugging Face yourself, then `bash bench/run_stt.sh bench/manifests/svarah_dev.jsonl`.
See `REPORT.md` for results, provenance/license matrix and limitations.

## Voice runtime and Docket integration (`runtime/`, see INTEGRATION.md)
    cd runtime && . ./env.sh && cargo test --release && cargo build --release
    demo/run.sh                          # push-to-talk demo on the scratch library
    bash demo/run-parity.sh              # typed vs spoken on the dev questions
    . demo/scratch-env.sh; ./build/docketd-target/release/docketd &     # then, with its PID in $!:
    ./runtime/target/release/docket-voice-rd cancel-test --daemon-pid $! --wav samples/questions/interest_jane.wav \
        --question "What Q3 revenue target does the board memo state?" --compute-question "What was total revenue in August 2025?" \
        --follow-up "What is the capital of Karnataka?" --repeats 3 --report results/docket_cancel.json

Voice quality, microphone diagnostics, recognizer comparison and the listening set: see VOICE_QUALITY.md (needs `bench/setup_voice_models.sh`).

## KIVON assistant (experimental)

Routing, wake phrase, web search and weather: see [KIVON.md](KIVON.md).
