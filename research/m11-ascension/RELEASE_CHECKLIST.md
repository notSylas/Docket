# Release checklist

| Item | State |
|---|---|
| Deterministic suites pass | yes |
| One launcher: start, stop, status, diagnose, chat, voice | yes (desktop window start not clicked through by a person) |
| Failed start leaves nothing and says why | yes |
| Backup and restore rehearsed on synthetic data | yes |
| No unapproved effect in evaluation | yes |
| 85% held-out semantic objective | **no (56% of utterances)** |
| 90% resource selection | **not measured separately**; the held-out routing misses suggest it is not met |
| Physical voice and desktop acceptance | **no, awaits you** |
| Default model evaluated | **no** |
| Committed | yes, local only (`M11_CHECKPOINT.md`) |
| `--demo --qwen4` start and stop through the launcher | yes, without the desktop window (`--no-app`), no generation |

Status: **engineering alpha, ready for founder acceptance testing**. Not accepted, not recommended for daily use, not production-ready.
