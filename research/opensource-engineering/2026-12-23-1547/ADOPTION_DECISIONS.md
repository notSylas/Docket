# Adoption decision record (2026-12-23)

Evidence level: S = source-confirmed, B = locally benchmarked, T = deterministic tests, I = integrated in production code. Details in catalog/*.md, obscura/OBSCURA_REPORT.md, structure-rebuild/REPORT.md.

| Mechanism | Decision | Confidence | Evidence | Status |
|---|---|---|---|---|
| Obscura (read-only page reading, isolated process) | INTEGRATE (optional, default off) | medium | S, B, T, I | `browser.read_page`, commit e7ddc71. Real public sites unmeasured; Chrome stays for interactive/authenticated work |
| Obscura MCP / CDP / direct crate | REJECT for now | high | S, B | MCP has no read-only mode; in-process V8 unsuitable for the main daemon |
| Docling DoclingDocument items (bbox, row_header, captions) instead of markdown re-parse | ADAPT | high on value, accuracy gain unmeasured | S | NOT implemented; highest-value intelligence follow-up. Pin Docling version |
| KAG | REJECT | high | S | Needs OpenSPG server + graph DB; its math step runs generated Python unsandboxed |
| PageIndex | REJECT (tree navigation DEFER) | medium | S | Many LLM calls; bounded verify-and-repair loop only as an idea |
| RAGFlow | REJECT stack; ADAPT 5-number chunk position | medium | S | Current HEAD is a Go rewrite; needs MySQL/Redis/index engine |
| Kotaemon | ADAPT (phrase-search fallback only) | medium | S | Highlight by page+phrase; Docket already stores bbox |
| Goose agent loop / session store / providers | REJECT as dependencies | high | S | Would be a competing orchestrator and second conversation store |
| Goose retry, compaction, unicode-tag + schema hygiene | ADAPT | medium | S | Not implemented |
| rmcp MCP client | DEFER (INTEGRATE later) | medium | S | Every MCP call must pass Docket's approval gate |
| DataFusion executor | DEFER | high | S | One-day throwaway spike proposed (go bar in catalog) |
| Smart Turn v3.2 via ort in Rust (wavekat-turn code as reference) | ADAPT | high on feasibility | S | Not implemented; removes a Python hop |
| LiveKit turn model / pipecat / livekit-agents | REJECT | high | S | Model license limited to LiveKit Agents |
| Pipecat uninterruptible frames, livekit false-interruption resume | ADAPT | medium | S | Not implemented |
| opensky guard logic, opensky-desktop step hygiene | ADAPT (MIT notice kept) | medium | S | Not implemented; Wayland has no general solution, stay X11 + AT-SPI |
| opensky-desktop helpers; UI-TARS executor | REJECT | high | S | Spawns system python; pixel-only, no safety model |
| Graphiti temporal facts (valid_from/to, supersession) without graph DB | ADAPT | high | S | Not implemented |
| Graphiti LLM auto-invalidation | REJECT | high | S | Conflicts with propose-only memory |
| Pipali dream consolidation | DEFER | medium | S | Costs generations |
| Khoj | REJECT | high | S | AGPL-3.0 |
| Jan, LocalAI, Promptfoo | NOT STUDIED | - | - | Out of time; no claim made |

## Integration work done (local commits, nothing pushed)
- c5a06b8 fixture generation traffic goes to a throwaway ledger; canonical ledger unchanged (150 lines).
- b3be6de / 69cb344 `answer_status` on `/v1/kernel/turns` + desktop label; version-bound follow-ups on the live path over the one conversation store; cancelled turn leaves no running action.
- a055985 `structure-rebuild` refuses to rebuild outside the evidence scope (real defect: coverage-0 record could overwrite a good one); 17 new tests.
- e7ddc71 optional Obscura read-only page reader.

## Tests (final)
Python unit: 5273 passed, 4 skipped. Rust: docket-proto 38, docketd lib 108 (+3 ignored), api 74, kernel 136; desktop 6/6.
Mnemosyne reminder test: could not be reproduced as failing (passes alone and in the full kernel suite, 3 full runs).

## Generation usage
0 of 32 used. Canonical ledger: 150 lines, 4 historical spurious `m-gen` lines (113-116) kept.

## NOT done / unverified
- Real-model re-measure: paraphrased injection v1 fix, a078, real multi-turn follow-up (needs the 32-generation allowance).
- Desktop app not launched; status label only unit-tested. Voice still has its own conversation store; voice phases/timing not wired.
- Computer control: mock only. Packaging, Linux preview build, Windows/macOS: not attempted.
- No independent withheld evaluation exists; no accuracy claim is made.
- PDF page/bbox rebuild unverified (needs LibreOffice); BUILDER_VERSION does not track chunk-recipe changes.
