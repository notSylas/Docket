# Obscura evaluation for Docket

Date: 2026-12-23. Evaluator: automated engineering pass. Scope: read-only study, build, local benchmark. Docket was not modified.

**Recommendation: approved only for read-only capabilities** (page to Markdown/text/links/screenshot, one process per request, inside OS isolation). Not approved for authenticated, interactive or action-taking browsing. Details in section 7.

Measured here = produced by scripts in this directory on this machine (Ryzen 9 9950X3D, 30 GB, Ubuntu 24.04, Chrome 158.0.8127.107). Upstream claim = stated in Obscura's README or benchmark repo and not reproduced here. The corpus is six tiny synthetic pages on 127.0.0.1, so these numbers say nothing about real-site compatibility.

## 1. What was built and run

| Item | Value |
| --- | --- |
| Obscura commit | `0f9348591242e319a7c08f20ac55f96d58a403dc` (2026-12-21, "fix(js): run deferred frame scripts after parser scripts"), shallow clone |
| Reported version | `obscura 0.1.0-dev+0f93485` (MCP serverInfo reports the same) |
| Build | `cargo build --release -j 12 -p obscura-cli --bins --features render`, Rust 1.98.1, own `CARGO_TARGET_DIR`, 1m13s |
| V8 | crate `v8 150.4.0` via `deno_core 0.412.0`; **prebuilt `librusty_v8` was downloaded** from `github.com/denoland/rusty_v8/releases/download/v150.4.0/librusty_v8_simdutf_release_x86_64-unknown-linux-gnu.a.gz` (build-time artifact download, worked; no V8 source build). Offline rebuilds need that artifact cached. |
| Binaries | `obscura` 128 MB, `obscura-worker` 112 MB (release profile, not `release-dist`, not stripped). Dynamically links only libc, libm, libgcc_s. |
| No-render vs render | Not a separate runtime mode. The `render` cargo feature adds layout/paint; rendering only runs when a screenshot/PDF is requested. "Render" numbers below = `fetch --screenshot`. A non-render build (`--no-default-features`) was not built. |
| Not built | `stealth` and `native-webgl` features (stealth explicitly out of scope). |
| Benchmark repo | `h4ckf0r0day/obscura-benchmark` at `2d7bc304` (Apache-2.0) cloned and read only, not run. |

## 2. Source study

### Licenses
- Obscura: Apache-2.0 (`LICENSE`, workspace `Cargo.toml`). Vendored forks: `vendor/taffy` MIT, `vendor/cosmic-text` MIT OR Apache-2.0, `vendor/wreq-util` Apache-2.0 (only used by the stealth feature).
- Dependencies (`cargo metadata --locked`, 408 packages across all targets): mostly MIT / Apache-2.0 / dual. V8 crate and `deno_core`: MIT (V8 itself BSD-3-Clause). Weak-copyleft: MPL-2.0 for `cssparser`, `selectors`, `cssparser-macros`, `dtoa-short`, `cooked-waker` (file-level copyleft, fine when used unmodified as a dependency). `r-efi` offers LGPL-2.1+ only as one option of a triple license (UEFI target, irrelevant). `webpki-roots` CDLA-Permissive-2.0. No GPL-only/AGPL found in the lock graph. Upstream gates with `cargo deny` (`deny.toml`, allow-list of permissive licenses; four RUSTSEC "unmaintained" advisories explicitly ignored: fxhash, paste, rustybuzz, ttf-parser).
- Stealth builds add BoringSSL via wreq (not evaluated, not wanted).

### Architecture (workspace of 11 crates, ~190k lines of Rust incl. tests; 2,485 test attributes; unsafe in 19 files)
| Concern | Where | Notes |
| --- | --- | --- |
| DOM | `crates/obscura-dom` (`tree.rs`, `tree_sink.rs`, `selector.rs`) on html5ever 0.39 + selectors 0.26 | Cyclic reparenting rejected. |
| JS runtime | `crates/obscura-js` (`runtime.rs`, `ops.rs` ~109 `#[op2]` ops, `js/bootstrap.js` ~19k lines of JS web-API shims) | V8 via deno_core, one isolate per page runtime. Web APIs are JS shims over Rust ops, not Blink. |
| Network | `crates/obscura-net` (`client.rs`, `cookies.rs`, robots cache); reqwest+rustls (default), wreq/BoringSSL (stealth) | `Policy::none()` redirects handled manually so each hop is re-validated. |
| Contexts/pages | `obscura-browser` (`context.rs: BrowserContext`, `page.rs: Page`) | Cookie jar per context (`CookieJar`), storage persisted per origin under `--storage-dir`, isolated copies for CDP contexts (`isolated_copy`). |
| Rendering | `obscura-render` (css.rs, style.rs, taffy layout, tiny-skia raster, cosmic-text) | Own CSS/layout/paint engine, CPU only. Pure Rust; no GPU. Screenshot and PDF (`obscura-browser/src/pdf.rs`) come from here. Fidelity is approximate (section 5). |
| A11y | `obscura-browser/src/accessibility.rs` | AX tree with `backendDOMNodeId`; MCP `browser_snapshot` gives an agent-readable tree. CDP `Accessibility.getFullAXTree` returned roles RootWebArea/heading/table/row/cell/link on the test page. |
| DOM to Markdown | `--dump markdown`, MCP `browser_markdown`, CDP `LP.getMarkdown` (`obscura-cdp/src/domains/lp.rs`) | Tables are emitted without the `| --- |` separator row (see section 5). |
| MCP server | `crates/obscura-mcp/src/lib.rs`, stdio (default) or `--http`; 38 tools, `--slim` = 9 | Includes mutating/powerful tools: `browser_evaluate`, `browser_click`, `browser_fill`, `browser_set_cookie`, `browser_get_cookies`, `browser_storage_state`, `browser_pdf`, `web_search` (Keenable API, env-gated). No read-only switch. |
| CDP | `crates/obscura-cdp` (`server.rs`, `dispatch.rs`, `domains/`): Accessibility, Browser, DOM, DOMSnapshot, Emulation, Fetch, Input, IO, LP, Network, Page, PDF, Runtime, Storage, Target | Raw-CDP probe of 13 methods all succeeded (see `raw/extras.json`). Per-connection OS thread plus own isolates, `--max-connections`. Optional `OBSCURA_CDP_TOKEN` bearer for non-loopback bind. |
| Workers | `serve --workers N` = N OS processes (`obscura-worker`), recycle by connections/RSS/age. In-page `Worker` is emulated in the page runtime, not a separate isolate (`docs/Architecture-overview.md`). Service workers are stubs. |
| Cancellation | `obscura-js/runtime.rs: arm_watchdog` (V8 terminate from a separate thread), `cdp_watchdog.rs`, CLI hard deadline (`obscura-cli/src/main.rs` ~1580, `process::exit(124)`), env `OBSCURA_SCRIPT_DEADLINE_MS`, `OBSCURA_FETCH_TIMEOUT_MS`, `OBSCURA_CDP_COMMAND_TIMEOUT_MS`. | Panic guards around ops (`catch_unwind`, `panic="unwind"` pinned). |
| SSRF | `crates/obscura-ssrf/src/lib.rs: is_forbidden_ip` (loopback, RFC1918, link-local incl. 169.254.169.254, CGNAT 100.64/10, benchmarking, multicast, unspecified, >=240/4, IPv6 ULA/link-local, IPv4-mapped/6to4/NAT64/Teredo unwrapping); `obscura-net/src/client.rs: validate_url` (literal hosts, `localhost`, scheme allow-list http/https/file), `SsrfGuardResolver` (re-checks DNS results), redirect re-validation. Opt-in: `--allow-private-network` or `OBSCURA_ALLOW_PRIVATE_NETWORK=1`. `obscura-render` (images/fonts) shares the same deny-set. | Tested in section 6. |
| Process isolation | None beyond OS process boundary. Page JS runs in-process in V8. `obscura-webgl` has its own seccomp+rlimit helper (`sandbox.rs`, `limits.rs`), but only for the optional WebGL helper. No seccomp/landlock/rlimit for the main process. | |

### SECURITY.md (summary of contents)
Private reporting via GitHub advisories or `hello@obscura.sh`; ack within 3 business days. In scope: egress/SSRF control without `--allow-private-network`; availability (defeating the V8 watchdog, CLI hard deadline or panic guards); memory safety in Obscura's own `unsafe`/ops; process and data integrity (cross-origin/cross-session reads of cookies, storage, bodies); TLS correctness. Out of scope: stealth/fingerprint behavior, anything behind an explicit opt-in, resource use within watchdog limits, benchmark-repo fixtures. It states plainly that page JS runs in-process through V8, in-process hardening "is not a substitute for operating system isolation", that it does not claim to contain a V8 exploit, and tells operators running adversarial input to use a container or VM with restricted network. The project is young (versioned 0.1.0-dev), so there are no published advisories history to assess.

### Upstream claims (not reproduced)
README: static HTML 51 ms vs Chrome ~500 ms; JS+XHR+fetch 84 ms vs ~800 ms. Benchmark repo (run 2026-09-11, older commit `01e1caa3`): WPT Core 83.3%, Relevant 86.8%, Full 67.6% subtest pass rate. These were not re-run.

## 3. Test setup (measured here)

Corpus (`corpus/`, served by `server.py` on 127.0.0.1:18080 only): `static_table`, `js_table` (table injected on DOMContentLoaded), `form`, `fetch_json` (list built from `fetch('/data.json')`), `article`, `js_compat` (22 feature probes: Map/Set, private fields, BigInt, Intl, named groups, structuredClone, URL, TextEncoder, MutationObserver, localStorage, crypto, canvas2d, Worker, WebAssembly, IntersectionObserver, rAF, timers, fetch, XHR, Blob). Also `/slow`, `loop*.html`.

Modes: plain HTTP GET (baseline); `obscura fetch --dump html` (one process per load); `--dump markdown`; `fetch --screenshot` (render); Chrome headless cold (`--dump-dom`, fresh temp `--user-data-dir`, `--virtual-time-budget=2000` only for the two async pages); `obscura serve` + raw CDP (persistent); Chrome persistent + raw CDP (`--remote-debugging-port`). 6 pages x 5 reps = 30 loads per mode per concurrency level; concurrency 1 then 4 workers. Correctness is graded against exact page truth (table matrices, list items, h1/h2, form field names, all 22 compat probes true). Memory = RSS and PSS summed over the whole process tree (psutil + `/proc/<pid>/smaps_rollup`, sampled every 2-10 ms), plus `ru_maxrss` of the largest single process. CPU = `wait4` rusage (one-shot) or tree CPU delta (persistent). Fresh Chrome profile each time; no personal profile, no GPU (`--disable-gpu`).

Caveat: one-shot Obscura loads finish in 7-9 ms, so tree samples are sparse; `ru_maxrss` and the batch peak are more reliable than per-load PSS. Latency is local-loopback only: no TLS, no internet, no heavy page.

## 4. Results (measured here; raw: `raw/bench_records.jsonl`, `raw/summary.csv`)

### Latency, concurrency 1 (p50 ms; p95 is dominated by the 50 ms timer in `js_compat`)
| Mode | Correct | Per-load p50 | Startup (blank page / server ready) | CPU per load p50 |
| --- | --- | --- | --- | --- |
| HTTP GET baseline | 15/30 (all 3 JS-dependent pages fail by construction) | 0.3 | n/a | n/a |
| Obscura one-shot html | 30/30 | 8.2 | 6.9 (`fetch about:blank`); 1.2 for `--version` | 7.9 ms |
| Obscura one-shot markdown | 30/30 (table cells parsed from markdown) | 8.4 | same | 8.2 ms |
| Obscura one-shot + screenshot | 30/30 screenshots valid (non-blank PNG 1280x720) | 15.9 | same | 15.6 ms |
| Obscura persistent CDP | 30/30 | 4.6 (nav 4.5, extract 0.1) | server ready 5.4 | 0.23 s for the 30-load batch |
| Chrome cold (`--dump-dom`) | 30/30 | 159.2 | 148.6 | 230.8 ms |
| Chrome persistent CDP | 30/30 | 8.1 (nav 7.4, extract 0.5) | browser ready 87.5 | 1.63 s for the 30-load batch |

Screenshots over CDP: Obscura 7.6 ms p50 vs Chrome 61.0 ms p50 (10/10 valid each).

### Concurrency 4 (30 loads total)
| Mode | Batch wall | Peak tree RSS | Peak tree PSS | Peak procs |
| --- | --- | --- | --- | --- |
| Obscura one-shot html | 0.44 s (c=1: 0.68 s) | 41 MB | 39 MB | 1 per job |
| Obscura persistent CDP (4 connections) | 0.24 s | 66 MB | 61 MB | 1 |
| Chrome cold | 1.63 s (c=1: 4.99 s) | 1,659 MB | 335 MB | 33 |
| Chrome persistent CDP (4 tabs) | 0.48 s | 1,715 MB | 414 MB | 19 |

Concurrency 1 peaks: Obscura persistent 66 MB RSS / 63 MB PSS vs Chrome persistent 1,382 MB RSS / 383 MB PSS (16 processes). RSS over-counts Chrome's shared pages; PSS is the fair figure.

### Idle and growth
| | Idle RSS | Idle PSS | After 600 loads (PSS) |
| --- | --- | --- | --- |
| Obscura serve | 28 MB | 26 MB (30 MB in the soak run) | 46 MB, flat from load 100 to 600 |
| Chrome headless | 1,227 MB | 350 MB (356 MB) | 390 MB, still creeping (+34 MB) |
600-load soak (`raw/soak.json`): 0 incorrect extractions on either; p50 load latency Obscura 4.9 -> 5.1 ms, Chrome 7.1 -> 7.1 ms.

### Correctness and JS compatibility
- All six pages extracted exactly (tables, JS-injected table, fetch-populated list, form fields, headings, links) in every Obscura mode: 240/240 graded loads (4 Obscura modes x 2 concurrency levels x 30); Chrome identical (120/120). All 22 `js_compat` probes true in both, including Worker/WebAssembly/canvas/IntersectionObserver presence.
- Caveats found: the `WebSocket` object is a stub (it fires `onopen` for a connection to a closed port, and no request reaches the server), so any site that needs a real socket will silently misbehave. Workers are emulated in-page. Real-world JS compatibility beyond these probes is not measured here.
- Markdown quality defect: tables come out as a header row then a blank line then rows with no `| --- |` separator row, so they are not valid GFM tables. Cells are right; a consumer must re-parse or normalize.
- Plain `--dump text` fuses cell text (`QuarterRevenueCost`); use markdown or html for tables.

### Rendering comparison
Obscura's screenshot of `static_table` is structurally close to Chrome's (heading, paragraph, 4x3 table, link in the same positions), with a different default font (sans vs Chrome's serif) and different viewport (1280x720 vs Chrome's default window). Only pixel-level plausibility was checked by eye on one page; no visual-diff metric.

### Cancellation and cleanup
| Case | Result |
| --- | --- |
| `fetch` on a 20 s page, SIGTERM / SIGKILL | exits in ~1 ms, nothing left |
| `fetch --timeout 2` on a 15 s page | returns error at 2.00 s, rc 1 |
| `serve` SIGTERM (1 process and `--workers 2`) | no orphans |
| `serve --workers 2` then SIGKILL on the parent | **both worker processes stayed alive** (killed by the test) |
| Chrome SIGKILL on the browser parent | its 14 helpers exited on their own |
| `while(true){}` at parse time under `serve` | one core pinned at 100% for about 30 s until the V8 watchdog fired; the session then recovered (eval worked). Under `fetch --timeout 4` the process exited at 5.0 s (hard deadline) |
So lifecycle control must come from the parent: put Obscura in its own process group or PID namespace (`bwrap --die-with-parent --unshare-pid` kills everything on parent death).

### MCP stdio, read-only page-to-markdown (`raw/mcp_*.json`)
Works. `initialize` 1.4-1.9 ms, `tools/list` 38 tools (9 with `--slim`), `browser_navigate` 10 ms, `browser_markdown` 0.7-0.9 ms on both a static table and a JS-injected table; process exits 0 when stdin closes. Defaults refuse loopback, `file://` and metadata IPs. Two points: (1) there is no read-only mode: `--slim` still exposes `browser_evaluate`, `browser_click`, `browser_fill`; a Docket adapter would have to filter the tool list and the `tools/call` names itself. (2) After a blocked `browser_navigate`, a following `browser_markdown` returns an empty non-error result, which is ambiguous to a caller. Navigating to `169.254.169.254` after `--allow-private-network` was not blocked and hung until a 30 s network timeout (only a closed address; no listener existed).

## 5. Security assessment (measured here; `raw/ssrf_raw.txt`, `raw/extras.json`, `raw/bwrap_raw.txt`)

Default (no flags) behavior of `fetch`, `serve`/CDP and `mcp`:
| Probe | Result |
| --- | --- |
| `http://127.0.0.1`, `localhost`, `[::1]`, `[::ffff:127.0.0.1]`, `0x7f000001`, `2130706433`, `0.0.0.0` | refused before any request (server hit log stayed clean) |
| `169.254.169.254`, `10.0.0.1`, `100.100.100.200` | refused |
| hostname resolving to loopback (`localtest.me`, public DNS) | refused by `SsrfGuardResolver` ("resolves to forbidden address ::1") |
| public page that redirects to a loopback URL (httpbin `redirect-to`) | "Forbidden redirect target: redirect target is an internal address" |
| page JS on `example.com`: `fetch`/XHR/`Image` to loopback | blocked, no request reached the local listener |
| page JS `fetch('file:///...')` | blocked |
| CDP `Page.navigate` to loopback | JSON-RPC error |
| CDP `Page.navigate` to `file://` | refused ("disabled; restart with --allow-file-access") |
| MCP `browser_navigate` to `file://` | refused |
| **`obscura fetch file:///etc/hostname`** | **allowed by default** (CLI deliberately sets `allow_file_access(true)`: "local user on their own files"). Do not use the CLI subcommand with model- or user-supplied URLs without scheme-checking first; use MCP/CDP, or pre-validate. |
| `ftp://` | refused |
| WebSocket to loopback | no network request is made (stub), so not a leak, but not a guard either |
With `--allow-private-network`, loopback pages and CDP navigation work as expected and page-JS requests to loopback reach the server (CORS still applies to `fetch`). That flag lifts the whole guard, so it must stay off in Docket except in the benchmark.

Process/isolation posture: page JS runs in-process in V8 150; no seccomp/landlock/rlimits on the main process; CDP on `serve` is unauthenticated on loopback unless `OBSCURA_CDP_TOKEN` is set (any local process can drive it; browser-origin/DNS-rebinding protections were not tested). Runaway JS is bounded (watchdog ~30 s, CLI hard deadline) but not instantly. Dependencies include unmaintained-advisory crates acknowledged by upstream. Obscura is young; one maintainer-controlled repository, 0.1.0-dev.

OS isolation (tested, no system changes): `bwrap` and `unshare` exist; unprivileged user namespaces work. With the exact pattern Docket's `services/browser-worker/sandbox.sh` already uses (`--unshare-user --unshare-net --unshare-pid --unshare-ipc --die-with-parent --ro-bind / / --tmpfs /home --tmpfs /tmp`), Obscura ran correctly (file read of /etc OK, MCP stdio OK across the namespace, in-namespace loopback server page to Markdown OK), host loopback was unreachable even with `--allow-private-network` (connection refused), and public hosts were unreachable (DNS failure). `/home` was empty inside.

## 6. How this compares to Docket's current browser path
Docket today (`crates/docketd/src/kernel/web.rs`, `services/browser-worker/{worker.py,sandbox.sh,portal.py}`, `kernel/browser.rs`): the kernel decides, a Python/Playwright adapter drives installed Chrome inside a no-network bwrap sandbox, and every request is routed through an allow-list of one synthetic portal origin (`allowed()` in `worker.py`, `route.abort("blockedbyclient")`, redirects not followed, pop-ups closed). There is no public-web fetch and no private-IP denial logic in Rust, because the design is "no network at all, only the portal". `kernel/browser.rs` separately does a Chrome `--dump-dom` of local files it wrote itself (`--host-resolver-rules=MAP * ~NOTFOUND`, CSP `default-src 'none'`). Consequence: Obscura's built-in SSRF guard is something Docket would gain only if Docket starts letting pages reach the real network; inside today's sandbox model it adds nothing security-wise. What Obscura could add is (a) a ~100x cheaper cold read path (7 ms and ~30 MB vs 150 ms and ~340 MB PSS) for static or lightly scripted pages, and (b) a Rust-native, no-Python, no-Node engine, which matches the Rust-native direction.

## 7. Recommendation

**Approved only for read-only capabilities**, as an optional backend behind Docket's own typed adapter, not a replacement for the Chrome/Playwright path.

Allowed integration mode:
1. One short-lived `obscura fetch --dump markdown|html|text` (or `scrape`) process per request, spawned by the Rust kernel, never a long-lived `serve`/CDP or MCP endpoint. A throwaway process gives clean cancel semantics, no state, no cookie jar, no orphans (when under `--die-with-parent`).
2. Kernel pre-validates the URL (scheme must be http/https: the CLI otherwise allows `file://`), enforces its own allow-list, never passes `--allow-private-network` or `--identity`/`--storage-dir`, and sets its own hard timeout plus `--timeout`.
3. Run inside the existing `bwrap` pattern: private PID/IPC/UTS, read-only root, tmpfs home/tmp, `--die-with-parent`. For local/synthetic pages keep `--unshare-net` (works, tested). For the real internet, a network namespace cannot restrict to "public only"; either rely on Obscura's SSRF guard plus kernel URL/IP pre-checks (defense in depth, tested above) or put a Docket-owned egress proxy in front via `--proxy` (not tested here). Add rlimits (CPU, address space) via the launcher because Obscura sets none.
4. Wrap output as untrusted data (as Docket already does for page content) and normalize Markdown tables (separator row missing).
5. Keep Chrome for anything interactive, authenticated, form-submitting, WebSocket-dependent, or visually exact.

Why not higher: only synthetic pages measured; real-site compatibility and the upstream WPT/real-world numbers are unverified here; WebSocket is a stub; MCP has no read-only mode; 0.1.0-dev software with a 128 MB unstripped binary; no process-level hardening; orphan workers after parent SIGKILL; `fetch` CLI allows `file://`.

Why not "requires further verification" or "rejected": on the questions asked, correctness 240/240 on JS and non-JS extraction, default-deny SSRF held on every probe including DNS, redirect and encoding tricks, cancellation/cleanup is simple for one-shot use, memory is flat over 600 loads, and the licenses are compatible. Before any promotion beyond read-only: run a real public-page corpus (not done), fuzz/soak against hostile pages, test egress-proxy mode, and decide on a pinned, stripped, reproducible build.

## 8. Files here
- `bench.py`, `common.py`, `cdp.py`, `summarize.py`: benchmark harness. `server.py` + `corpus/`: synthetic site. `extras.py`: CDP SSRF/coverage/watchdog/cancellation. `mcp_test.py`, `ssrf_tests.sh`, `bwrap_test.sh`, `soak.py`, `watchdog_probe.py`.
- `raw/`: `bench_records.jsonl` (every load), `summary.csv|json`, `failures.json` (30 failures, all HTTP-baseline on JS pages), `extras.json`, `ssrf_raw.txt`, `mcp_*.json`, `bwrap_raw.txt`, `soak.json`, `watchdog_probe.txt`.
- Reproduce: `python3 server.py 18080 &`, then `python3 bench.py --obscura <bin> --reps 5 --modes startup,http,obscura_cli_html,obscura_cli_md,obscura_cli_render,chrome_cold,obscura_cdp,chrome_cdp --conc 1,4`, then `python3 summarize.py`. Build binary with the command in section 1.
