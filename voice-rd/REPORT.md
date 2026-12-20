# Docket Live — Speech Model Comparison (Phase 0, isolated R&D)

Machine: Ryzen 9 9950X3D (32 threads), 30 GB RAM, RX 9070 XT 16 GB, Ubuntu 24.04. All speech inference ran **on CPU**. `qwen3:14b` via Ollama ran on the GPU
(51.5 tok/s alone, 11.07 GB VRAM). Nothing here is integrated into Docket. Dates of runs: 2026-12-15/16.

**Status: provisional.** The blind-listening set is built but **not yet scored by a human**, Indian-English STT accuracy is **unmeasured** (Svarah is gated, no token), and the
STT accuracy data is synthetic speech only. No final model is selected by this report.

## 1. TTS — measured (warm, 16 identical scripts, normalized text; raw rows in `results/`)

| engine (CPU) | first audio p50 / p95 ms | RTF p50 | CPU cores | peak RSS MB | cancel→stop |
|---|---|---|---|---|---|
| Pocket TTS **Rust** 1.9M | 3 / 4 | 0.009 | 3.8 | 319 | next request 24 ms |
| Pocket TTS **Rust** 6.9M | 6 / 7 | 0.018 | 3.9 | 393 | 32 ms |
| Pocket TTS **Rust** 18.2M | 9 / 10 | 0.020 | 4.2 | 516 | 17 ms |
| Pocket TTS **Rust** default (219 MB) | 34 / 39 | 0.093 | 4.7 | 798 | 35 ms |
| Pocket TTS Python 1.9M / 6.9M / 18.2M / default | 9 / 16 / 25 / 83 | 0.024 / 0.037 / 0.055 / 0.167 | ~1.7 | 666 / 937 / 797 / 1088 | 5–22 ms |
| Kokoro quantized (`af_heart`) | 615 / 2390 | 0.081 | 7.8 | 1244 | **1.8 s** (cannot interrupt an in-flight chunk) |
| Kokoro FP32 (`af_heart`) | 612 / 2087 | 0.080 | 7.8 | 1458 | 1.6 s |
| Qwen3-TTS 0.6B CustomVoice (`Ryan`) | **21,718 / 39,634** | **2.77** | 8.0 | 5752 | **43.6 s** |

Notes: Rust first-audio = first PCM bytes of the HTTP stream (server warm); Python = first chunk of `generate_audio_stream`. Cold CLI start (Rust, model in page cache): 0.37–0.89 s.
Kokoro emits whole phonemized chunks (~a sentence), so first audio is bounded by the first sentence length; clause-level pre-splitting would likely cut p95 but was **not measured**.
Qwen3-TTS: the official `qwen-tts` package has no streaming API (first audio = first sentence, synthesized sentence by sentence) and cannot cancel mid-generation. It is **slower than real time on CPU** and is not a CPU candidate. The 1.7B and any GPU run were deferred as instructed.

**Concurrent with qwen3:14b generating** (`results/concurrent_summary.md`): LLM throughput changed by −0.3 % to −1.4 % for every CPU speech workload; VRAM rose ≤0.15 GB
(speech never touched the GPU). Speech latency under load was within ~5–15 % of idle (Kokoro first audio 638 ms vs 612; Pocket Rust 18M 9 ms; Pocket default Python 87 vs 83 ms).
**Underruns**: a playback simulation over real chunk-arrival times (5 scripts incl. 24–41 s answers; 0 / 300 ms / 1 s prebuffer) showed **0 underruns** for Kokoro and Pocket Python 1.9M/18M/default, idle and under LLM load
(`results/underrun_*.jsonl`). This is a simulation, **not** a real audio-device test.

## 2. TTS — round-trip transcription (supplemental, NOT a speech grade; `results/roundtrip_summary.md`)
Whisper small.en re-transcribed each sample. Word error vs the source text: Pocket Rust 6.9M 0.065, Rust default 0.070, Python default 0.076, 18M 0.084–0.096, Qwen 0.084, Kokoro 0.129–0.132, **Pocket 1.9M 0.126–0.140** (6 omitted words vs 0–2 for the larger Pocket models).
Kokoro's higher figure includes inserted/omitted words around currency phrases; needs listening to confirm. All engines "missed" the same Indian-grouped amounts because my scorer does not merge "12 lakh 34,567" — a **scoring artifact, not a TTS difference**.
The listening set (`samples/blind/`, 49 anonymized loudness-matched clips, 7 candidates × 7 scripts, `scoring_sheet.csv`, key in `KEY.json`) is waiting for a human. **Do not open KEY.json before scoring.**

## 3. STT — measured on **synthetic** clean speech only (33 clips incl. JFK; `results/stt_synth_summary.md`)
| system | WER | number recall | negation kept | final latency p50 (warm) | RSS MB |
|---|---|---|---|---|---|
| Whisper base.en | 0.098 | 0.865 | 1.00 | 0.20 s | 413 |
| Whisper small.en | 0.105 | 0.878 | 0.97 | 0.66 s | 827 |
| Whisper small (multilingual) | 0.108 | 0.878 | 0.97 | (CLI 0.91 s) | – |
| Whisper large-v3-turbo | 0.101 | 0.892 | 0.97 | 2.9 s | 1989 |
| Zipformer 2023-06-26 (streaming) | 0.240 | 0.851 | 1.00 | 0.013 s after last audio; first partial at 0.8 s of audio | – |
| Zipformer 20M | 0.316 | 0.838 | 0.94 | 0.006 s | – |
| Hybrid (Zipformer partials → Whisper small.en final) | 0.105 | 0.878 | 0.97 | 0.9 s (CLI) | – |

* The hybrid's final text **is** Whisper's, so it adds **live partials but no measurable accuracy gain**. Not adopted on this evidence.
* **Indian-term hazard:** Whisper and Zipformer write *lakh* as "lack" and *paise* as "pays"; Whisper `--prompt` vocabulary biasing did **not** fix this (WER got worse on base.en). Critical Indian amounts need deterministic downstream handling or a better test of real Indian-English speech.
* Synthetic TTS speech is clean and flatters every recognizer: these numbers are an upper bound. WER differences of ~0.01 between Whisper sizes are not meaningful with n=33.
* **Not measured:** Indian-English accuracy (Svarah 401 without a token), speaker diversity, noisy/far-field audio, endpoint latency summary (recorded in rows, not analysed), live microphone capture, AEC.

## 4. Deterministic speech normalization (`tools/speech_norm.py`, 7 tests)
Produces a spoken rendering only (verified answer text is never altered). Handles Indian/international numbering, ₹/Rs/$/€ incl. paise, percentages, dates (day-first ambiguity is **flagged, not guessed**), FY ranges, units, technical vocabulary. `verify()` re-parses the spoken words back to numbers; any mismatch, leftover digit, or uncovered numeric token **fails closed** (the caller must not speak). Two real defects were found and fixed during the run (inverse-parser scale handling; technical identifiers like `Qwen3`). Parity contract: `tools/parity.py` (gates G1–G10: intent, entities, periods, operands, calculation, citations, abstention, negation, spoken-text issues, authorization scope; voice presenting an unverified calculation fails) with 7 tests. These are contracts/prototypes, not wired to Docket.

## 5. Offline operation (`results/offline_check.txt`)
Whisper.cpp, Zipformer, Kokoro, Pocket (Python and Rust) and Qwen3-TTS all ran inside an empty network namespace (`unshare -rn`, no interface, `curl` fails) with `HF_HUB_OFFLINE=1`. Setup (downloads) is the only networked step.

## 6. Licensing / provenance matrix (not legal advice; "unverified" = not confirmed from a primary source here)
| component | code | weights | training data / voice provenance | notes |
|---|---|---|---|---|
| whisper.cpp + Whisper weights | MIT | MIT (ggml conversions) | web-scale audio, not itemized by OpenAI → **not "open data"** | |
| sherpa-onnx | Apache-2.0 | Zipformer: Apache-2.0 | 2023-06-26: LibriSpeech via icefall (card link); 20M: unverified | |
| Silero VAD (ONNX file) | MIT | MIT | not itemized | used by sherpa; not benchmarked |
| Kokoro-82M | `kokoro-onnx` MIT; `misaki` G2P Apache-2.0 | Apache-2.0 | card: permissive/public-domain/CC-BY audio **plus synthetic audio from closed TTS providers** (provider terms unverified); voice-pack provenance unverified | **GPL pull-in:** `kokoro-onnx` depends on `phonemizer` (GPL-3.0) and bundles `espeak-ng` (GPL-3.0, `libespeak-ng.so`) via `espeakng-loader` (MIT wrapper) |
| Pocket TTS (Python) | MIT | **CC-BY-4.0** (attribution required) | model card does not itemize training data (consult paper; unverified) | official repo is gated; the **no-voice-cloning repo is public** (same model files, pinned revision `a7056f50…`) and is what was used |
| Pocket TTS Rust binary v4.0.1 | MIT (bundled LICENSE); built on `xn-ptts` Apache-2.0 | same | same | asset is named 3.3.0; default-model revision pin is stale (see §8) |
| Pocket voices used | – | `marius`, `javert`: **CC0** (voice donations). `anna`,`charles`,`george`,`jane`: **CC-BY-4.0** (VCTK; "enhanced" with ai-coustics, extra terms not stated) | **Excluded:** `cosette` (Expresso, non-commercial), `jean` (EARS, unverified), `alba`, voice-zero set (unverified), cloned voices | benchmark used `marius` (CC0) and `jane` (CC-BY) |
| Qwen3-TTS 0.6B CustomVoice | Apache-2.0 | Apache-2.0 | not disclosed on the card; built-in speakers (`Ryan`, …) have **unverified provenance** | benchmark comparator only |

**GPL/Kokoro:** GPL permits commercial use; the question is obligations. Distributing `espeak-ng` (the `.so` and data) requires GPL-3.0 compliance for that component (license text, corresponding source offer). Whether *Docket's own code* becomes subject to GPL depends on how it is combined: in-process linking/import of GPL code (as `phonemizer` does) is the contested case; running G2P as a separate arm's-length process, or replacing it with `misaki` (Apache-2.0; its espeak fallback is optional) avoids the question. Needs counsel before any redistribution; **not resolved here**. Pocket TTS and Whisper paths have no GPL dependency.
**"Strict open-source AI" claim:** none of these should be described that way on the strength of downloadable weights; training data for Whisper, Kokoro (synthetic part), Qwen3-TTS and Pocket TTS is not fully itemized/available.

## 7. Provisional recommendation (to be confirmed by listening + real Indian-English STT)
* **TTS primary candidate: Pocket TTS via the official Rust binary**, default 219 MB model (best round-trip fidelity of the Pocket sizes, 34 ms first audio, RTF 0.093, 0.8 GB, 35 ms to be free after an abort) with the **6.9M** model as the low-latency/low-memory option; **do not use 1.9M** (omits words). Voices limited to CC0/CC-BY set; attribution notices required.
* **TTS fallback: Kokoro quantized** (more mature voices, RTF 0.08) — but 0.6 s median / 2 s p95 first audio, no fast interruption, and the GPL/espeak question above.
* **Qwen3-TTS 0.6B: reject for the CPU-first architecture** (RTF 2.77, 5.7 GB, no local streaming, no cancel). Re-evaluate only on GPU, which needs ROCm PyTorch (not installed) and 2.5 GB VRAM of the ~5 GB left beside qwen3:14b.
* **STT primary candidate: Whisper small.en via whisper.cpp server** (0.66 s warm per ~10 s clip, 0.8 GB); base.en as a fast fallback (0.2 s). Large-v3-turbo showed no measurable gain at 4× the latency. **Streaming Zipformer only as an optional partial-transcript display**, never as the source of record.
* **Runtime shape:** native processes (whisper.cpp server + Pocket Rust server) behind one local audio service; speech never shares the GPU. Runtime consolidation under sherpa-onnx/Rust bindings was **not demonstrated**: sherpa ran Zipformer in Python only; Kokoro-in-sherpa and sherpa Rust bindings were not benchmarked; I found no evidence (unverified) that sherpa supports Pocket TTS.

## 8. Known limitations / open items
1. No human has scored the 49 blind clips — naturalness, expressiveness, rhythm, pronunciation are **unjudged**.
2. Indian-English STT accuracy unmeasured. Needs Svarah (accept CC-BY-4.0 terms on HF with your account; read token; ≈1.1 GB; I will only read it from a local path) or your own recordings.
3. No microphone→transcript demo, no CPAL capture, no AEC/barge-in test, no real playback-device glitch test.
4. Official Rust asset v4.0.1 pins revision `a3055dcb…` that lacks `english_2026-10` voice embeddings; worked around with `--config` + local voice file. Upstream issue worth reporting.
5. Kokoro first-audio p95 is chunk-size bound; clause pre-splitting untested. Kokoro and Pocket use different voices, so quality comparisons are confounded with voice.
6. Qwen3-TTS measured with a sentence-by-sentence workaround; its `do_sample=True` output is stochastic.
7. Synthetic-speech STT numbers are an optimistic ceiling; n is small.
8. Datasets/models not touched: sealed qualification questions, Docket production code, existing intelligence R&D.
