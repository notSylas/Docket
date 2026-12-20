# M5: controlled browser intelligence and interaction

Date: 2026-12-19. Base commit `d030b20`; all work uncommitted. Experimental and off unless `--web` is given.

## Summary

Docket and KIVON now drive a real Chrome through the Rust kernel, by typing, from the desktop and from recorded speech. The
browser runs in a sandbox with no network and can reach **only a synthetic portal that lives inside the same sandbox**. It
cannot browse the web, and this is not production ready.

- Plain requests (open, open a named item, read a field, back, close) are resolved by code and need no model.
- Requests that need the model are much weaker. On unseen wording and an unseen site, the first run scored **7 of 15**, with
  one confident wrong-scope answer. The fixes were replayed with scripted proposals, not re-measured on a new unseen set.
- 55 of the approved 60 generations were used. The 22 reserved for Gmail are untouched.

## 1. Browser technology decision

| Option | Decision | Reason |
| --- | --- | --- |
| Playwright for Python, direct | **Chosen** | Pipe transport with no listening debug port; isolated contexts, request interception and element handles; one small project-local environment |
| Chrome DevTools Protocol, hand-written | Rejected | We would rebuild waiting, frame and interception handling; a remote debugging port is an open control interface |
| Playwright MCP | Rejected | Adds an MCP client and Node tooling and exposes a broad tool set the kernel would have to re-filter. Its own README says it is not a security boundary and that its allowed origins do not affect redirects |

The installed Google Chrome 158 is used with its own sandbox on (Playwright's default would have turned it off). No browser or
model was downloaded.

## 2. Adapter implementation

```mermaid
flowchart TB
  U["Typed, desktop or spoken request"] --> K["Rust kernel<br/>decides, permits, records"]
  K -->|"typed request, typed reply"| A["Browser adapter"]
  subgraph S["Sandbox: no network, no home directory"]
    A --> C["Chrome<br/>temporary profile"]
    C --> F["Synthetic portal"]
  end
  K --> D["Documents and simulated mail"]
  classDef g fill:#16A34A,stroke:#15803D,color:#fff
  class K g
```

The adapter keeps no history, calls no model, grants nothing and cannot dispatch other tools. The kernel starts it only on an
explicit open, gives each call 25 s, and kills it if a cancel is not honoured within 3 s. Profile and session are temporary.
Nothing attaches to an existing browser or reads its profile.

## 3. Typed contracts

- **Kernel tools:** `browser.open`, `observe`, `click`, `find`, `back`, `list_tabs`, `select_tab`, `close`. There is no
  planner `navigate` tool; the adapter has a `navigate` operation that only the kernel uses.
- **Adapter operations:** `open`, `navigate`, `observe`, `click`, `fill`, `back`, `select_tab`, `close`, `cancel`, `stats`,
  and `screenshot` for evidence. None takes a selector, script or raw protocol message.
- **Observation:** session, tab, version, URL, title, headings, visible text, label and value fields, elements, tabs, blocked
  addresses and a truncation flag.
- **References** look like `e3.v5`. They are tied to the version and to the element's identity. Stale, unknown or replaced
  elements are refused; nothing else is clicked in their place.
- **Effects** come from the portal's own manifest: navigate, view, submit, unknown or blocked. Unknown and blocked are never
  clicked. Submit needs the user's words. The model cannot supply that permission.

Accessible names are approximated by a script reading the page, not taken from Chrome's accessibility tree. That manifest is
also why nothing outside the portal can be classified, so no public site is enabled.

## 4. Isolation and network boundary

| Layer | What it enforces |
| --- | --- |
| Network namespace (main boundary) | Only a private loopback. Ollama, the LAN and the internet were unreachable in tests |
| Filesystem | Home, root, run and tmp are empty. The rest of the system is visible **read-only** |
| Browser settings | Downloads off, service workers blocked, dialogs dismissed, name resolution disabled |
| Adapter | One origin, redirects not followed, sockets closed, popups and stray tabs closed |
| Kernel | Which tools exist, what may be clicked, what the user must say |

Limitations:

- **Visible mode is wider.** It passes the X11 display into the sandbox, and an X11 client can see other windows.
- The read-only view still includes readable system files outside those empty directories.
- No system firewall, driver or configuration was changed. No public smoke test was run.

## 5. Actual-browser demonstrations

Desktop with a visible browser: open, open a project, read its deadline, compare with the library, refuse "Archive this
project", close. Spoken: see section 11. Deterministic tests read the portal's own event log rather than replies.

## 6. Controlled multi-step results

The model proposes one step at a time; the kernel checks it. Limits are 5 steps and 90 s, repeats stop the loop, and an answer
needs a quote that is on the page and mentions what was asked.

- Development: "Which project is at risk?" first gave a **confident wrong answer** (a true quote from the wrong row). After
  the relevance check it answered Ember, and said only part of the list was read.
- Unseen run: finding the waiting project worked (3 steps). Opening "the second project" reached the right page and then
  wandered and reported failure. "Open Details" wandered and failed honestly.

## 7. Cross-capability conversations

Unseen wording, second portal layout, expectations written before the run.

| # | Request | First run | Failure kind |
| --- | --- | --- | --- |
| 1 | General question | pass | |
| 2 | Bring up the web portal | pass | |
| 3 | Which project is waiting for parts? | pass | |
| 4 | Who coordinates it? | fail | context: went to documents |
| 5 | Open the second project | fail | verification: right page, reported failure |
| 6 | What is its deadline? | fail | **context: confident answer about another project** |
| 7 | Compare with my document | fail | semantic: asked which email |
| 8 | Quince deadline | pass | |
| 9 | Explain Kubernetes instead | fail | semantic: repeated the previous answer |
| 10 | What needs attention in email? | pass | |
| 11 | Back to the portal, Juniper allocation | fail | context: went to documents |
| 12 | Open Details | fail | semantic: wandered |
| 13 | Anything about lunch menus on the portal? | fail | context: went to documents |
| 14 | Close the browser | pass | |
| 15 | Due date according to my documents | pass | |

No browser execution failures, invalid references or permission bypasses appeared in this run. Fixes followed (failed turns
keep the browser context, more field wording, "back to the portal" handled first, "instead" no longer read as "simpler",
ordinals never searched). A scripted replay passes. **That is not a new measurement of the model.**

A later spoken run found another confident wrong answer: "compare that deadline" reported the lead of a different project from
an **earlier browser session**. It now reads the page in view first and ignores closed sessions, with a test.

One deliberate change to M4: a mail contact named in a document question no longer triggers a mailbox search unless mail is
already in the conversation, and never when the question says documents or files.

## 8. Security and provenance tests

12 adapter tests with a real browser and 6 kernel browser tests with scripted model replies cover: no host network or home,
unauthorised URLs and file paths, redirects, embedded resources, popups, sockets, injected page instructions, fabricated,
stale and cross-tab references, replaced elements, unknown-effect controls, submission only on the user's words and not twice,
cancellation and leftover processes.

Page answers cite the title, URL, excerpt, tab and version. Page text is marked untrusted to the model and grants nothing.
There was no external security review.

## 9. Cancellation and recovery

A cancelled navigation stops loading in about 4 ms (median of 8) and publishes nothing. A dead browser is reported and can be
reopened. Killing the parent leaves no browser process. Cancelling does not undo an effect already sent, and an uncertain
click is not retried.

## 10. Desktop screenshots

The desktop has a browser menu (open, close, page, tabs, fields, blocked addresses) and uses the existing task view.

- [Browser menu](desktop/01-browser-menu.png)
- [Evidence](desktop/02-evidence.png)
- [Refused action](desktop/03-refused.png)
- [Closed](desktop/04-closed.png)

## 11. Recorded-audio results

Synthesised speech fed to the real speech runtime, kernel and browser. No physical microphone or speaker.

| Spoken | Result |
| --- | --- |
| Hey Kivon, open the browser | opened |
| Open projects | **the runtime asked "did you mean that?"** and did not act |
| Open Project Atlas | found through the project list and opened |
| Tell me what this page says | read the four fields |
| What is its deadline? | 14 March 2027 |
| Go back | Projects page |
| Who is in charge of Beacon? | Sana Iqbal |
| Tell me what this page says, then Stop | speech stopped, silent in 6 ms |
| Close the browser | closed |
| Compare that deadline with my project document | 14 March against 1 March, "They differ" (after the fix above) |

The first recording exposed speech defects, now fixed: a whole page and a web address were read aloud, long enough to swallow
the next two requests. A page is now spoken as its heading and up to four fields. Requests made while KIVON is still speaking
are still not heard, other than "Stop".

## 12. Performance and resources

Adapter alone, real browser, 8 rounds:

| Measure | Median | Max |
| --- | --- | --- |
| Adapter ready | 66 ms | 66 ms |
| Open | 963 ms | 976 ms |
| Navigate (24) | 531 ms | 541 ms |
| Observe (24) | 13 ms | 20 ms |
| Click | 553 ms | 577 ms |
| Back | 532 ms | 534 ms |
| Cancel a navigation | 4 ms | 6 ms |
| Close | 35 ms | 36 ms |

| Resource | Figure |
| --- | --- |
| Browser memory (PSS) | about 350 MB |
| Playwright driver / adapter | about 82 MB / 23 MB |
| Speech runtime and helpers | about 45 MB / 3.3 GB |
| CPU peak, 2 s samples | speech helpers 560 to 650%; browser under 7% |
| GPU memory with the model loaded | 13.4 to 14.6 GB of 16 GB |
| Model-steered browser goal | 2.6 to 4.4 s |
| Document question or comparison | about 4 to 10 s |
| Spoken "open Project Atlas", transcript to result | about 1.2 s |

GPU busy read 100% even between requests once the model was loaded, so it says nothing about load here. No new resident model.

## 13. Dependency changes

No Rust dependency changed. New project-local environment in `app/browser/.venv` (about 153 MB): playwright 1.56.0
(Apache-2.0), greenlet 3.5.6 (MIT AND PSF-2.0), pyee 13.0.1 (MIT), typing_extensions 4.16.0 (PSF-2.0). Install steps are in
`app/browser/README.md`. Uses the installed Chrome and `bwrap`.

Reproducibility inventory: these environments also hold `docket_inference_ledger.pth`, the generation guard added in M4:
`backend`, `research/external-tech-eval`, and `voice-rd` (`.venv`, `.venv-cbox`, `.venv-kitten`, `.venv-kivon`,
`.venv-kyutai`, `.venv-pocket`, `.venv-qwen`, `.venv-supertonic`). Remove with `python3 app/alpha/guard.py remove`. The
browser environment does not have it: it cannot load inside the sandbox, and the adapter has no route to a model.

## 14. Inference consumption

| Item | Count |
| --- | --- |
| Used before M5 | 565 |
| M5 development | 23 |
| M5 unseen run | 29 |
| Desktop and recorded audio | 3 |
| **M5 total** | **55 of 60** |
| Cumulative | 620 (ceiling 647, including 22 reserved for Gmail) |

The ledger matches Ollama's log: 55 served, 55 recorded, none uncounted (23,060 prompt and 3,779 output tokens). The category
split was **not** kept: development and the unseen run took 52, against 35 planned for context and workflow work.

## 15. Source inventory and remaining defects

New: `app/browser/` (adapter, portal, sandbox, client, tests, two sample notes) and `app/docketd/src/kernel/web.rs`. Changed:
kernel routing, tools, prompt and mail cross-check; daemon tests; desktop; `app/kernel.sh`; spoken page summaries in the voice
runtime. Checkpoint: `checkpoint/sources.tar.gz` with its file list and manifest.

| Check | Result |
| --- | --- |
| Rust workspace, rebuilt from the checkpoint | 380 passed |
| Browser adapter, rebuilt | 12 passed |
| Voice runtime, rebuilt | 43 passed |
| Voice gateway | 188 passed, 2 skipped |
| Python backend, whole suite | 4,691 passed, **12 failed**, 27 skipped |
| Clippy | one old warning |

M5 changed no backend file. Two of the 12 are the known failures from M4. The other ten pass when their files are run alone:
nine are a clash between two test modules of the same name, one depends on test order.

The rebuild needs `app/browser/.venv` as a real directory (a link into home is hidden by the sandbox) and the untracked
`voice-rd/build` and `voice-rd/models`.

Remaining defects:

1. Model-driven page questions often go to the document library instead of the page.
2. The goal loop can wander after reaching the right page.
3. A short spoken request can draw "did you mean that?".
4. Cancelling a navigation prints a harmless "exception was never retrieved" trace from the driver.
5. Only one page of a paginated list is read (and the answer says so).
6. No real website, login, download or upload support, by design.
7. Live Gmail remains unverified.

## 16. Start it

    app/kernel.sh up --data ~/docket-m5 --sample --mail --web --show-browser

Leave out `--show-browser` to keep the sandbox closed to the display.

## Next

Not started: M6. Before any wider use: a fresh unseen set for the routing fixes, an external review of the boundary, and a
decision on how effects would be classified on a site with no manifest.
