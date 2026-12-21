# Magnitude compatibility on this workstation (local observations)

Release 0.3.41 Linux x64; publisher ed25519 signature verified; installed under `~/docket-m7-magnitude`, run only in a
bubblewrap sandbox. The vendor install script was read and never executed.

| Question | Result |
|---|---|
| Detects the RX 9070 XT | Yes, "Vulkan acceleration" |
| Runs without network | Yes, after one first run with network that fetched its engine (about 508 MB) from GitHub |
| Uses already downloaded Qwen4 GGUFs | Yes, with `models folders add` |
| Also lists Ollama's models | Yes; it reads `/usr/share/ollama` (read-only in the sandbox) |
| Qwen4 IQ3_XXS answers | Yes, through `/inference/v1/chat/completions` with a JSON schema |
| Streams experts | Yes. Its log places a partial expert bank (1,827 slots) because weights plus state exceed the card |
| Request shape | Rejects `reasoning_effort` together with `chat_template_kwargs`; "off" is `none` |
| Host header | Only loopback names accepted while network access is off |

Deviations for the experiment: auto-update off; API key off, inside a sandbox whose only exit was a unix socket in a
0700 folder; no telemetry variables set.

Not tried: its drafter settings, context settings, memory limits, tool calling, cancellation, its desktop app.
