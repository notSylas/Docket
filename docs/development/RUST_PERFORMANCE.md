# Rust performance: build, binary size and the native question path

Measured 24 and 25 December 2026 on the development machine (32 cores, 30 GiB, rustc 1.98.1) from
`integration/rust-query` at `b46dfc58` plus the changes on `migration/performance`. The model server is a **stand-in**
(fixed replies, hashed vectors, no generation): nothing here describes Ollama, its memory, its VRAM or model latency,
and nothing here measures answer quality. Ollama was not measured.

    python3 scripts/qa/rust/build_variants.py --out DIR            # clean builds per profile setting
    python3 scripts/qa/rust/binary_size.py DIR/docketd-release     # sections and code by crate
    DOCKET_TEST_DOCKETD=... agent/python/.venv/bin/python scripts/qa/rust/compare.py [--files 0]

## Screening memory and speed (25 December 2026, later round)

Native path, no worker for questions, stand-in model, hashed vectors. A generated library of 150 text files of about
16 KB each; 41 prose questions, one at a time. Release builds before and after, three alternated runs each, medians;
load average 3 to 5. The 41 answers were identical in all six runs.

| | Before | After |
|---|---|---|
| Daemon answering HTTP | 21 ms | 21 ms |
| Idle PSS | 17 MiB | 17 MiB |
| First question (wall) | 659 ms | 412 ms |
| Warm question (wall) | 182 ms | 141 ms |
| PSS after the first question | 214 MiB | 166 MiB |
| PSS after 41 questions | 315 MiB | 190 MiB |
| Anonymous memory after 41 questions | 262 MiB | 137 MiB |
| Peak RSS | 329 MiB | 205 MiB |

| Phase, ms (first question; a warm one) | Before | After |
|---|---|---|
| search | 27; 11 | 21; 12 |
| generation (screening and prompt; the stand-in answers at once) | 488; 94 | 260; 57 |
| citation_validation | 130; 78 | 122; 71 |
| scope_resolve, plan, rewrite together | 7; 4 | 6; 3 |

Two causes, both in `query/publish/screen.rs`:

- `fancy_regex` rewrites a pattern that needs no look around before handing it to `regex`, and the rewritten form
  compiles much larger: those 59 of 87 patterns held 53 MiB against 20 MiB (measured on the patterns alone). They now
  go to `regex` directly; a test compares both engines' matches over the screening corpus.
- Screening threads were started for each question, and each pattern's search memory grew with the threads that had
  used it: 357 MiB after forty questions with 2, 4 or 8 threads, 189 MiB with one. They are now one fixed pool of four.
  Eight gave 128 ms warm and 216 MiB, four 138 ms and 190 MiB.

The other 28 patterns (look around) hold about 29 MiB compiled and are unchanged.

Already so, and not changed:

- Cancelling a question or passing its deadline drops the model connection (`inference/transport.rs`; tests in
  `inference/tests.rs` and `query/tests.rs`) and abandons the screen.
- The answer is sent as one delta after every check. Draft text is not streamed, because it is unchecked.
- Every generation asks for `num_ctx` 8192 and the prompt is fitted below it. A smaller value per question was not
  tried: retrieval budget decides what the answer can be drawn from.

Open:

- Native questions run one at a time and kernel tasks queue at `kernel/gate.rs`, but the two do not share a gate, so a
  question and a task can each have a generation running.

## Build variants of `docketd`

One clean build each, `CARGO_BUILD_JOBS=6`. Other agents were building at the same time (load average 1 to 14), so
build times are indicative; sizes are exact. "Peak build memory" is the summed RSS of the build's processes.

| Setting | Binary | Stripped | Build | Peak build memory |
|---|---|---|---|---|
| release as it was (16 codegen units, no LTO) | 228.3 MiB | 163.9 MiB | 431 s | 5.9 GiB |
| **release, `codegen-units = 1` (adopted)** | **138.9** | **110.6** | 468 s | 7.4 GiB |
| thin LTO | 228.5 | 165.6 | 453 s | 5.7 GiB |
| thin LTO, 1 unit | 142.7 | 116.2 | 488 s | 7.3 GiB |
| fat LTO, 1 unit | 128.8 | 107.8 | 812 s | 9.7 GiB |
| fat LTO, 1 unit, `panic = "abort"` | 108.5 | 93.1 | 739 s | 8.3 GiB |
| thin LTO, `opt-level = "s"` | 151.2 | 94.4 | 302 s | 5.5 GiB |
| dev as it was | 1,859.6 | 249.3 | 178 s | 6.9 GiB |
| **dev, `debug = "line-tables-only"` (adopted)** | **750.0** | 228.9 | 174 s | 4.4 GiB |

- LTO adds little to what one codegen unit gives, and fat LTO costs most of twice the build time and 2.3 GiB more
  build memory.
- Both thin-LTO binaries without `opt-level` lack the contiguous text `DOCKET_ISOLATED`, which
  `agent/python/tests/isolation.py` searches for before it will start a binary. Do not turn thin LTO on without
  changing that check.
- `panic = "abort"` is not adopted: a panic in one task would end the whole service.
- `opt-level = "s"` was not compared for latency (the screening code below is already CPU-bound), so it is not adopted.
- `strip` is not set: `packaging/build-dev-preview.sh` already strips, and symbols are not loaded into memory.

Runtime, default against one codegen unit on identical source, 8,222 passages, two alternated runs each: idle PSS
18.6 and 14.3 MiB; peak PSS during questions 232 to 257 and 219 to 230 MiB; warm prose answers 0.87 to 1.35 s and 0.82
to 1.25 s. No latency got worse.

## What fills the binary

The release binary as it was: `.text` 118 MiB, unwind tables 25 MiB, the rest of 228 MiB mostly the symbol table.
By crate, of 125 MiB of symbols: `sqlparser` 30.9, `datafusion*` 26.9, `arrow*` 19.8, `lance*` 16.1, `docketd` 3.8.
So about three quarters is there to read one vector table. All of it comes through `lance` and `lance-datafusion`,
which request DataFusion's SQL, nested, date and crypto features themselves; they already have
`default-features = false` here, so there is nothing to switch off in our manifests. Removing it needs our own reader of
the Lance format or a different vector store, which changes what Python writes. Not done; it needs a decision.

Also present: two versions each of `fancy-regex` (0.14 in `docket-knowledge`, 0.16 in `docketd`), `object_store` and
several of `hashbrown`; `reqwest` and `hyper` come in through `lance`. Unifying `fancy-regex` is a small change that was
not made.

## The source-built protoc

In the release build above, `protobuf-src` takes 218 s of 431 s, and the Lance crates wait for it. It is now a default
feature (`vendored-protoc` on `docket-knowledge`, forwarded by `docketd`):

    PROTOC=/path/to/protoc cargo build -p docketd --no-default-features

Checked: without the feature `protobuf-src` leaves the dependency graph, and `docket-knowledge` builds and passes its
tests against an external `protoc` 27.2 (its include folder beside it). **Not checked:** a distribution `protoc` (Ubuntu
24.04 ships 3.21), since this machine has none. CI and packaging are unchanged and still use the source build. To switch
CI: `apt-get install protobuf-compiler libprotobuf-dev` and add `--no-default-features` to the workspace commands; CI
already caches the built compiler, so the gain there is on cold caches only.

## Python and native paths

The same questions over the same library; three rounds alternated, one cold and ten warm asks per question per round.
Memory is PSS summed over every Docket process. All answers counted below were correct and direct on every path.

### Start-up and idle (both libraries alike)

| | Python, worker always (default) | Python, on demand | Native, on demand |
|---|---|---|---|
| Daemon answering HTTP | 21 ms | 21 ms | 21 ms |
| Worker up | 0.86 s | at the first question | never |
| Boot recovery (`import-run --recover-only`): peak, done after | 815 MiB, 5.0 s | 831 MiB, 4.9 s | 831 MiB, 5.2 s |
| CPU spent at boot | 11.0 s | 10.2 s | 10.1 s |
| Idle after boot | 172 MiB | 14 MiB | 14 MiB |
| Idle CPU | none measurable | none | none |

The boot recovery is a full Python process on every path and is still by far the largest thing a start costs.

### Three documents (14 passages)

| | Python, always | Python, on demand | Native |
|---|---|---|---|
| Peak during questions / kept after | 307 / 307 MiB | 307 / 307 MiB | 172 / 172 MiB |
| Table sum: cold, warm | 728 ms, 18.7 ms | 1,545 ms, 18.7 ms | 7 ms, 4.9 ms |
| Prose fact: cold, warm | 25 ms, 19.2 ms | 25 ms, 18.8 ms | **422 ms, 48.8 ms** |
| Prose figure: cold, warm | 29 ms, 27.5 ms | 27 ms, 27.4 ms | **45 ms, 39.8 ms** |
| Model / embedding calls, table sum | 1 / 1 | 1 / 1 | 0 / 0 |
| Model / embedding calls, prose (warm) | 1 / 1 | 1 / 1 | 1 / 0 |

### 193 documents, 8,222 passages

| | Python, always | Python, on demand | Native |
|---|---|---|---|
| Peak during questions | 541 MiB | 537 MiB | 244 MiB |
| Kept after questions | 514 MiB | 515 MiB | 186 MiB |
| Table sum: cold, warm | 1,229 ms, 438 ms | 2,077 ms, 416 ms | 14 ms, 12.5 ms |
| Prose fact: cold, warm | 455 ms, 443 ms | 434 ms, 433 ms | **1,159 ms, 1,242 ms** |
| Prose figure: cold, warm | 1,057 ms, 1,042 ms | 1,034 ms, 1,014 ms | 849 ms, 835 ms |
| CPU per warm ask: table, fact, figure | 455, 455, 1,060 ms | 430, 450, 1,030 ms | 10, **1,250**, 840 ms |
| Model / embedding calls, table sum | 1 / 1 | 1 / 1 | 0 / 0 |
| Model / embedding calls, prose (warm) | 1 / 1 | 1 / 1 | 1 / 0 |

Importing this library (Python, unchanged by any of this) took 20 s.

**Where the native path is worse:** on three documents, every prose answer (1.4 to 2.5 times the warm latency and
CPU); on 8,222 passages, the prose fact (2.8 times), while the prose figure is faster there. Its first prose answer is
slower by about 0.4 s on the small library, which includes compiling the screening patterns. It also keeps 124 to
139 MiB of anonymous memory once it has answered, against 5 MiB for `docketd` beside a worker.

The final runs used a binary built before the last change, which only stops `lance` logging every search.

## Fixed here

| Change | Before, after (8,222 passages) |
|---|---|
| `knowledge/naming.rs` compiled up to four patterns per file name per question; names that cannot match are now skipped | name matching over 190 files 711 ms to 1.6 ms; native table sum 690 ms to 16 ms |
| `daemon/main.rs` limits glibc to two arenas with fixed 128 KiB trim and mmap thresholds (`MALLOC_*` still override) | peak PSS during questions 374 to 233 MiB; anonymous memory kept 262 to 144 MiB; latency unchanged |

## Found, not fixed (owners elsewhere)

1. **Passage screening** was the largest cost of a native prose answer. It now runs off the async threads, judges each
   sentence once per question and is described above.
2. **The planning phase can be slow for prose** (about 0.12 s for one of the two prose questions, 11 ms for the
   other). `query/planner.rs` retrieves once to test whether the text answers, and `Route::Prose` retrieves again.
3. **Stored tables are parsed repeatedly.** `tables()` parses every version's structure record and `table()` parses
   records again until it finds the id. About 11 ms of planning with 19 CSV files; it grows with the number of files.
4. `Library::open` (a connection and three probe statements) and `Dataset::open` run on every call. Not significant in
   these measurements.
5. **Boot recovery** (above) is the next large saving: about 830 MiB and 10 CPU-seconds at every start.

## Limits of these figures

Stand-in model and hashed vectors; a generated library of filler text; page cache warm (it was not dropped); one
machine with other work running; PSS sampled every 25 ms, so a shorter spike is missed; packaging, CI on
`ubuntu-24.04` and a system `protoc` were not run.
