# Merge readiness of the parallel branches

Status: **Committed merge is clean; all three full unit-suite runs are green.** This is Linux unit/merge readiness, not a completed model-backed release gate. Inspected on 2026-10-12 in `/tmp/docket-parallel-5`, branch `parallel/docs-and-readiness`. This report and the documentation updates are intentionally **uncommitted**. No merge, push, model call, integration test or real-library operation was performed.

## Branches and exact order

The first branch point and inspected `main` are both `1393083a4b717a3cd65783075fdc7a34023d0358`. The committed stacked tip is `3448c08408eb84b08ce250afac0b244f25d59e8e`. Batch 5 starts at that tip and adds working-tree documentation only.

| Order and branch | What it adds | Commit tip | Main risks | Fresh verification |
| --- | --- | --- | --- | --- |
| 1. `parallel/lock-and-timing` | Per-library advisory writer lock, question phases and immediate progress | `0917e4f` | Unix imports, cooperating writers only | Included in the three final-tip unit runs |
| 2. `parallel/readers-and-backup` | Text/Markdown/CSV/HTML readers, verified backup/restore, hostile gold variants | `0a49e57` | Linux restore, untrusted inputs, new gold data unevaluated | Included in the three final-tip unit runs |
| 3. `parallel/ops-and-feedback` | Session-test deflake, file job results, purge/cleanup, doctor, private feedback and redaction | `47489ea` | Additive migration, privacy masking is incomplete | Included in the three final-tip unit runs |
| 4. `parallel/email-and-mcp` | Bounded email snapshots and scoped, model-free read-only MCP | `3448c08` | MIME edge cases, lexical-only MCP, external clients untested | Email: 1,951 full-suite passes; MCP: 1,966, then 22 focused passes |
| 5. `parallel/docs-and-readiness` | This audit, updated README and architecture reference | `3448c08` plus uncommitted docs | Reconcile pre-existing main-side documentation edits | Final-tip runs below; no production-code changes in batch 5 |

Historical branch tips were not individually rerun during this audit. The fresh runs cover the complete stacked implementation. The MCP full-suite run preceded the final help text/email-preview test; the following focused tests passed, and all three batch 5 runs exercise the final committed code.

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':40,'rankSpacing':46},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("Inspected main") --> B("Writer coordination and question timing")
    B --> C("Text readers, snapshots and hostile fixtures")
    C --> D("Operations, job details and private feedback")
    D --> E("Email snapshots and read-only MCP")
    E --> F("Review readiness and documentation")
    F -.-> G("Commit documentation only when requested")
    G -.-> H("Recheck main and perform authorised merges")
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class A,B,C,D card;
    class E,F key;
    class G,H off;
```

The stack is ordered by dependency; documentation is left for review, and no merge was performed.

For a later authorised integration, use this order: `parallel/lock-and-timing` → `parallel/readers-and-backup` → `parallel/ops-and-feedback` → `parallel/email-and-mcp` → `parallel/docs-and-readiness` **after its documentation has been reviewed and committed**. On the inspected main these can be fast-forward merges in that order. Merging the batch 4 tip once also brings in batches 1–3. Batch 5 currently has no extra commit; merging its current ref would not include these uncommitted documents. Recompute compatibility if main changes; do not rebase the stack onto an actively experimenting checkout as part of this report.

## Main comparison and merge-tree result

| Check | Recorded result |
| --- | --- |
| Files where committed main moved after the first branch point | **None.** `git diff 0917e4f^ main --name-status` produced no entries |
| `git merge-tree --write-tree main HEAD` | Exit 0, no conflicts; tree `f0829027d012630bb23fdce26d2d4699f7f0998b` |
| Committed implementation versus main | `git diff --stat main HEAD`: **78 files changed, 4,872 insertions, 156 deletions** |
| Main ancestry | Main is the first branch point and an ancestor of the stacked tip |
| Batch 5 working tree | Only README, architecture and this new report are changed; none staged or committed |

`merge-tree` constructs a Git tree without updating branches or working files. Its first sandboxed attempt could not write Git objects; the authorised retry succeeded. The report covers committed trees, not a hypothetical merge of uncommitted files.

The main checkout already has uncommitted documentation work, including a substantially expanded part 18. That expanded part 18 was read as the documentation baseline and updated **only in this worktree**, preserving its structure. Main's research files and unrelated deletions/edits remain untouched. Reconcile those working-tree changes before any eventual checkout or merge; the clean committed merge result does not certify a clean main working tree.

## Three full unit-suite runs

Each run used the existing interpreter, `PYTHONPATH=/tmp/docket-parallel-5/backend/src`, a fresh temporary `DOCKET_DATA_DIR`, empty HIP/ROCR/CUDA device visibility and offline Hugging Face settings. Only `tests/unit` ran. Runs were sequential, with no fail-and-rerun filtering.

| Run | Passed | Failed / errors / skipped | Pytest duration |
| --- | --- | --- | --- |
| 1 | 1,967 | 0 / 0 / 0 | 220.75 s |
| 2 | 1,967 | 0 / 0 / 0 | 207.33 s |
| 3 | 1,967 | 0 / 0 / 0 | 199.11 s |

**No flaky test was observed:** all three runs exited 0 with 1,967 passes each, totalling 5,901 test executions, no failures, errors or skips. Three green runs cannot prove that a test can never be flaky. The old session-identity test now retains the session objects and compares identity deterministically rather than comparing reusable `id()` values after destruction.

Included regression coverage verifies process contention, killed/stale lock owners, bounded waiting, re-entrancy, unlocked readers, fake-gateway phase totals, original-byte preservation, encoding/CSV/HTML/email locators, interrupted/corrupt backups, missing blobs, scoped MCP reads, source revocation, feedback review/export, redaction and the offline socket guard.

## Defaults, prompts and retrieval audit

| Audit | Finding |
| --- | --- |
| Existing Settings defaults | AST comparison against main found **no changed or removed existing defaults** |
| New Settings fields | `feedback_enabled=False`, `mail_max_bytes=67108864`, `mail_max_messages=1000`; all defaulted |
| Existing prompts and hybrid retrieval | No changes under the prompt package or to the hybrid-retrieval implementation |
| Query orchestration | Diff retains existing gateway calls, options, retrieval arguments and repair text; adds timing spans, optional progress and result fields |
| Public compatibility | Added keyword arguments and result fields are optional; old eval files load without phase maps |
| New-interface ranking | MCP explicitly uses the existing lexical leg and performs no inference; it does not replace or alter UI/CLI hybrid search |
| Intake behavior | Supported extensions intentionally expand and email bounds are new; new evidence can change answers after explicit ingestion |
| Gold data | Added hostile corpus/gold files; existing gold files and corpora were not rewritten |

Timing records exclusive wall time; nested/overlapping spans do not inflate the sum. The seven requested phases have zero entries when skipped, plus overhead and optional compute. No default model, prompt, sampling value, router choice or existing retrieval algorithm was changed. Newly supported content and the MCP interface have their stated new behavior; they are not evidence of improved answer accuracy.

## Migration and platform audit

The single new migration is revision `c9f2a4b56d03`, directly after main's `b8e1f3a45c92`. Alembic reports exactly one head. It creates the per-file results table, unique job/path constraint and job index; it does not rewrite existing rows or add required columns to an existing table. Downgrade removes only the new table/index.

The unit migration rehearsal creates a temporary database at the previous head with existing workspace data, copies it with SQLite backup, upgrades/downgrades **only the copy**, verifies the existing data survives both steps and confirms the original temporary database bytes remain unchanged. It runs in every full suite. No user database or home backup was rehearsed. Simultaneous startup migrations and packaged upgrades were not tested; the writer-lock tests do not certify concurrent schema upgrades.

| Platform issue | Consequence |
| --- | --- |
| Module-load `fcntl` imports in writer locking and doctor | **Windows startup blocker**, not just an unverified test path; needs a platform adapter or safe feature gating |
| Module-load `os.register_at_fork` in writer locking | Also Unix-specific; reinforces the Windows limitation |
| Linux `renameat2(RENAME_EXCHANGE)` restore | Other platforms or unsupported filesystems get a plain unavailable error; no unsafe swap fallback |
| Private feedback and export file flags | Unix file flags, permissions and positional reads need review before Windows support |
| macOS | Unit suite not run there; restore unavailable without a platform-specific atomic-exchange implementation |

The README now states Linux as the verified target for these operations. A clean Linux merge is not cross-platform readiness.

## CLI and setting help

Read-only help inspection used Typer's unit-test runner and a temporary data directory; it did not run command bodies or contact Ollama.

| New command | Help verified |
| --- | --- |
| `docket backup [DESTINATION]` | `backup --help`, destination and directory/ZIP description |
| `docket restore PATH [--force]` | `restore --help`, path and force behavior |
| `docket sources purge NAME [--yes]` | `sources purge --help`, disconnected source and confirmation option |
| `docket library clean [--apply]` | `library clean --help`, preview default and apply option |
| `docket doctor` | `doctor --help`, no library changes or model loading |
| `docket feedback review ITEM_ID` | `feedback review --help`, expected/span/unanswerable options |
| `docket feedback export --gold-draft [--out]` | `feedback export --help`, draft-only export and destination |
| `docket mcp` | `mcp --help`, lexical/read-only behavior and local client configuration |

The feedback command group is also listed and has help. `docket --help` lists **all three new settings and defaults**: `DOCKET_FEEDBACK_ENABLED=false`, `DOCKET_MAIL_MAX_BYTES=67108864`, `DOCKET_MAIL_MAX_MESSAGES=1000`. Phase timing adds no setting. The writer wait is an optional service argument with a five-second default, not an undocumented new environment variable.

## Remaining risks and unverified work

- **Release gate outstanding:** no GPU inference, model-backed gold gate, eval run, integration suite, real-document accuracy check or latency benchmark was permitted. The new intake adapters still need that gate before release.
- **Portability outstanding:** Windows cannot currently import the new lock modules; macOS and non-Linux restore are not supported by this implementation. The audit records this instead of claiming portable packaging.
- **Coordination limits:** advisory locking protects cooperating Docket writers, not arbitrary external writers or untested network filesystems. Readers may observe a retiring candidate and must retry. Restart old windows after restore.
- **Read-only MCP limits:** synthetic unit protocol clients only, no editor/browser client interoperability test. Lexical ranking has no semantic model leg. SQLite WAL reader bookkeeping can change shared-memory state; no Docket library records, evidence or settings are written.
- **Email limits:** only synthetic `.eml`/`.mbox` coverage, no production mailbox corpus or proprietary `.msg`. Attachments are metadata only. Message overflow is explicitly partial; a size overflow is refused.
- **Privacy limits:** private local capture contains original question/answer text, backups include it, and storage is not encrypted. Redaction is pattern masking. Exported quotes may change and require sanitized-corpus review. A client can forward MCP content elsewhere.
- **Security limits:** hostile variants are data and verbatim-span checks, not evidence of prompt-injection immunity or a full parser sandbox. The fake-gateway socket audit is path-specific.
- **Documentation state:** requested documentation remains uncommitted. The main checkout's unrelated working-tree changes must be reconciled separately. No integration merge has been performed.

## Documentation and diagram verification

Batch 5 changes exactly `README.md`, `Upgrade/18-current-architecture.md` and `Upgrade/21-merge-readiness-parallel-branches.md`. The architecture is explicitly scoped to the stacked implementation, preserves the expanded main-side layout and updates the table of contents, supported adapters, storage, settings and disconnected-capability list.

All **26 Mermaid diagrams parse** with the locally cached **Mermaid 11.17.2**: 25 in part 18 and one in this report. A static check also rejected source names, nonvertical flowcharts and semicolons in sequence messages; none were found. Browser rendering and older Mermaid versions were not verified. Parsing uses the locally cached Mermaid package and DOM support without downloading or installing packages. No HTML page or Artifact is generated. Diagrams use component names, vertical flowcharts, the repository init header, grey rounded cards and muted green highlights; sequence messages contain no semicolons.

## Batch 4 completion record

Task F is commit `90a9359`; Task G and the final email folder-preview/help wiring are commit `3448c08`. Both are on `parallel/email-and-mcp`, inherited by this documentation branch.

| Task | New tests | Decisions and verification |
| --- | --- | --- |
| F: email readers | 13 cases in `test_mail_family.py` | Standard library only, immutable snapshots, one unit per message, offset/hash identity, metadata-only attachments; 1,951 full-suite passes |
| G: MCP | 16 cases in `test_mcp.py`, including final preview consistency | Small dependency-free stdio subset, lexical ranking, scoped session handles, bounded complete passages; 1,966 full-suite passes before final focused check, then final-tip reruns above |

Task F changed these files under `backend/`:

- New reader and tests: `src/docket/infra/parsing/mail_family.py`, `tests/unit/test_mail_family.py`.
- Settings and immutable snapshot handoff: `src/docket/core/config.py`, `src/docket/infra/evidence/manager.py`.
- Discovery/recipe/location wiring: `src/docket/infra/parsing/filecheck.py`, `src/docket/infra/parsing/recipes.py`, `src/docket/infra/retrieval/resolver.py`.
- Intake and notices: `src/docket/services/ingestion/pipeline.py`, `src/docket/interfaces/cli/quiet.py`.
- UI supported formats: `src/docket/interfaces/cli/tui/fake_data.py`, `src/docket/interfaces/cli/tui/overlays.py`, `src/docket/interfaces/cli/tui/real_backend.py`.

Task G changed `src/docket/interfaces/mcp.py`, `tests/unit/test_mcp.py`, `src/docket/interfaces/cli/main.py`, `src/docket/services/sources/scan.py` and `src/docket/services/sources/suggest.py`. The last two complete email discovery in folder previews; the CLI update also exposes all new settings in root help. No packages were installed. Real mailbox fidelity, model-backed answer quality and third-party MCP clients remain unverified, as recorded above.
