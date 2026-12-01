# Requirements and Open Questions

Status: first written 2026-11-15 from decisions made in conversation and from measurements in docs 08, 18, 19, 20 and 22. Tags: **Decided** (the user chose it), **Measured** (we have a number), **Open** (nobody knows yet).

## 1. What Docket is for

A local-first application that answers questions about a person's own documents and cites every claim. Nothing about the documents or the questions leaves the machine. The first users are the owner's own team at vedya.ai, each with a private library on their own machine.

## 2. Requirements

| # | Requirement | Status |
| --- | --- | --- |
| R1 | Every answer cites the exact passage it came from, and a citation that is not real evidence is rejected. | Decided, implemented |
| R2 | When the evidence is not enough, say so; do not guess. But do not refuse when the answer is in the library (wrongful "I don't know" is a measured failure, not a safe default). | Decided |
| R3 | Strictly local models. One answer model: `qwen3:14b`. The bake-off is closed unless the user reopens it. | Decided 2026-11-08 |
| R4 | Library size target: one person, 100-500 GB of PDFs, Word, Excel and similar. | Decided as a planning target; whether such a library exists today is Open |
| R5 | Each person's library is private. No shared libraries or ACLs in the first release. A personal mailbox is never exposed team-wide. | Decided |
| R6 | Connectors only read. Gmail over IMAP is built (read-only, app password). Microsoft 365 is blocked on vedya.ai IT and out of scope for now. | Decided |
| R7 | Desktop application in Rust (no Tauri). The Python engine runs as a worker until a piece is replaced with no accuracy loss on the gold sets. `rust-app` is the mainline branch. | Decided 2026-11-10 |
| R8 | Actions on the user's behalf (sending, deleting, editing) only with explicit approval. | Decided, not built |
| R9 | Deleted, superseded and disconnected content never appears in an answer. | Decided, implemented for sources; version families are partial |
| R10 | The user's real data (`~/.local/share/docket`) is never touched by tests or experiments. Scratch directories only. | Decided |

## 3. Quality targets

These are targets, not promises. Every number below was measured with the qwen3:14b answer model.

| Set | Today (flags off) | Today (document layer on) | Target |
| --- | --- | --- | --- |
| Original 33-question gold | 31/33, 0 wrongful abstention | 30/33, 0 wrongful abstention | at least 31/33, 0 wrongful abstention |
| CUAD contracts (34 questions) | 73.5%, 20.2% wrongful abstention | 82.4%, 13.1% | at least 82%, wrongful abstention below 10% |
| G6 cross-file synthetic | 29/29 (30b judge) | not re-run | no regression |
| FinQA numbers | 52.9% (earlier build) | not re-run | Open |
| MuSiQue multi-hop | 46.7% (earlier build) | not re-run | Open; likely limited by the 14b model's reasoning |

Judge: `qwen3:14b` alone. The 30b judge does not fit in 16 GB of VRAM and crashed the GPU driver once (see doc 09). Scores from the 30b judge and the 14b judge are not directly comparable, so a before/after comparison must use one judge for both sides.

Speed target: median answer under 12 seconds on the reference machine with a free GPU. Measured median is 8 to 11 seconds. Tail latency (p90) has been contaminated by other programs sharing the GPU and is Open until re-measured on a clean GPU.

## 4. Open questions

1. **Does the 100-500 GB library exist?** If yes, a metadata-only inventory (file counts, sizes, types) decides the real first-index time. Until then the time to first full index is unknown.
2. **How does accuracy decay as the library grows?** The reduced CUAD scale curve (12, 50, 200 contracts) is the first measurement. No scale test has been run end to end.
3. **Is the 14b model the accuracy ceiling for multi-hop questions?** Evidence so far says yes. A deeper mode with a larger model would need more than 16 GB of VRAM, or a smaller quantisation.
4. **Real documents.** All public and synthetic sets are proxies. A private evaluation set built from colleagues' own documents is the only true test (doc 20 section 4.3: they run it locally and share only aggregate scores).
5. **Hardware floor for colleagues.** Unknown until measured on a second machine (doc 09).
6. **Gmail beyond IMAP.** A global "link your account" product needs Google's restricted-scope verification. Deferred.
7. **Microsoft 365.** Blocked on vedya.ai IT.
8. **Reference mode.** Whether Docket should stop copying every original file into its store (disk at least equals the source library today).

## 5. Out of scope for the first release

Shared team libraries, cloud hosting, voice, autonomous agents, Windows and macOS builds, and any model other than the locked answer model.

## 6. How this document is kept honest

A requirement moves from Open to Decided only when the user says so. A number moves into section 3 only when a gold-set run produced it, with the judge named. Anything else stays in section 4.
