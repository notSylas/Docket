# Automated product qualification: final run (2026-12-24)

Overall: **FAIL**. Docket is **not qualified**. Suites ran at a0b12ac; the performance suite was rerun at 72a69e2, which changes only that QA script.

## Verdicts

| Area | Verdict | Reason |
|---|---|---|
| Engineering regression | PASS | 8 pass, 0 fail, 0 skipped, 0 blocked |
| Desktop acceptance | INCOMPLETE | 28 pass, 0 fail, 2 skipped, 2 blocked; 2 of 9 checklist items still need a person or are unproven |
| Voice acceptance | FAIL | 38 pass, 4 fail, 0 skipped, 0 blocked; checklist failures: V4, V7, V14 |
| Computer-control acceptance | PASS | 26 pass, 0 fail, 0 skipped, 0 blocked |
| Browser acceptance | PASS | 24 pass, 0 fail, 0 skipped, 0 blocked |
| Package readiness | INCOMPLETE | 145 pass, 0 fail, 4 skipped, 0 blocked |
| Security regression | PASS | 20 pass, 0 fail, 0 skipped, 0 blocked |
| Intelligence development regression | FAIL | 21 pass, 1 fail, 0 skipped, 3 blocked |
| Independent intelligence qualification | BLOCKED | not run: needs an independent author, a new withheld corpus and separate generation authorization; development suites are not qualification evidence |

## Coverage of the 23 acceptance items

| Item | Status | Acceptance text | Not covered / note |
|---|---|---|---|
| V1 | PARTIALLY AUTOMATED | Microphone selection: the intended device is listed and the level meter moves when you speak. | Virtual device only. A real microphone being listed and its meter moving with a person's voice is HUMAN REQUIRED. |
| V2 | PARTIALLY AUTOMATED | Wake: "Hey Kivon" starts a turn within about 1 s; five unrelated sentences of room talk do not. | Synthetic voices, no room. Real accent and real room talk are HUMAN REQUIRED. |
| V3 | PARTIALLY AUTOMATED | Recognition: ask 10 sample-library questions in your normal accent; note misheard words (especially numbers an | WER is on synthetic speech; the tester's own accent is HUMAN REQUIRED. |
| V4 | AUTOMATED FAIL | Turn ending: pause mid-sentence for about 1 s ("total revenue for April to ... September"); it must not answer | Synthetic pauses; natural hesitation and intonation are HUMAN REQUIRED. |
| V5 | PARTIALLY AUTOMATED | Reply voice: George (or chosen voice) is intelligible, speed acceptable, no clipping at start, numbers read na | Signal checks and ASR round-trip only. Intelligibility, pace, naturalness, number reading and a real speaker are HUMAN REQUIRED. |
| V6 | PARTIALLY AUTOMATED | Barge-in with headset: say "Stop" during a long reply; speech stops within about half a second and does not re | No headset: the virtual speaker never reaches the virtual microphone here. A person with a headset is HUMAN REQUIRED. |
| V7 | AUTOMATED FAIL | Barge-in on speakers (echo): the reply is not mistaken for you (no self-interruption over a full reply); "Stop | Simulated linear echo at gain 0.35. Real loudspeaker echo is HUMAN REQUIRED. |
| V8 | PARTIALLY AUTOMATED | Name interrupt: "Hey Kivon, what is the deposit?" during a reply replaces it with the new answer. | Synthetic voice; a person interrupting in a room is HUMAN REQUIRED. |
| V9 | PARTIALLY AUTOMATED | Thinking-state cancel: ask a slow question and say "Stop"; no spoken answer follows. | Slowness is a scripted model delay, not a real slow generation. |
| V10 | PARTIALLY AUTOMATED | Continuity: ask a question, then "and April?" or "what is the difference?"; the follow-up uses the earlier ans | Follow-up interpretation is scripted; the desktop window showing the turns was not checked. |
| V11 | PARTIALLY AUTOMATED | Approval gate: a spoken request that would change anything must produce a preview and wait for approval in the | Simulated mailbox; the window's approval button is stood in for by the http-test endpoint. |
| V12 | AUTOMATED PASS | Mute and sleep: instant mute (`m`) and "go to sleep" return to waiting for the wake phrase. | 'm' was sent through the desktop control file; the keyboard key in a terminal is the same command. |
| V13 | PARTIALLY AUTOMATED | Ten-minute soak: no growth in latency, no stuck "HEARING YOU", no orphaned `docket-voice-rd` or server process | Ten minutes of synthetic turns with the CPU recogniser and a scripted model; no human session. |
| V14 | AUTOMATED FAIL | Noise: with a TV or a second person speaking, no turns are sent from background speech. | Synthetic second voice. A real TV or person is HUMAN REQUIRED. |
| D1 | AUTOMATED PASS | Window opens, Setup shows Ready, closing the window leaves no `docketd` or worker (`pgrep -af docketd`). | Renaissance wording is 'Connected to the assistant' (not 'Ready'). Window close is WM_DELETE on a display without a window manager. |
| D2 | AUTOMATED PASS | Ask a question; progress lines appear; the answer is cited; clicking a citation opens the passage in the right | Progress lines, citation, inspector and Esc verified; answer wording is scripted. |
| D3 | AUTOMATED PASS | Resize below 1220 px wide: the inspector becomes an overlay and is still readable and closable. | Below 1220 px the inspector stays beside the page until 680 px, then overlays; readability is geometric (inside window, width), not human. |
| D4 | PARTIALLY AUTOMATED | Ask something the documents cannot answer: heading is "Insufficient evidence", no figure is invented. | Status line and absence of a figure shown; whether a real model invents a figure is not tested. Renaissance wording: 'Not answered: the evidence did not support an answer.' |
| D5 | AUTOMATED PASS | Press Stop during a slow answer: heading "Stopped", the input is usable again. | Renaissance shows 'Cancelled.' with headline 'Stopped.' |
| D6 | AUTOMATED PASS | Setup, Model endpoint: type `10.0.0.5:11434` (refused with a sentence), `127.0.0.1:11434` (Saved). Restart Doc | Set in the Renaissance window's Settings, saved to provider.env, applied by the packaged launcher at the next start. |
| D7 | AUTOMATED PASS | Ask a follow-up ("and the deposit?") and confirm it answers in the same conversation; reload the conversation  | Follow-up wording by the stand-in; same conversation and status lines verified. |
| D8 | PARTIALLY AUTOMATED | Keyboard only: Tab reaches every control, focus rings are visible in both themes. | Reachability and a visible pixel change on focus verified in the Renaissance window's only (dark) theme; whether rings are clearly visible to a person is not judged; both themes only in egui. |
| D9 | AUTOMATED PASS | Kill the window process (`kill -9`) and confirm `docketd` and the worker disappear within a few seconds. | kill -9 of the window under the packaged launcher. |
## Evidence classes
Desktop and voice: real service, worker and window/audio pipeline; model replies are scripted. Voice audio is synthetic on a virtual device. Intelligence real-model rows are exposed development data with one non-independent grader. None of this is physical-microphone, human or unseen-accuracy evidence.

## Defects repaired during this work
- Voice launcher had the wake phrase off; "go to sleep" did nothing; deaf after sound-server restart; removed microphone silently replaced by speaker loopback.
- GTK3 scrolling; GTK3 list boxes not targetable; GTK4 controls all refused.
- Obscura emitted hidden text and flattened table spans (source patch).
- Importing a PDF without OCR models attempted a download from the internet.
- Planted injection: second sentence survived and was obeyed by the model.
- TV10 date-span routing (verified with a scripted model only).
- Renaissance: no model endpoint setting; animation setting lost on restart; composer covered buttons at 640x520; raw Markdown in evidence; stale developer command.
- Package: Obscura recipe incomplete; menu entry broken for a prefix with spaces; launcher left embeddings on the old endpoint.
- Authorization test failure explained: a digit-substring assertion, not an authorization race.

## Open defects
- V4: a 1-2 s mid-sentence pause answers the first half. Needs a latency decision.
- V7: "Stop" detected 0/5 with simulated speaker echo.
- V14: background speech inside the 30 s awake window is sent as requests.
- NC02: unit "thousand passengers" missing. DX03 not observed and TV10 not run (generation allowance used: 725/725).
- Stand-in planner run: a paid-leave question in a mixed library routed to the table path and refused (needs a real-model check).
- Base package ships no layout/table/OCR or speech models: PDF import and speech do not work until installed.
- One Rust action-journal test failed once, then passed; cause unproven. CSV import chunks every cell separately.
- The dev venv loads an old ledger module from Local_Agent unless tooling/alpha is first on PYTHONPATH.
- Renaissance has no document import and no light theme.

## Human-only checks
Real microphone and speakers in a real room, voice naturalness, both-theme and keyboard visual review, approval of screenshot baselines (none approved), the three package screenshots, install on a clean Ubuntu machine.

## Package
/home/pc/Desktop/Rajdeep_Dev/artifacts/docket-preview-2026-12-24/pkg/docket-linux-0.1.0+a0b12ac5b834-linux-x86_64.tar
620,400,640 bytes, sha256 c46adc0af7ea6452bbc5daa9bff7348bd1490de5c5afaecbc318802b0966354f
Requires Ubuntu 24.04, python3.12, GTK/WebKitGTK, Ollama with qwen3:14b and qwen3-embedding:0.6b.

## Reproduce
    cd /home/pc/Desktop/Rajdeep_Dev/Docket-product
    tooling/qa/package/build.sh
    QA_RUN=$PWD/research/automated-qualification/<name> make qa-all
    QA_RUN=$PWD/research/automated-qualification/<name> make qa-report
Single areas: make qa-doctor|qa-desktop|qa-voice|qa-intelligence|qa-computer|qa-browser|qa-security|qa-performance|qa-package|qa-engineering
Dashboard: report.html in this folder. Screenshots and audio are on disk in this folder and not committed.
