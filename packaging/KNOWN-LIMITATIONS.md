# Known limitations (developer preview)

- Ollama and its two models are prerequisites and are not bundled.
- Encryption is optional and covers conversations, memory, reminders and records only, not documents or their index.
- Ubuntu 24.04 x86_64 only; X11/Wayland desktop required. No installer UI, no auto-update, no code signing. No internet lookup.
- The Python environment contains the CUDA runtime wheels that PyTorch pulls in (about 4 GB unpacked); the app does not require a GPU.
- Human keyboard-only and screen-reader validation has NOT been performed (automated keyboard/accessibility-tree checks only).
- Native file picker is an in-app browser; folders cannot be dropped.
- Document selection is not saved across restarts; at most 50 documents per question; document list pages are 50.
- Comparison completeness is a lexical/numeric check with one repair attempt; it can miss meaning errors and can over- or under-flag.
- Import copies files into Docket's folder; a failed import has no retry button.
- Large PDFs/scans are slow on CPU (analysis models run in-process).
- Not security-audited for untrusted multi-user machines: the local service listens only on a user-private Unix socket.
