# Product QA harness

    make qa-doctor        what each suite needs, and how to get what is missing
    make qa-engineering   Python unit tests, Rust tests, web window tests (slow)
    make qa-desktop       qa-voice  qa-intelligence  qa-computer  qa-browser  qa-security  qa-performance  qa-package
    make qa-all           every suite into one run directory, then the report
    make qa-report QA_RUN=research/automated-qualification/<run>   rebuild the report of a finished run

`QA_RUN=<dir>` collects several commands into one run; without it each command makes a new
`research/automated-qualification/<timestamp>/`. The same `tooling/qa/run.py SUITE...` works without make.

## Scopes, profiles and gates

| Scope | Verdicts |
|---|---|
| core | engineering, intelligence development, security |
| product | desktop, package |
| optional | voice, computer control, browser |

`make qa-core` (`run.py --profile core`) runs doctor, engineering, intelligence and security only. Every other verdict and
checklist item shows as `EXCLUDED`, which is never a pass; a failure in any security case still fails the scope. The full
profile reports the core scope as its own line beside the other verdicts. The core product configuration is
`DOCKET_PROFILE=core` (packaging/README-INSTALL.md). Independent intelligence qualification is outside both and stays `BLOCKED`.

Exit status: 0 nothing failed (not a pass), 1 failed, 2 the harness or its input failed, 3 `--strict` and the overall
verdict is not `PASS`. Release gates: `make qa-release-core`, and `make qa-release` for the full profile (which cannot
succeed while independent qualification is `BLOCKED`).

## Output

- `<run>/report.html` self-contained dashboard (no network). Large screenshots or recordings are linked, not embedded.
- `<run>/results.json`, `<run>/junit.xml`.
- `<run>/<suite>/results.json` plus that suite's screenshots, audio and logs.
- `report.py --out RUN --previous OTHER` compares against a chosen run (default: the latest earlier sibling).

## Reading the verdicts

Each area has its own verdict; they are never merged. `PASS` needs every case of the area to have run and passed, and for
desktop and voice every one of the human checklist items (`checklist.json`) to be `AUTOMATED PASS`. `INCOMPLETE`,
`BLOCKED` and `NOT RUN` are not passes. A checklist item counts as passed only when it names cases that exist and passed.
A test group with skipped tests, and a test command that ran no test, are not passes. Each verdict states what its
passes rest on (scripted-model, real-model, ...). Independent intelligence qualification stays `BLOCKED`: no suite here
can provide it.

Evidence labels: `static`, `deterministic`, `scripted-model` (a stand-in model: says nothing about real answers),
`real-model`, `virtual-device` (synthetic audio, not a physical microphone). A screenshot or recording is something to
look at, not a subjective check passed.

## Writing a suite

`suites/<name>.py` uses `qalib.Suite` (`case`, `checklist`, `metric`, `finish`), takes `--out RUN_DIR` and runs
unattended. Scratch HOME and data folders only, a private display, `qalib.gpu_lock()` around any model on the GPU, and
stop only processes the suite started. New screenshot baselines are unapproved candidates until a person accepts them.
Verdict rules are in `report/verdicts.py`; tests: `python3 -m unittest discover -s tooling/qa/tests`.

## Settings

`DOCKET_QA_RESOURCE_ROOT` (checkout holding the Python environment, Xvfb and ledger), `DOCKET_OCR_VENV`,
`CARGO_TARGET_DIR`, `DOCKET_QA_XVFB`, `DOCKET_QA_LEDGER`, `DOCKET_QA_DOCKETD`, `DOCKET_QA_WINDOW` (test a built or
installed binary instead of building one).

## Performance numbers

`qa-performance` uses the real service, worker, window and (when Ollama has it) embedding model, with a stand-in model
for generation. So answer latencies are Docket's own overhead. Refusals are timed separately and are not latency wins.
"Cold" means first start with an empty library; the OS file cache is not dropped. Window time ends when the window is
mapped, not when it has finished painting. VRAM is the whole GPU, so other programs disturb it. Real-model latency comes
from the intelligence suite or from the recorded traces, labelled as such.
