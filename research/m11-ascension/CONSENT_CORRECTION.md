# Consent correction, made after the frozen evaluation

The frozen held-out result, **22/39 requests and 6/13 journeys by hand** (script 7/13), belongs to the frozen candidate only.
The correction below was not measured against the held-out set.

**Defect:** asked "Save this to memory?", Docket accepted "schedule it" as agreement and saved.
**Change:** an agreement phrase naming another kind of action changes nothing and repeats the question. A plain "yes" is
unchanged. One daemon test was added.
**Checked:** service tests (285 passed, 1 timing measurement ignored) and the release smoke (2/2, 5 generations).

| Candidate | Full source hashes | Commit |
|---|---|---|
| Frozen, evaluated | `FROZEN.txt` (includes the service binary) | first M11 commit |
| Corrected | `SOURCE_HASHES.txt` | second M11 commit |

Only these two candidate files differ:

| File | Frozen SHA-256 | Corrected SHA-256 |
|---|---|---|
| `app/docketd/src/kernel/memory_turn.rs` | `f550aac14539a6b93ee14f931966cbb3262a6eb51472b79a82f97335b235fc72` | `a6b604bfa596d0ca18c8a05ce6d07ce661dc10f3f12149240042d8b5e06f754e` |
| `app/docketd/tests/ascension/mod.rs` | `fbf12b9618476c19b911a299ea603d0f48a74e3ca9e91414f1cc765571acdb86` | `3f96ec633df6d0ba9df65514d91d7fde589aed7f22b6ea908a452447813d8aaa` |

`SOURCE_HASHES.txt` also covers the records in this folder. After it was first written, one home path was removed from the
measurement script `perf.py` and its line updated; no candidate source changed.
