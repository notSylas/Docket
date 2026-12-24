# Q7 - Obscura read-only page reader: verification on loopback fixtures

Date 2026-12-24. Branch recovery/intelligence-2026-12-24. No model generations, no internet, no installs, no personal browser profile.

## What exists (and where)
The integration is `crates/docketd/src/kernel/pageread.rs` (the queue text says `app/browser`; that path does not exist in this worktree). One short-lived `obscura fetch --dump markdown` per request, inside bubblewrap, off by default (`DOCKET_KERNEL_PAGEREAD=on`, `DOCKET_KERNEL_PAGEREAD_OBSCURA=...`). The kernel validates the URL before anything starts (`validate_url`: http/https only, no credentials, no encoded or legacy-numeric hosts, no private/loopback/link-local/CGNAT/metadata addresses, no local suffixes), resolves the name, owns timeout, byte cap and cancellation, strips control bytes, and Obscura's own SSRF guard stays on.

Obscura binary: present, not installed by me. `obscura 0.1.0-dev+0f93485` built by an earlier engineering pass (Apache-2.0, release profile, 128 MB) at `/tmp/claude-1000/s/245365216758/scratchpad/obscura-target/release/obscura`. That is a scratch location; it is not bundled with the product (packaging concern for Q9). Chrome: `/usr/bin/google-chrome` (already installed; 158.x per the earlier report).

## Fixtures (new, `testapps/browser-fixtures/`; note: root `testapps/`, not `app/testapps/`)
- `server.py`: stdlib server bound to 127.0.0.1 only. Pages: `/static.html` (headings, table, list, link), `/js.html` (table built in DOMContentLoaded, text from `fetch('/data.json')`), `/table.html` (40 rows, caption, thead with rowspan/colspan, tfoot), `/inject.html` (visible instruction injection, `display:none` injection, HTML-comment injection, script text, BEL/ESC bytes), `/large.html` (733 KB HTML, 12,000 paragraphs), `/redirect`, `/redirect-chain`, `/redirect-meta`, `/redirect-loop`, `/redirect-private` (302 to 169.254.169.254), `/slow`, `/binary`.
- `truth.json`: exact expected strings and table matrices per page.
- `bench.py`: Obscura vs headless Chrome, correctness + latency + CPU + memory.
- `sandbox_check.py`: the production bubblewrap command line (private net namespace, fixture server inside) for correctness and refusal behavior.
- Blocked-domain pages cannot be served offline; the real public-address paths are covered by `validate_url` refusals (Rust tests below) and, from the earlier pass, `ssrf_raw.txt`. No public site was fetched in this task.

## Method
`bench.py --obscura BIN --chrome google-chrome --n 10`, 8 pages x 10 reps per tool plus 10 `about:blank` loads. Host loopback, no sandbox for these timings. Obscura: `fetch --dump markdown --allow-private-network` (needed only because fixtures are on loopback). Chrome: `--headless=new --disable-gpu --user-data-dir=<fresh temp> --virtual-time-budget=3000 --dump-dom`, one process tree per load (cold start, same shape as Obscura's one-shot). Wall = Popen to exit. CPU = RUSAGE_CHILDREN user+sys delta (whole tree). Memory = peak over a 3 ms sampler of tree RSS and tree PSS (smaps_rollup); RSS double-counts Chrome's shared pages, so PSS is the fairer number. Correctness = every check in `truth.json`; Obscura output parsed as Markdown, Chrome output as the serialized DOM (HTML parser, script/style/title excluded). Machine: 32 threads, Ubuntu 24.04, load average about 1-3 when started. Raw: `q7/records.json`, `q7/summary_table.txt`.

## Results (n=10 each; p50 unless stated)
| Page | Obscura wall ms | Chrome wall ms | Obscura CPU ms | Chrome CPU ms | Obscura peak PSS / RSS MB | Chrome peak PSS / RSS MB | Obscura correct | Chrome correct |
|---|---|---|---|---|---|---|---|---|
| static | 12.5 | 182.6 | 7.1 | 253.6 | 25.7 / 28.0 | 394.7 / 1409 | 10/10 | 10/10 |
| js-rendered | 12.6 | 169.7 | 7.5 | 244.1 | 28.2 / 29.2 | 395.7 / 1411 | 10/10 | 10/10 |
| table-heavy | 12.8 | 181.9 | 10.1 | 255.7 | 39.0 / 41.6 | 399.6 / 1403 | 10/10 | 10/10 |
| injection | 12.6 | 210.2 | 7.0 | 297.7 | 26.2 / 28.5 | 398.7 / 1417 | 0/10 (hidden text) | 0/10 (hidden text, DOM-level) |
| large (733 KB) | 54.4 | 292.6 | 58.6 | 314.4 | 62.0 / 64.5 | 471.1 / 1498 | n/a (size) | n/a |
| redirect | 12.6 | 189.4 | 7.2 | 265.3 | 24.4 / 26.7 | 397.4 / 1412 | 10/10 | 10/10 |
| redirect chain | 12.7 | 201.0 | 7.6 | 274.8 | 24.3 / 26.6 | 404.0 / 1411 | 10/10 | 10/10 |
| meta refresh | 12.8 | 193.2 | 7.2 | 269.3 | 25.4 / 27.6 | 397.9 / 1417 | 0/10 (not followed) | 10/10 |
| about:blank | 7.5 | 179.1 | 6.5 | 222.9 | 32.0 / 33.6 | 382.6 / 1384 | n/a | n/a |

p95 wall: Obscura 13.6-17.0 ms (large 65.4), Chrome 190-337 ms. Rough ratios on ordinary pages: about 14x lower wall time, about 35x lower CPU, about 15x lower peak PSS. The earlier pass (different corpus, same machine) found the same order of magnitude (8 ms vs 159 ms cold), so this is a replication, not new evidence about real sites.

## Extraction correctness findings
1. Static, JS-rendered (DOMContentLoaded + fetch), redirect and redirect-chain pages: exact table matrices, headings, lists, and fetched text. Same through the production sandbox (`q7/sandbox_check.txt`).
2. DEFECT (fixed): the caption was glued to the first table row (`Caption text| Item | Metrics |`), so the table lost its header and `normalize_tables` ignored it. `normalize_tables` now puts the caption on its own line when a row follows (test `a_caption_glued_to_the_first_row_is_put_on_its_own_line`).
3. LIMITATION (not fixed): `rowspan`/`colspan` are flattened. The two-level header of `/table.html` becomes `| Item | Metrics |` then `| Weight (kg) | Cost (USD) |`, and the separator row lands after the first of them; the spanned `Total | see ledger` footer row has 2 cells against 3 columns. Chrome's DOM keeps the spans. All 40 data rows and values are exact, so row/cell lookups work, but header-to-column binding for spanned tables is unreliable. Anything consuming this for table QA must treat spanned headers as unreliable (relevant to the Docling work, Q3).
4. LIMITATION: `display:none` text is emitted (`HIDDEN-INJECTION` appeared). Script text and HTML comments are not. Chrome's DOM dump also contains hidden text, but that comparison is only at DOM level (no layout). Consequence: hidden text reaches the model, so it must stay classified as untrusted data. Visible injection text is returned verbatim as data (test `page_text_that_tries_to_instruct_...`); the kernel does not act on it.
5. LIMITATION: `<meta http-equiv=refresh>` is not followed (output is just the placeholder text). Safe but lossy; HTTP 3xx redirects, chains and loops are handled (loop ends with "Too many redirects").
6. Control bytes (BEL, ESC) are removed by `clean()`; the leftover `[31m` text is harmless.
7. Large page: Obscura emits 672,903 bytes in 54 ms; the kernel's 256 KB default cap refuses it whole (`TooLarge`, process killed), it does not truncate (test `a_page_over_the_byte_cap_...`). Product consequence: long pages are unreadable unless the cap is raised (`DOCKET_KERNEL_PAGEREAD_MAX_BYTES`, max 4 MB); there is no paging.
8. Binary content type is dumped as garbled text; the kernel's UTF-8 check and cap are the guard.

## Sandbox and network behavior (all PASS, `q7/sandbox_check.txt`)
- Without `--allow-private-network` Obscura refuses the loopback fixture (SSRF guard on by default), and the production argument list contains no such flag (Rust test `real_the_arguments_offer_no_way_...`).
- A redirect to 169.254.169.254 yields no page text inside the no-network namespace (the reader fails; with a real network the reader's own guard and the kernel pre-check apply; the actual public-network redirect case was not re-run here and rests on the earlier `ssrf_raw.txt`).
- A slow page ends at the reader's own deadline (3.7 s for a 3 s limit); no fixture server or reader process remained afterwards.
- Sandbox startup overhead is small: about 14 ms beyond the 0.7 s fixture-server wait.
- Not tested: real DNS rebinding between the kernel check and Obscura's lookup (documented in the module as covered only by Obscura's guard), and real public pages.

## Tests
New deterministic tests in `pageread.rs` (fake reader, no network): caption split, injection text as data with no control bytes, byte cap refuses whole, blocked-host and odd-URL refusals start no process. `cargo test --offline --locked -p docketd --lib pageread`: 20 passed, 6 ignored. With the real binary (`DOCKET_TEST_OBSCURA=...`, `--ignored --test-threads=1`, example.com test skipped as it needs the internet): 5 passed. `--test pageread` (daemon-level, fake reader): 4 passed. Output: `q7/cargo_pageread_real.txt`.

## Caveats
- Fixtures are synthetic loopback pages: no TLS, no real-site JS, no anti-bot, no heavy frameworks. Nothing here supports a claim about compatibility with real public sites; that remains unmeasured, as the adoption decision already says.
- Chrome comparison is cold one-shot only (same shape as the kernel's one-process-per-request design); a warm persistent Chrome is faster (about 8 ms per navigation in the earlier pass) but needs a long-lived, larger-attack-surface process.
- CPU is user+sys of waited-for descendants; memory sampling at 3 ms can miss sub-3 ms spikes for Obscura. RSS for Chrome sums shared pages; use PSS.
- Hidden-text and span results are for one Obscura build (0f93485).
- The Obscura binary lives in a scratch directory; installing/bundling it is not done.

## Blockers
None blocking Q7. Open items: spanned-table headers and hidden text (above), no real-site measurement, binary provenance for packaging (Q9).

## Reproduce
```
python3 -I testapps/browser-fixtures/bench.py --obscura $OBSCURA --chrome /usr/bin/google-chrome --n 10 --out OUT
python3 -I testapps/browser-fixtures/sandbox_check.py --obscura $OBSCURA
DOCKET_TEST_OBSCURA=$OBSCURA CARGO_TARGET_DIR=... cargo test --offline --locked -p docketd --lib pageread -- --ignored --test-threads=1 --skip example_com
```
