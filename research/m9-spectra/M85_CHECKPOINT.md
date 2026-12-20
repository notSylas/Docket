# M8.5 checkpoint

Local commits on `feat/m85-convergence` (not pushed, no attribution lines):

| commit | content |
|---|---|
| `4465c8ba94a92daece25f625ab719410269dd53a` | kernel |
| `4e68ecd457fd45ec94cb0b16180a9ccb99395a56` | table precision fix and its test |
| `495403d45510b3f25033e2a4ca669c70ec653b81` | inference provider (`app/inference`) and `research/m85-convergence` |

43 files, +5715 / −69. Before committing, the tracked diff and key files matched the recorded M8.5 hashes; secret scan clean; only synthetic `.example` addresses; no links or binaries.
M8.5 documents still say "uncommitted": they are the historical record. M8.5 contains no voice code change (the interruption change was reverted).

M9 work is on `feat/m9-spectra` in `Local_Agent-spectra`, **uncommitted**. The original tree (`d030b20`) was not modified.

## Five M8.5 defects, fixed in M9
| defect | fix | verified |
|---|---|---|
| "say that shorter" not supported | `rephrase`: rewrites a general reply from its own words; new figures are refused; mail, file and action replies repeat exactly | scripted test, real model |
| stale action preview after a correction | "moves to" recognised as a change; footer date follows the latest message; a waiting draft or send is re-proposed | scripted test (several corrections; only the last can be sent) |
| task-status question routed elsewhere | `describe_pending` covers unfinished tasks; no phrase list | scripted test, real model |
| partly shared name opens one source silently | asks between library, workspace and mail candidates, reading names only | scripted test, real model |
| "stopped speaking" not a stop | whole spoken utterance only | scripted test, real model, recorded audio |
