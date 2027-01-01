# 01. Porting Docket to Windows and macOS

Written 28 December 2026 from the `rust-app` branch (head `aff82e04`). Docket runs only on Linux today. This document
says what ties it to Linux, what each tie protects, what to put in its place on Windows and macOS, and in what order.

Everything stays on the machine. No step here adds a cloud dependency. Build-time downloads (crates, wheels, models) are
the only network use, and they can be mirrored.

Update, 2 January 2027: part of this is built (`agent/platform`, `docket/core/platform.py`). What is ported, what was
tested and what is still missing is in `docs/development/TECHNICAL_DEBT.md`. The text below is as first written.

## 0. How to read this

**Claim labels**

| Label | Meaning |
|---|---|
| **Verified** | Read in the code or in a repository file, with the path. External facts marked Verified have a link. |
| **Proposed** | A design suggested here. Nothing of it exists yet. |
| **Unverified** | Believed, or reported by a weak source, and not checked. Test it before relying on it. |

Nothing was built or run to write this. "Would fail to compile" means the code uses a Unix-only API with no
platform guard, not that a build was tried.

**Effort** is relative size, not a time estimate: **S** one file or function, **M** one module, **L** a subsystem with a
new design, **XL** a new security design with its own tests and review.

**Terms**

| Term | Meaning |
|---|---|
| daemon, `docketd` | The trusted local Rust service. It owns the library and answers over a local socket. |
| worker | The Python process (`agent/python`) the daemon starts for parsing and some query paths. |
| window | The desktop app: Tauri (`desktop/tauri` + `frontend`), or the older egui app (`desktop/legacy`). |
| sandbox | A child process that cannot see the user's files or the network. Today made with `bwrap` (bubblewrap). |
| fail closed | When a protection is not available, the feature refuses to run. It never runs unprotected. |
| IPC | Inter-process communication: how two local processes talk. |

## 1. The short answer

1. **Nothing is abstracted per platform.** A search for `target_os` in `agent/`, `desktop/tauri/src`, `voice/runtime/src`
   and `computer-control/src` finds nothing (**Verified**). Unix APIs are used directly in the protocol crate, the daemon,
   the knowledge crate, the window, the voice runtime and the Python package. The daemon would not compile for Windows.
2. **The hard part is security, not syntax.** Six protections come from the Linux kernel: caller identity on the socket,
   the private approval channel, path resolution that cannot escape a folder (`openat2`), atomic exchange of two names,
   sandboxes (`bwrap`), and "the child dies with the parent". Each needs a real replacement, not a stub.
3. **Several features can be left out of a first release** and keep the product useful: computer control, the controlled
   browser, the page reader, the test applications, voice, legacy Office formats, the egui window.
4. **One item is easy to miss: the document sandbox.** PDF, DOCX, HTML and mail parsing (all in Python) and PDF table
   checking refuse to run without `bwrap`. Without a replacement, a ported build cannot import PDFs or DOCX. Text,
   Markdown, CSV, XLSX and PPTX are read by the Rust daemon itself and do not need it.
5. **The launchers are bash** (`docket`, `scripts/launch/*.sh`, `packaging/*`). They hold real product logic (which
   settings the daemon gets). That logic has to move into Rust or be rewritten per OS.
6. **macOS on Intel is not a target.** `lancedb` 0.39.0 and `torch` 2.14.0 publish no Intel macOS wheels (section 9).
   Target Apple silicon.

### Choice to make first: native port, or Linux inside Windows

| Option | What it is | Cost | Notes |
|---|---|---|---|
| WSL2 (Windows only) | Run the unchanged Linux build in the Windows Subsystem for Linux, window through WSLg. | S | **Proposed, Unverified.** Fastest way to have Docket on a Windows PC. Check: unprivileged user namespaces for `bwrap`, keyring, microphone, GPU, and reaching an Ollama server (a Windows-host server is not loopback from inside WSL2 in the default network mode, and Docket keeps the planner on a loopback server unless both remote opt-ins are set). Simplest is Ollama inside WSL2. |
| Native | This document. | XL | Needed for a product a non-technical user installs. |

There is no equivalent shortcut on macOS short of a Linux virtual machine.

## 2. What runs, and where the OS shows through

```mermaid
flowchart TB
    W["Window<br/>Tauri shell + React page"]:::card
    D["Daemon<br/>library, approvals, answers"]:::card
    P["Python worker<br/>document parsing"]:::card
    S["Sandboxes<br/>parsers, PDF check, page reader"]:::card
    M["Model server<br/>Ollama on loopback"]:::card
    V["Voice runtime<br/>microphone, speech engines"]:::card
    L["Library on disk<br/>SQLite, vector table, files"]:::card
    W -->|"local socket + private approval channel"| D
    V -->|"local socket"| D
    D -->|"pipes, process group"| P
    P -->|"bwrap"| S
    D -->|"bwrap"| S
    D -->|"HTTP on loopback"| M
    D -->|"file locks, atomic renames"| L
    P -->|"the same file locks"| L
    classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
```

Portable already (**Verified** by reading): the React page (`frontend/`, bundled assets, no external URLs), the HTTP
protocol itself, the typed contracts and exact arithmetic (`agent/intelligence/core`), SQLite (bundled through
`rusqlite`), the vector format (`lance`), the model provider (HTTP), and the voice helpers' loopback HTTP with a
per-run token (`voice/runtime/src/proc.rs`).

## 3. Security properties that must survive the port

A port is not done when it runs. It is done when each of these still holds and has a test that proves it on that OS.

| # | Property | Where it is today (Verified) |
|---|---|---|
| P1 | Only the same user can talk to the daemon, whatever file permissions become. | `agent/daemon/src/socket.rs:123-146` (kernel peer credentials) |
| P2 | Only the window the daemon itself started can approve an action. Nothing another process connects to can. | `agent/daemon/src/kernel/approver.rs:60-90`, `desktop/tauri/src/approval.rs:15-27` |
| P3 | Other processes of the same user cannot attach to the daemon or window and take the approval channel. | `approver.rs:45`, `approval.rs:22` (`PR_SET_DUMPABLE 0`) |
| P4 | A tool path cannot leave the workspace, follow a link, or open a special or hard-linked file, even if the folder changes while it is being opened. | `agent/daemon/src/kernel/fsafe.rs` |
| P5 | Replacing an approved file or a whole library never leaves a moment with no file, and notices if it changed. | `fsafe.rs:489-540`, `agent/daemon/src/library_backup.rs:1217-1223`, `agent/python/src/docket/operations/backup.py:549-563` |
| P6 | Untrusted documents are parsed with no network and no view of the user's files, within memory and CPU limits. | `agent/python/src/docket/documents/sandbox.py`, `agent/intelligence/knowledge/src/pdf_helper.rs` |
| P7 | One writer per library; a restore cannot be overwritten by a writer holding the old folder. | `agent/intelligence/knowledge/src/writer_lock.rs`, `agent/python/src/docket/core/writer_lock.py` |
| P8 | No helper outlives its owner, even after a crash or forced kill. | `agent/protocol/src/lifecycle.rs:45-75`, `voice/runtime/src/proc.rs:9-19` |
| P9 | Library, logs and keys are readable by their owner only. | `agent/daemon/src/main.rs:58` (`umask 0o077`) |
| P10 | The key for sealed records is in the OS key store and never in a file or log. | `scripts/keyring_key.py`, `agent/daemon/src/kernel/vault.rs:75-85` |
| P11 | Verification fails closed. | `AGENTS.md`; `pdf_helper.rs` header; `sandbox.py:45` |

**Rule for the port (Proposed):** where a property cannot be provided yet, the feature returns "not available on this
system". Do not replace a sandbox with a plain subprocess to make a test pass.

## 4. Recommended code shape (Proposed)

Add one platform module per language and move every OS call behind it before writing any Windows or macOS code.

- Rust: a small crate, for example `agent/platform`, with `ipc`, `process`, `fs_safe`, `lock`, `sandbox`, `paths`,
  `sysinfo`, `permissions`. Each has `linux.rs`, `windows.rs`, `macos.rs`. `voice/runtime`, `desktop/tauri` and
  `computer-control` are separate Cargo workspaces and would depend on it by path.
- Python: `docket/core/platform/` with the same split. The rest of the package stops importing `fcntl` and `resource`.
- Refactor on Linux first. Behaviour must not change. This phase is testable with the existing tests.

New crates (`windows-sys`, a keychain crate, and so on) are new dependencies. `AGENTS.md` requires approval for them.

## 5. Inventory

Paths are relative to the repository root. Line numbers are from head `aff82e04` and will drift.

"R1" means: may it be left out of a first Windows or macOS release?

### A. Local IPC

**A1. Unix domain socket server and private directory.** *Verified.*
- Where: `agent/daemon/src/socket.rs:14-119` (private directory, stale socket removal, mode 0600), `:12` (user id read
  from `/proc/self`), `agent/daemon/src/config.rs:33` (default `$XDG_RUNTIME_DIR/docket/docketd.sock`).
- Why: P1, and "never a second daemon on the same path".
- Windows (**Proposed**): a named pipe `\\.\pipe\docket-<user SID>-<hash of data dir>` with an explicit security
  descriptor that grants the current user only, `first_pipe_instance(true)` (refuses a name someone else already
  created), and remote clients rejected. Tokio has named pipe support
  ([ServerOptions](https://docs.rs/tokio/latest/tokio/net/windows/named_pipe/struct.ServerOptions.html)); note the old
  [advisory](https://rustsec.org/advisories/RUSTSEC-2023-0001.html) about `pipe_mode` silently re-allowing remote
  clients in old Tokio versions. Do not use TCP loopback: any local user can connect to it. `AF_UNIX` exists on Windows
  10 1803 and later, but async support in Tokio was not found (**Unverified**; a
  [std stabilisation PR](https://github.com/rust-lang/rust/pull/165089) is open).
- macOS (**Proposed**): the same Unix socket. Put it in `~/Library/Application Support/Docket/run/` (no
  `XDG_RUNTIME_DIR` exists). Replace the `/proc/self` read with `geteuid()`. The socket path limit is shorter than
  Linux's (104 bytes against 108); `scripts/launch/kernel.sh` checks for 107 and Python and Rust test scratch paths
  under macOS's long `$TMPDIR` can exceed it.
- Effort: Windows **L**, macOS **S**. Risk: high (Windows security descriptor mistakes are silent). R1: no.

**A2. Peer identity check.** *Verified.* `socket.rs:123-146`: a connection whose uid differs is closed.
- Windows (**Proposed**): after connect, `GetNamedPipeClientProcessId`, open the process, compare its token user SID
  with the daemon's. The pipe security descriptor is the first barrier, this is the second.
- macOS: Tokio's `peer_cred()` covers macOS (**Unverified** here; it uses `getpeereid`,
  [man page](https://developer.apple.com/library/archive/documentation/System/Conceptual/ManPages_iPhoneOS/man3/getpeereid.3.html)).
- Effort: Windows **M**, macOS **S**. Risk: high. R1: no.

**A3. Blocking and async clients.** *Verified.*
- Where: `agent/protocol/src/client.rs:8,41,100-102` (read and write timeouts), `desktop/tauri/src/daemon.rs`,
  `desktop/tauri/src/approval.rs:151`, `voice/runtime/src/http.rs:4,60,77-89`, `voice/runtime/src/session.rs:4,16,34`
  (cancels by `shutdown()` on a duplicated descriptor), Python `agent/python/src/docket/eval/daemon.py:40`,
  `voice/kivon/gateway.py:78`, `voice/kivon/tasks.py:104`.
- Windows: named pipes have no `set_read_timeout` and no `shutdown`. Use overlapped I/O or an async client with timeouts,
  and cancel by closing the handle or `CancelIoEx` (**Proposed**). Write one `Stream` type in the protocol crate and make
  every client use it.
- macOS: unchanged.
- Effort: Windows **M**. Risk: medium (cancellation hangs). R1: no.

**A4. `curl --unix-socket` in launchers.** *Verified.* `scripts/launch/kernel.sh` (readiness, approver open and poll).
Windows curl cannot reach a named pipe. Move these into `docket-cli` subcommands (**Proposed**). Effort **S**. R1: no.

**A5. Single window instance.** *Verified.* `desktop/tauri/src/single.rs:10-100`: a second start sends `show`, `talk`
or `replace` over `kivon-window.sock` beside the service socket.
Windows: a second named pipe, or Tauri's single-instance plugin (new dependency). macOS: unchanged, plus handle the
Dock "reopen" event. Effort **S** (mac), **M** (Windows). R1: could be (a second window is only untidy), but the
`replace` path is part of P2.

**A6. The private approval channel.** *Verified.*
- Where: daemon `approver.rs:60-90` makes a `socketpair`, passes one end to the child as a fixed descriptor number in
  `DOCKET_APPROVAL_FD` using `dup2` before exec; the window adopts it first thing (`approval.rs:15-27`), marks it
  close-on-exec so WebKit children never get it. The egui app does the same (`desktop/legacy/src/kernel_client.rs:728-750`).
- Why: P2 and P3. The web page can only ask for a review; the decision is a native dialog and travels on a channel no
  other process can open.
- Windows (**Proposed**): anonymous pipes (two, one per direction) created by the daemon, passed with
  `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` so that exactly those handles are inherited; handle values in the environment; the
  window clears the inherit flag at once, before WebView2 starts. A named pipe with a random name is weaker: anything that
  learns the name can try to connect.
- macOS: the same code works (`socketpair` + `dup2`).
- P3 replacement: macOS has no `PR_SET_DUMPABLE`; use the hardened runtime on signed builds (no
  `get-task-allow` entitlement), optionally `ptrace(PT_DENY_ATTACH)`. Windows: another process of the same user can
  normally open your process and duplicate handles. Restricting the process's own access list raises the bar but does
  not stop code running as that user. **State this as a weaker guarantee on Windows** and get it reviewed (**Proposed**).
- Effort: Windows **L**, macOS **S**. Risk: **highest in the port**. R1: the channel can be omitted only if the whole
  actions feature is off (`DOCKET_KERNEL_ACTIONS` unset). Note `kernel.sh` still needs a confirmation window for the web
  UI when actions are off (`DOCKET_KERNEL_CONSENT_WINDOW`), so memory and reminder consent use it too.

### B. Processes and signals

**B1. Process groups and group kill.** *Verified.* `.process_group(0)` then `kill(-pid, SIGTERM/SIGKILL)`:
`agent/daemon/src/worker.rs:637,889-923`, `imports.rs:213,453,474-743,864-868`, `ingest/specialist.rs:117,155-157`,
`kernel/pageread.rs:437,493`, `agent/protocol/src/lifecycle.rs:45-135`. Python: `documents/sandbox.py:244,259`,
`documents/parsing/legacy_office.py:74,87`.
- Why: stopping a job stops everything it started (P8).
- Windows (**Proposed**): a Job Object per child tree with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`; create the child
  suspended, assign it, resume (or use the job-list process attribute) so it cannot spawn before it is in the job.
  Polite stop: there is no SIGTERM. Send a `shutdown` message on the child's stdin or pipe, wait, then terminate the job.
  The worker protocol needs that message.
- macOS: unchanged.
- Effort: Windows **M**, macOS none. Risk: medium (orphan workers keep the writer lock). R1: no.

**B2. Child dies with its parent.** *Verified.* `PR_SET_PDEATHSIG` in `lifecycle.rs:55-70` and
`voice/runtime/src/proc.rs:9-19,47-70`; `bwrap --die-with-parent` in every sandbox.
- Windows: the kill-on-close Job Object in B1 does it, and better.
- macOS (**Proposed**): no kernel equivalent. Give each child a pipe from the parent and exit on end-of-file, or have the
  child watch the parent pid with `kqueue` `NOTE_EXIT`. The packaged build already has a reaper
  (`packaging/launcher/docket-reaper.py`, reads `/proc`); it would need a macOS process listing instead.
- Effort: macOS **M**. Risk: medium. R1: no.

**B3. Signal handling and shutdown.** *Verified.* `agent/daemon/src/main.rs:100-120` (tokio `SignalKind`),
`lifecycle.rs:150-205` (`sigaction`, `pipe2`, `_exit`), `agent/cli/service.rs:45-72`, `voice/runtime` (`ctrlc`, portable),
`browser/worker.py:461`, `agent/python/src/docket/interfaces/cli/main.py:759-780` (`SIGALRM` and `setitimer` as a hard
import-cancel deadline).
- Windows: `tokio::signal::windows` for console events; a window process gets none, so the window must send the shutdown
  message itself. `SIGALRM` does not exist: use a watchdog thread.
- macOS: `pipe2` does not exist; use `pipe` plus `fcntl(FD_CLOEXEC)`. The rest works.
- Effort: **S** to **M**. R1: no.

**B4. Liveness and ownership by `/proc`.** *Verified.* `desktop/tauri/src/local.rs:315`, `scripts/launch/kernel.sh`
(`alive()` reads `/proc/<pid>/cmdline`), `agent/inference/llama.sh`/`qwen4.sh` (pid plus start time from
`/proc/<pid>/stat`), `operations/backup.py:564-575` (scans `/proc` for a running `docketd`),
`packaging/launcher/docket-reaper.py`.
- **Trap:** on macOS and Windows these do not raise an error. `backup.py` would conclude that no service is using the
  library and let a restore proceed under a running daemon.
- Replacement (**Proposed**): ask the daemon over its socket, and test the writer lock. Where a pid is needed, use
  `sysinfo`-style OS calls (`OpenProcess` / `proc_pidinfo`) with the start time.
- Effort: **M**. Risk: high for restore. R1: no.

**B5. Allocator settings.** *Verified.* `main.rs:7-23` `mallopt`, already guarded by `target_env = "gnu"`. No work.
Memory use on other allocators is unmeasured. R1: yes.

**B6. Stack size.** *Verified.* `.cargo/config.toml` sets `RUST_MIN_STACK` for tests; `main.rs` sets thread stacks
(`THREAD_STACK`). Windows main threads have a 1 MiB default stack (**Unverified** whether any path is affected). Watch
for stack overflows in debug builds. Effort **S**.

### C. File system

**C1. `fsafe`: resolution beneath a held folder.** *Verified.* `agent/daemon/src/kernel/fsafe.rs`: `openat2` with
`RESOLVE_BENEATH | NO_SYMLINKS | NO_XDEV | NO_MAGICLINKS` (`:11-14,215-240`), `O_PATH` (`:198-210`), `fdopendir`/`readdir`
(`:307-335`), `renameat2` with `NOREPLACE` and `EXCHANGE` (`:396-412,466-540`), `unlinkat`, hard-link and special-file
rejection (`:172-189`). Versions are bound to `dev` and `ino` (`:129-140`). Without `openat2` it opens nothing.
- Why: P4 and P5. This is what lets a model-driven tool touch files safely.
- Windows (**Proposed**): open the root once, then walk one component at a time with `NtCreateFile` using
  `OBJECT_ATTRIBUTES.RootDirectory` and `FILE_OPEN_REPARSE_POINT`; reject any reparse point (symlink, junction, mount
  point); check link count and type from the handle; identity is volume serial plus 128-bit file id. Also reject what
  Linux does not have: alternate data streams (`name:stream`), device names (`CON`, `NUL`, `COM1`), trailing dots and
  spaces, 8.3 short names, case variants. `parts()` (`fsafe.rs:99-127`) must gain these checks.
- macOS (**Proposed**): walk one component at a time with `openat(..., O_NOFOLLOW)`, compare `st_dev` to refuse mount
  crossings, and use `O_NOFOLLOW_ANY` where it helps
  ([XNU `open(2)`](https://git.saurik.com/apple/xnu.git/blob/HEAD:/bsd/man/man2/open.2)). Newer releases may have
  `O_RESOLVE_BENEATH` (**Unverified**; reported for macOS 15 and later only by a third-party patch). `..` is already
  refused by `parts()`. The default macOS volume ignores case, so `credential_like` and hidden-name checks must compare
  folded names (they lower-case already for the credential list).
- Effort: Windows **XL**, macOS **L**. Risk: very high. R1: **yes**. The workspace tools are off unless
  `DOCKET_KERNEL_WORKSPACE` is set. Ship with `Fs::Unsupported`.

**C2. Atomic exchange and no-replace publish.** *Verified.* `library_backup.rs:874,943-965,1217-1223`
(`renameat2` of two whole library folders), `backup.py:549-563` (the same through `ctypes`), `fsafe.rs` for single files.
- Why: a restore never leaves the user without a library (P5).
- macOS: `renamex_np(a, b, RENAME_SWAP)` and `RENAME_EXCL`. Not every file system supports them (exFAT and FAT return
  `ENOTSUP`, [reported here](https://github.com/rhoopr/kei/pull/1198)); APFS does. Refuse otherwise, as Linux does.
- Windows (**Proposed**): **there is no atomic directory exchange.** Transactional NTFS is
  [deprecated](https://learn.microsoft.com/en-us/windows/win32/fileio/deprecation-of-txf). Redesign restore as a
  journalled two-step: write a journal, rename `library` to `library.previous`, rename `staging` to `library`, delete the
  journal; on every start, finish or undo a journalled swap before opening anything. Better: make the live library a
  pointer file naming a generation folder, and switch it with `ReplaceFile`. For single files use `ReplaceFileW` (keeps
  a backup name) and `MoveFileExW` without the replace flag for no-replace.
- Windows also refuses to rename a folder while any file in it is open without delete sharing. Every process must close
  the library first (antivirus and search indexers can hold handles; retry with a limit).
- Effort: Windows **L**, macOS **S**. Risk: high (data loss). R1: backup and restore must not be silently weakened; ship
  restore into a new empty folder only if the swap is not ready.

**C3. Writer and import locks.** *Verified.* Same files, same `flock` in Rust and Python:
`knowledge/src/writer_lock.rs` (std `try_lock`, `dev`/`ino` identity `:6,27-30`), `daemon/src/ingest/locks.rs:29-70`
(`libc::flock`, `O_NOFOLLOW`), `daemon/src/kernel/model.rs:125-135`, `actions.rs:503-520`, Python
`core/writer_lock.py:118`, `documents/ingestion/importer.py:147-149`, `inference/models/manager.py:401-407`,
`operations/doctor.py:76-89`, `status.py:115-120`, `interfaces/cli/context.py:202-213`, `agent/inference/gate.py:53`,
`scripts/alpha/ledger.py:73`, `voice/kivon/common.py:41`, `voice/runtime/src/main.rs:229-241`.
- macOS: `flock` works. No change.
- Windows (**Proposed**): `LockFileEx` in both languages, on **the same byte range**, or Rust and Python will not exclude
  each other. Windows locks are mandatory: while the range is locked, other processes cannot read it. The writer lock
  file holds the owner's JSON, which status and error messages read. So lock one byte far past the end (for example at
  offset 2^32) and keep the JSON readable. Rust's std `File::try_lock` locks the whole file, so do not use it on this
  file on Windows. Add a cross-language test: each side holds, the other must be refused.
- Effort: **M**. Risk: high (two writers corrupt the index). R1: no.

**C4. File and folder permissions.** *Verified.* `umask(0o077)` (`daemon/src/main.rs:36,58`); modes 0600/0700 set in
`socket.rs`, `store.rs:288,567,616`, `sessions.rs`, `memory.rs`, `schedule.rs`, `actions.rs`, `work.rs`, `web.rs`,
`lookup/net.rs:125`, `knowledge/src/{create,removal,import/store}.rs`, `voice/runtime/src/listening.rs:155`, Python
`core/config.py:115-130` (refuses a library owned by someone else; returns early when there is no `getuid`),
`operations/feedback.py:40-42`, `eval/outputs.py:31,42`, `importer.py:585`.
- Why: P9.
- macOS: unchanged.
- Windows (**Proposed**): keep everything under `%LOCALAPPDATA%\Docket`, which is private to the user by default, and set
  a protected access list on the root once (current user and SYSTEM, inheritance from the parent removed). Refuse a
  user-chosen library folder whose access list grants others. `os.fchmod` and `chmod` bits do not protect anything on
  Windows, and `core/config.py:121` silently skips the check: replace it.
- Effort: **M**. Risk: high and silent. R1: no.

**C5. Safe source reading during import.** *Verified.* `ingest/native.rs:204-225` (`O_NOFOLLOW`, then
`/proc/self/fd/N` must equal the resolved path), `importer.py:334-345` (same in Python), `library_backup.rs:220`.
- macOS (**Proposed**): `fcntl(F_GETPATH)` gives the path of an open descriptor. Python: `os.path.islink` on `/proc` is
  simply false there, so **the check silently disappears**; add an explicit macOS branch and fail otherwise.
- Windows (**Proposed**): open with `FILE_FLAG_OPEN_REPARSE_POINT`, then `GetFinalPathNameByHandleW` and compare
  normalised (case-insensitive, `\\?\` prefix). `os.O_NOFOLLOW` does not exist in Python on Windows, so
  `importer.py:147,324,336,361` raise `AttributeError`.
- Effort: **M**. Risk: medium. R1: no.

**C6. Hard links, symlinks and copy-on-write clones.** *Verified.* `native.rs:340-355` (`hard_link` with a copy
fallback), `library_backup.rs:818,1062,1215`, `backup.py:425,476,612,691`, `knowledge/src/import/store.rs:111-137`
(`FICLONE` ioctl, returns false when unsupported).
- macOS: `clonefile` replaces `FICLONE` (APFS). Windows: ReFS block cloning only; fall back to copy (already handled).
- Symlinks need a privilege on Windows; a backup that contains them must refuse or skip them clearly.
- `FICLONE` is an unguarded Linux constant passed to `libc::ioctl`, which Windows does not have. Effort **S**. R1: the
  clone is optional.

**C7. Rename over an open file, long paths, names.** *Proposed checks.* Many state files are written to a temporary file
and renamed over the old one (`sessions.rs:75`, `vault.rs:57`, `store.rs`, `workspace.rs:152`, `execute.rs:249`,
`knowledge/src/removal.rs:255,616`). On Windows the rename fails if a reader holds the target without delete sharing.
Add a bounded retry. Enable long paths in the Windows manifest (**Unverified** whether all libraries honour it).
Path comparison and stored paths must cope with drive letters and `\`. Existing libraries store absolute paths, so a
library is **not** portable between operating systems without a re-import or a path mapping step. Effort **M**.

**C8. In-memory file passed to an application.** *Verified.* `kernel/apps.rs:83-100,125-180` uses `memfd_create` and
`bwrap --ro-bind-data`. No portable equivalent is needed if the test applications are left out. R1: **yes**.

### D. Sandboxes

All use `bwrap`. Call sites (**Verified**):

| ID | Sandbox | Where | Network | Notes |
|---|---|---|---|---|
| D1 | Document parsers (PDF, Office, images) | `agent/python/src/docket/documents/sandbox.py:36,190-262`; limits `:222-228` | none | required to import PDF and Office |
| D2 | PDF table check | `knowledge/src/pdf_helper.rs:22,80-106`; limits `:118-145`, `close_range` | none | required to vouch for PDF tables |
| D3 | Legacy Office conversion | `documents/parsing/legacy_office.py:108-142` | none | `.doc .xls .ppt .rtf` |
| D4 | Page reader (Obscura) | `daemon/src/kernel/pageread.rs:338-580`; `voice/kivon/web.py:162-190` | only for public addresses | off by default |
| D5 | Test applications | `daemon/src/kernel/apps.rs:131-170` | none | demo only |
| D6 | Controlled browser | `browser/sandbox.sh` | private loopback | off by default, experimental |
| D7 | Private display and OCR | `computer-control/visual/desk.sh`, `ocr.sh` | none | demo only |

`operations/doctor.py:211-221` probes `bwrap` and mentions AppArmor. Note the recorded limit: there is no seccomp filter
(`pdf_helper.rs` header, `sandbox.py:9`).

**What D1 and D2 must provide** on any OS: no network; no read of the home folder or library; read-only access to the
runtime and models; write only to a private temporary folder; memory, CPU time, file size and process limits; dies with
the parent; bytes in and a small checked answer out.

**Windows (Proposed): AppContainer plus Job Object.**
- An [AppContainer](https://learn.microsoft.com/en-us/windows/win32/secauthz/implementing-an-appcontainer) process with no
  network capability cannot open the network and cannot read the user's files unless an access list grants its
  identifier. Grant read on the install folder, Python runtime and model folder only; pass the document through stdin (both
  helpers already take bytes on stdin or a pipe).
- Job Object for memory, CPU time, one process, kill on close.
- "Less privileged" AppContainer (LPAC) removes more default access; test Python and PDFium under it before choosing it.
- The interpreter and its DLLs must be readable by the container. A per-user Python in `AppData` is not by default.
  Bundle Python with the product and grant access at install time.
- Chromium's [sandbox design](https://chromium.googlesource.com/chromium/src/+/main/docs/design/sandbox.md) is the
  reference for the alternative (restricted token, job, low integrity). Low integrity alone does not stop reading or
  network and is not enough.
- **Spike first:** does `docling` with `torch` load inside an AppContainer. Nobody has tried it (**Unverified**).
- Effort **XL**. Risk very high. R1: no for D1/D2 if PDF or DOCX import is promised.

**macOS (Proposed).**
- `sandbox-exec` with a profile (deny network, deny file reads outside an allow list) works for command-line children but
  is [deprecated](https://developer.apple.com/forums/thread/661939) with no supported replacement for this use. It is the
  quickest route. It is a real risk that a future macOS removes it.
- The supported route is an XPC helper with its own App Sandbox entitlements (no network, no file access), receiving
  file descriptors or bytes. It needs a signed app bundle, a small native helper, and embedding Python in it (**Unverified**
  feasibility).
- `setrlimit` works, but memory limits (`RLIMIT_AS`, `RLIMIT_DATA`) are not dependably enforced on macOS
  (**Unverified**). Add a parent-side watchdog that measures the child's memory and kills it.
- Effort: `sandbox-exec` **L**, XPC **XL**. Risk high. R1: no.

**Interim that keeps the rule.** *Verified:* when the daemon answers in Rust (the default) it imports text, Markdown, CSV,
XLSX and PPTX itself, in process, without the Python worker or `bwrap`, up to 32 MiB per file
(`agent/daemon/src/ingest/native.rs:30-53`, `knowledge/src/import/text.rs:16-35`). DOCX, PDF, HTML and mail go to Python,
where parsers are confined by the sandbox. **Proposed:** a first release may offer only the five native formats, say
plainly that the others are not available, and make the Python fallback for them refuse. Check what happens to an
oversized or unreadable native file, which also falls to Python.

**D4, D6 on Windows and macOS:** network-namespace confinement ("private loopback only") has no simple equivalent. Leave
both out of the first release.

### E. Secrets and keys

**E1. Record key.** *Verified.* `scripts/keyring_key.py` uses Secret Service (`secretstorage`, system
`/usr/bin/python3`). The daemon only runs the command in `DOCKET_KERNEL_KEY_CMD` and reads the key from its output
(`vault.rs:75-85`). The command is split on whitespace.
- This is the cleanest seam in the code. Replace the command: Windows Credential Manager (or DPAPI-protected file),
  macOS Keychain. Preferably make it a `docketd key` subcommand with a keychain crate
  ([keyring](https://docs.rs/keyring/3.6.3) supports both) (**Proposed**).
- **Trap:** on Windows, `C:\Program Files\...` contains a space and the command is split on spaces. `kernel.sh` already
  refuses paths with spaces. Pass an argument list instead.
- Keep export and import so a key moves between machines and operating systems.
- Effort **M**. Risk high (losing the key loses the records). R1: yes (encryption is optional, `--encrypt`); sealed
  libraries must then refuse to open, not open unsealed.

**E2. Mail and connector tokens.** *Verified.* `knowledge/connectors/base.py:78` reads environment variables; keyring is a
TODO. Gmail OAuth is in `daemon/src/kernel/gmail.rs`. Check how its token file is protected when doing C4. R1: yes.

**E3. Random bytes from `/dev/urandom`.** *Verified.* `knowledge/src/create.rs:39`, `import/store.rs:81`,
`voice/runtime/src/proc.rs:27` (**this one panics**). Use `getrandom` or `ring`'s system random. macOS has the file;
Windows does not. Effort **S**.

### F. Paths, configuration, environment

**F1. XDG and `HOME`.** *Verified.* `daemon/src/provider_env.rs:44`, `config.rs:125-202`, `library_backup.rs:970-980`,
`effective_config/mod.rs:196-205`, `kernel/lookup.rs:122`, `knowledge/src/tokens.rs:62-63`, `desktop/tauri/src/{prefs.rs:16,
endpoint.rs:27-38, local.rs:194,244, voice.rs:62}`, `desktop/legacy/src/{settings.rs:21-26, theme.rs:101,
thinking_orb.rs:253}`, `voice/runtime/src/main.rs:250-257`, `core/config.py:25-35,103-112`,
`inference/models/manager.py:30,61`.
- Windows has no `HOME` by default, so several of these return nothing and settings silently disappear.
- macOS works as is, in Linux-style places.
- **Proposed** single table, implemented once per language:

| Purpose | Linux (today) | Windows | macOS |
|---|---|---|---|
| Library | `~/.local/share/docket` | `%LOCALAPPDATA%\Docket\library` | `~/Library/Application Support/Docket/library` |
| Settings | `~/.config/docket` | `%LOCALAPPDATA%\Docket\config` | `~/Library/Application Support/Docket/config` |
| Runtime, locks | `$XDG_RUNTIME_DIR/docket` | named pipes; `%LOCALAPPDATA%\Docket\run` | `~/Library/Application Support/Docket/run` |
| Logs | in the library | in the library | in the library |
| Model caches | `~/.cache/huggingface` | `%LOCALAPPDATA%\Docket\models` | `~/Library/Caches/Docket/models` |

Do not use `%APPDATA%` (Roaming): a library must not roam. Keep `DOCKET_*` variables as overrides on all systems. The
"refuse the real library" guards in launchers and tests (`config.rs:200-205`, `kernel.sh`, `tests/isolation.py`) must
learn the new locations, or a test can open a real library.

**F2. Fixed program paths.** *Verified.* `/usr/bin/bwrap`, `/usr/bin/python3` (`computer-control/src/linux_atspi.rs:168`,
`apps.rs:166`, `keyring` command), `/usr/bin/xdg-open` (`local.rs:207`, use Tauri's opener or `ShellExecuteW` / `open`),
`notify-send` (`local.rs:342`, use a native notification), `canberra-gtk-play` (`background.rs:192`), `/usr/bin/google-chrome`
(`browser/worker.py:453`), `/bin/sh` (tests and `specialist.rs:168`, test only). Never replace these with a `PATH` search:
`AGENTS.md` forbids finding programs on `PATH`. Effort **S** each.

**F3. Worker command as one string.** *Verified.* `daemon/src/config.rs:145` splits `DOCKET_WORKER_CMD` on whitespace.
Fails for Windows and macOS paths with spaces (`Program Files`, `Application Support`). Change to program plus argument
list. Effort **S**. R1: no.

**F4. Virtual environment layout.** *Verified.* `bin/python` and `lib/python3*/site-packages` are assumed:
`knowledge/src/pdfium.rs:51-63`, `voice/runtime/src/engines.rs:166-430`, `inference/models/manager.py:469`, launchers.
Windows uses `Scripts\python.exe` and `Lib\site-packages`. Effort **S**.

**F5. `/etc/mime.types`.** *Verified.* `import/store.rs:159-180`; falls back to a built-in table of three types. Keep the
built-in table on all systems so stored types are identical. Effort **S**.

### G. System information and time

**G1. Memory.** *Verified.* `/proc/meminfo` and cgroup files: `core/config.py:66-98`, `effective_config/mod.rs:161-175`,
`kernel/gate.rs:154-160`, `operations/doctor.py:197`. All return "unknown" elsewhere, so parse-worker counts and memory
guards fall back without saying so. Use `GlobalMemoryStatusEx` / `host_statistics64`. Effort **S**. R1: yes, but cap
workers at 1 or 2.

**G2. GPU memory.** *Verified.* `/sys/class/drm` in `voice/runtime/src/{engines.rs:92, measure.rs:64, harness.rs:60}` and
the `diagnose` command. With no reading, `gpu_stt_blocker` answers "no GPU memory information", so **GPU speech
recognition can never be chosen** on Windows or macOS (`engines.rs:95-105`). Use DXGI (`QueryVideoMemoryInfo`) on Windows
and Metal's recommended working set on macOS. Effort **M**. R1: yes (CPU recognition).

**G3. Other probes.** *Verified.* `/proc/asound/cards` (`interfaces/cli/environment_checks.py:119`), `/proc` in
`eval/gpu_metrics.py:144`, `systemctl show ollama` (`eval/manifest.py:132`). Diagnostics and evaluation only. **S**.

**G4. Local time.** *Verified.* `libc::localtime_r`, `mktime`, `tm` in `kernel/clock.rs:53-115`, `kernel/gmail.rs:740-745`,
`desktop/legacy/src/ui/{tasks,memory}.rs`. Windows has `localtime_s` with another signature. Use `chrono` plus
`chrono-tz`, already dependencies of the daemon. Test reminders across a daylight-saving change. Effort **S**. Risk
medium (wrong reminder times). R1: no.

### H. Desktop shell

**H1. Tauri window itself.** *Verified.* `desktop/tauri/Cargo.toml` depends directly on `gtk` 0.18, `webkit2gtk` 2.0.2
and `libc`, all unguarded. Tauri supports Windows (WebView2) and macOS (WKWebView); the extra code does not:

| Code | Does | Replacement (Proposed) | Effort |
|---|---|---|---|
| `dialog.rs` | **the approval dialog**, native GTK; Approve is armed after a delay; "Later" is default | Windows: a Task Dialog or a small Win32 window. macOS: `NSAlert` sheet. Keep the delay, default button, no web view, and `visible()` escaping (`approval.rs:39-47`) | L each |
| `remove.rs` | confirm document removal | same toolkit as above | S |
| `local.rs:73-140` | file and folder chooser | native dialogs (Tauri dialog plugin called from Rust only; the page gets no dialog permission) | M |
| `window.rs:87-125` | window state, zoom keys via GTK events | handle zoom in Tauri or the page | S |
| `main.rs:260-280` | `LD_LIBRARY_PATH` fix for AMD graphics libraries | compile for Linux only | S |
| `shots.rs` (feature `shots`) | screenshots for tests | Linux only | S |

The dialog is security code (P2). Do not replace it with an HTML dialog.

- Content security policy allows `ipc:` and `http://ipc.localhost` (`tauri.conf.json`); Windows WebView2 serves the app
  from `http://tauri.localhost`, so check `local()` (`main.rs:256`, which requires scheme `tauri`) or **the window will
  refuse to navigate to its own page on Windows** (**Unverified**, check first).
- `tauri.conf.json` has `bundle.active: false` and only `icon.png`; installers need `.ico`/`.icns` and bundling on.
- Page rendering differs between WebKit and WebView2: screenshot-check fonts, scrolling and the Aurora styles.
- R1: no.

**H2. Tray, background and sound.** *Verified.* `background.rs`: Tauri tray (portable); without a tray, closing quits.
`set_title("Listening")` next to the icon is a Linux and macOS idea (**Unverified** on Windows; use the tooltip and icon).
macOS needs "hide instead of quit" and menu-bar conventions. Effort **S** to **M**.

**H3. Global shortcut.** *Verified.* `hotkey.rs` parses settings into **X11 modifier bits and keysyms**; a search of
`desktop/tauri/src` finds no code that grabs a key. `single.rs` documents binding a desktop shortcut to `--talk`. Windows
(`RegisterHotKey`) and macOS need a real global shortcut (Tauri plugin, new dependency). R1: yes.

**H4. egui window.** *Verified.* `desktop/legacy` (features `x11`, `wayland`; `libc`, Unix sockets, its own approval
adoption). It is in the root Cargo workspace, so `cargo build --workspace` would fail on a new OS; build with `-p`.
`scripts/launch` defaults to `--ui egui`. **Proposed:** do not port it; make `web` the only UI on Windows and macOS.
R1: **yes**.

### I. Voice

Separate Cargo workspace `voice/runtime`. R1: **yes, the whole of voice**. It is the largest set of native dependencies.

| ID | Item (Verified) | Windows / macOS (Proposed) | Effort |
|---|---|---|---|
| I1 | Audio I/O through `cpal` (`src/audio.rs`) | portable (WASAPI, CoreAudio); device names and sample rates differ | S |
| I2 | `build.rs` links `speexdsp` and `webrtc_audio_processing`, compiles `csrc/webrtc_aec.cc` with `WEBRTC_POSIX`, searches `lib/x86_64-linux-gnu` | feature-gate the echo canceller; MSVC support of the library is [historically poor](https://gitlab.freedesktop.org/pulseaudio/webrtc-audio-processing/issues/2) with [2025 fixes](https://lists.freedesktop.org/archives/pulseaudio-commits/2025-January/006477.html); or use the OS canceller (WASAPI AEC, macOS VoiceProcessingIO) | L |
| I3 | `pactl` for device lists, moving streams and the OS echo module (`src/mic.rs`, `probe.rs`, `os_aec.rs`, `main.rs:1505-1540`), a `sh` watcher loop (`os_aec.rs:33-37`); `./docket audio` uses `pactl`, `wpctl` | enumerate with `cpal`; drop the module; permission prompts | M |
| I4 | `ort` loads ONNX Runtime at run time; default path ends `libonnxruntime.so.1.32.0` (`main.rs:153`, `probe.rs:60`) | `onnxruntime.dll` / `.dylib`; `ORT_DYLIB_PATH` already overrides | S |
| I5 | `whisper-server` built by `setup-rc.sh` with ROCm (`GGML_HIP`, `/opt/rocm`, gfx1201) | build with CUDA or Vulkan (Windows), Metal (macOS); add `.exe` | M |
| I6 | Python speech engines in `.venv*` folders (`engines.rs:166-430`) | rebuild environments per OS; each engine's wheels must be checked | M |
| I7 | Single-instance `flock`, `PR_SET_PDEATHSIG`, `setpgid`, Unix socket client, `/dev/urandom` | covered by A3, B1, B2, C3, E3 | M |
| I8 | Run files under `XDG_RUNTIME_DIR` (`main.rs:250-257`) | F1 | S |
| I9 | Microphone permission | macOS: `NSMicrophoneUsageDescription` and the audio-input entitlement under the hardened runtime ([report](https://developer.apple.com/forums/thread/835256)); a helper process may not inherit the app's grant ([report](https://developer.apple.com/forums/thread/805245)). Windows: the privacy microphone setting | M |

`voice/build` and `voice/models` are ignored by Git, so speech models and the whisper sources are **not** obtained by
cloning. `voice/kivon` (older gateway) and `searxng.sh` (Docker) are also outside a first release. Web lookup from the
daemon uses a SearXNG container on `127.0.0.1:8888`; on Windows and macOS that needs Docker Desktop or is off.

### J. Computer control

*Verified.* `computer-control/src/linux_atspi.rs` with `helper/atspi_helper.py` (AT-SPI, the Linux accessibility tree,
through `gi`), validated against a disposable X display numbered 10 or higher and a disposable D-Bus
(`linux_atspi.rs:100-160`). `visual/desk.py` drives a private `Xvfb` with XTEST through `ctypes`; `visual/vendor` (Xvfb)
is not in Git. The contract, validator and executor (`contract.rs`, `validate.rs`, `exec.rs`) are platform neutral.
- Windows: a UI Automation backend ([`uiautomation` crate](https://lib.rs/crates/uiautomation)). macOS: `AXUIElement`,
  with the Accessibility permission.
- **The safety model does not transfer**: today it only ever drives a throwaway display. Windows and macOS have no cheap
  private desktop. A port would act on the user's real desktop.
- Effort **XL**. R1: **yes** (off by default).

### K. Browser and page reader

*Verified.* `browser/` (Python Playwright driving an installed Google Chrome inside `bwrap`; `/proc/<pid>/smaps_rollup`
at `worker.py:432-434`); the daemon starts a shell script (`web.rs:345`). `packaging/obscura` builds the optional page
reader from a pinned commit with a patch and a Linux prebuilt V8 archive (`OBSCURA.lock`). Obscura builds on Windows or
macOS are **Unverified**. R1: **yes** for both. Effort **L** to **XL**.

### L. Documents, PDF, OCR, LibreOffice

**L1. PDFium.** *Verified.* `pdfium.rs:47-85` loads `pypdfium2_raw/libpdfium.so` from a venv at run time; `pdf_helper.rs:26`
maps it to `/helper/libpdfium.so`. Use `pdfium.dll` and `libpdfium.dylib` (exact names inside the wheels **Unverified**;
list a downloaded wheel). `pypdfium2` comes from the same Python wheel on each OS, so Rust and Python keep reading the
same text. `DOCKET_PDFIUM_LIB` overrides. Effort **S**, sandbox aside.

**L2. Docling, RapidOCR, torch.** *Verified.* The document pipeline runs on CPU inside the sandbox
(`CUDA_VISIBLE_DEVICES=""`, `sandbox.py:205-210`). `ocr.py` uses the Torch engine because `onnxruntime` is not installed
in that environment. Portable in principle. Models must be fetched once per machine (`docket models install`). Offline
flags (`HF_HUB_OFFLINE`) stay. Parsing results may differ slightly between CPU kinds; re-run the parity fixtures
(`scripts/qa/parity_check.py`) on each OS (**Proposed**). Effort **M**.

**L3. LibreOffice.** *Verified.* `legacy_office.py:64-105` finds `soffice` by `PATH` when not configured. Paths:
`C:\Program Files\LibreOffice\program\soffice.exe`, `/Applications/LibreOffice.app/Contents/MacOS/soffice`. Require an
explicit configured path. R1: **yes**.

### M. Vector index and native build

**M1. Lance and `protoc`.** *Verified.* `lance` and `lance-datafusion` 12.0.0 (no cloud features). The default
`vendored-protoc` feature compiles the protocol-buffer compiler from source (`protobuf-src` 2.1.1, needs CMake and a C++
compiler). `scripts/launch/build.sh` already uses a system `protoc` 27 or newer with `--no-default-features`.
- **Windows: use a prebuilt `protoc`** (set `PROTOC`, build with `--no-default-features`). Building `protobuf-src` with
  MSVC is reported to be troublesome ([one project's fix](https://github.com/Cyb3rb1ade/PLUR1BUS-Harness/pull/769));
  not tried here (**Unverified**). Mirror the binary so the build stays offline.
- macOS: either works (**Unverified**).
- The index written by Python `lancedb` 0.39.0 is read by Rust Lance 12.0.0. Keep both pins together on every OS.
- Effort **S**. R1: no.

**M2. Release build memory.** *Verified.* `Cargo.toml`: `codegen-units = 1`, about 7.4 GiB of build memory.

### N. Model server and inference

*Verified.* The product talks HTTP to Ollama on loopback; defaults `qwen3.5:9b-q4_K_M` and `qwen3-embedding:0.6b`
(`scripts/launch/inference.sh`). The planner refuses a non-loopback address (`kernel/mod.rs:142-175,232`). This part
ports with no code change.

| | Windows | macOS |
|---|---|---|
| Install | Ollama installer | Ollama app |
| Settings | user environment variables, restart Ollama ([FAQ](https://docs.ollama.com/faq)) | `launchctl setenv`, restart ([FAQ](https://docs.ollama.com/faq)) |
| Models at | `C:\Users\<you>\.ollama\models` | `~/.ollama/models` |
| GPU ([hardware page](https://docs.ollama.com/gpu)) | NVIDIA (driver 550+); AMD ROCm v7 for a short list (RX 7600 to 7900 XTX, PRO W7500 to W7900); Vulkan otherwise | Metal on Apple silicon |

Important for an AMD RX 9000 card: that page lists RX 9000 series for Linux ROCm and **not** for Windows ROCm. On Windows
it would run through Vulkan; speed is **Unverified**. (The voice build targets `gfx1201`, an RX 9000 class chip.)

Keep `OLLAMA_HOST` on `127.0.0.1`. The settings file (`provider.env`) is read by daemon, window and Python; see F1.

The experimental `--qwen4` path (`agent/inference/*.sh`, `gate.py` with `fcntl` and `select`, `llama-server`) is out of
scope. R1: **yes**.

### O. Launchers and scripts

*Verified.* `./docket` calls `scripts/launch/docket.sh`; `kernel.sh` builds, decides about 40 environment variables,
starts `docketd` with `setsid`, waits with `curl`, and starts the window. Also `alpha.sh`, `inference.sh`, `make-venv.sh`,
`build.sh`, `dev.sh`, `kivon-rc.sh`, `Makefile`, `voice/*.sh`, `browser/sandbox.sh`, `computer-control/visual/*.sh`.
They use `/proc`, `setsid`, `realpath -m`, `stat -c`, `date -d`, bash arrays; macOS ships bash 3.2 and BSD tools, so most
would break there too.
- **Proposed:** move start, stop, status, diagnose and settings resolution into a Rust subcommand (`docket-cli` or a new
  `docket` binary) used on all three systems, with `config/kernel-settings.json` as the single source (it already is, via
  `docket-cli env`). Keep the shell scripts for Linux until the Rust launcher shows the same environment: compare with
  `docket config` output.
- Git: there is no `.gitattributes`. A Windows clone with automatic line-ending conversion would give CRLF scripts and
  change the bytes of test fixtures and hashed files. **Proposed:** add `* text=auto eol=lf` (plus binary patterns)
  before the first Windows clone. Tracked file names have no Windows-illegal characters or case clashes, and the longest
  tracked path is 99 characters (**Verified**).
- Effort **L**. Risk medium (a wrong default could allow a remote model server or open a real library). R1: no.

### P. Packaging and installer

*Verified.* `packaging/build-dev-preview.sh` produces a Linux tar with binaries, a wheelhouse, models and licences;
`install.sh`, `uninstall.sh`, `launcher/*` (bash and `/proc`), a `.desktop` menu entry, `ldconfig` checks.
`MANIFEST.json` says `linux-x86_64 (Ubuntu 24.04)`.
- Windows (**Proposed**): a per-user installer (MSI or NSIS through the Tauri bundler) containing the three binaries, an
  embedded Python 3.12 with pre-installed wheels, and the WebView2 runtime check. Sign with Authenticode or SmartScreen
  will warn.
- macOS (**Proposed**): a `.app` with daemon and Python inside, signed with a Developer ID and
  [notarised](https://v2.tauri.app/distribute/sign/macos/). Every bundled `.so`/`.dylib` in the Python tree must be signed.
  Hardened runtime plus PyTorch may need extra entitlements (**Unverified**).
- Ollama stays a separate install; document it, and offline model transfer by copying the model folder.
- Effort **L** each. R1: for developer use, run from a checkout and skip installers.

### Q. Tests, QA, CI

*Verified.* `agent/python/tests/isolation.py` and the QA suites use Unix sockets, `killpg`, private X displays,
`dbus-run-session`, `unshare`. CI (`.github/workflows/ci.yml`) is `ubuntu-24.04` only. Rust tests use `std::os::unix`
directly (`agent/daemon/tests/*`).
**Proposed:** gate Linux-only tests with `cfg(unix)` / `cfg(target_os = "linux")` and pytest markers; add build-only
Windows and macOS jobs early. A skipped security test must be listed, not hidden. R1: CI jobs can follow.

## 6. Python package: the changes that are easy to miss

Verified by search of `agent/python/src/docket`.

| Problem | Effect on Windows | Effect on macOS | Files |
|---|---|---|---|
| top-level `import fcntl` | `ImportError`; the CLI and worker do not start | fine | `core/writer_lock.py`, `documents/ingestion/importer.py`, `inference/models/manager.py`, `operations/doctor.py`, `operations/status.py` |
| `import resource` | `ImportError` | limits weaker | `documents/sandbox.py` |
| `os.O_NOFOLLOW`, `O_DIRECTORY`, `fchmod` | `AttributeError` | fine | `importer.py`, `backup.py`, `feedback.py`, `cli/main.py:213`, `eval/outputs.py` |
| `SIGALRM`, `SIGKILL`, `killpg` | `AttributeError` | fine | `cli/main.py:759-780`, `sandbox.py:244`, `legacy_office.py:74` |
| `ctypes` call to `renameat2` | refused ("unavailable") | refused until `renamex_np` | `backup.py:549-563` |
| `/proc` checks that quietly find nothing | unsafe | unsafe | `backup.py:564`, `importer.py:338`, `config.py:66` |

## 7. Toolchain and build prerequisites

Versions in use on the development machine (**Verified**): Rust 1.98.1 (CI pins the same), Python 3.12.3, Node 24;
`frontend/package.json` requires Node `^20.19.0 || >=22.12.0`. Dependencies are locked: `Cargo.lock` (four workspaces),
`package-lock.json`, `packaging/requirements-lock*.txt`.

| Need | Linux (today) | Windows (Proposed) | macOS (Proposed) |
|---|---|---|---|
| Git | yes | Git for Windows, `core.autocrlf=false` | Command Line Tools |
| Rust | rustup 1.98.1 | `x86_64-pc-windows-msvc` | `aarch64-apple-darwin` |
| C/C++ | gcc | Visual Studio Build Tools, C++ workload and Windows SDK | `xcode-select --install` |
| CMake | yes | yes | Homebrew or installer |
| `protoc` 27+ | optional | **prebuilt, recommended** | optional |
| Web view | `libwebkit2gtk-4.1-dev`, `libgtk-3-dev` | [WebView2](https://v2.tauri.app/start/prerequisites/) (present on Windows 11) | built in |
| Python | 3.12 + venv | 3.12 x64 from python.org | 3.12 arm64 |
| Node | 20.19+ / 22.12+ | same | same |
| Model server | Ollama | Ollama | Ollama |
| Sandbox | `bubblewrap`, user namespaces | built-in APIs | `sandbox-exec` or XPC |
| Signing | none | Authenticode certificate | Apple Developer account |
| Voice only | ALSA, speexdsp, WebRTC APM dev files | see section I | see section I |

First build on a new machine needs the network once (`cargo fetch`, `npm ci`, wheel download, model pull). For offline
machines, prepare `cargo vendor`, an npm cache, a wheelhouse per OS (wheels are OS specific; the Linux wheelhouse is
useless elsewhere) and a copy of the model folders.

**Suggested first commands after cloning** (Proposed; they will fail until phase 1 and 2 are done):

```
git switch rust-app
cargo fetch
cargo build --release -p docket-core                      # should build anywhere
cargo build --release -p docket-knowledge --no-default-features   # PROTOC set
cargo build --release -p docketd -p docket-proto --no-default-features
```

## 8. Python lock files

*Verified.* `requirements-lock.txt` pins 15 `nvidia-*` packages and `triton` with no platform markers and
`torch==2.14.0`; `requirements-lock-cpu.txt` pins `torch==2.14.0+cpu`. `make-venv.sh` and `install.sh` install exactly
these.

**Proposed:** create `requirements-lock-windows.txt` and `requirements-lock-macos.txt`, resolved on those systems from the
CPU lock, and add none of the GPU pins. On macOS the `+cpu` suffix
does not exist on PyPI. Keep every other version identical; record any that must differ.

## 9. Third-party dependency support

| Dependency | Windows x64 | macOS arm64 | macOS Intel | Evidence |
|---|---|---|---|---|
| `lancedb` 0.39.0 wheel | yes | yes (11+) | **no** | **Verified**, [PyPI file list](https://pypi.org/pypi/lancedb/0.39.0/json) |
| `torch` 2.14.0 wheel (cp312) | yes | yes (**14+**) | **no** | **Verified**, [PyPI file list](https://pypi.org/pypi/torch/2.14.0/json) |
| Windows on ARM | no `lancedb` wheel | n/a | n/a | **Verified**, same list |
| `torchvision` 0.29.0, `docling-parse` 7.20.0, `pyarrow` 25.0.1, `opencv-python`, `tokenizers`, `pypdfium2` 5.13.0 | expected | expected | unknown | **Unverified**; check each file list before promising |
| `lance` Rust 12.0.0 | expected | expected | expected | **Unverified** build |
| Tauri 2.11.6 | yes | yes | yes | platform support; this repo's extra GTK code no |
| Ollama | yes | yes | yes | [docs](https://docs.ollama.com/gpu) |
| `cpal`, `ort` | yes | yes | yes | **Unverified** for these pins |
| `speexdsp`, WebRTC audio processing | uncertain | via Homebrew | via Homebrew | **Unverified** |
| `ring`, `rustls`, bundled `rusqlite` | yes | yes | yes | **Unverified** here, widely used |

So the macOS floor is **macOS 14 on Apple silicon**, set by the torch wheel.

## 10. Phased porting order

Do one OS first. **Proposed: macOS first** (Unix sockets, `flock`, signals and process groups already work; the gaps are
sandbox, path safety and packaging), **then Windows** (new IPC, processes, locks and filesystem). If the users are on
Windows, swap them, and expect phases 2 to 5 to be much larger.

```mermaid
flowchart TB
    P0["0. Decide scope and target OS"]:::card
    P1["1. Put a platform layer in place on Linux"]:::card
    P2["2. Core compiles and tests pass"]:::card
    P3["3. Daemon serves securely"]:::card
    P4["4. Sandboxed document import"]:::card
    P5["5. Window, approval and keys"]:::card
    P6["6. Launcher and installer"]:::card
    P7["7. Voice"]:::card
    P8["8. Workspace tools, browser, computer control"]:::card
    P0 --> P1 --> P2 --> P3 --> P4 --> P5 --> P6 --> P7 --> P8
    classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
```

A release is possible after phase 6.

**Phase 0. Decide.** Scope list (in: import, search, ask, citations, table arithmetic, conversations, memory, reminders,
backup; out: items marked R1 yes). Approve new dependencies. Add `.gitattributes`.
*Accept:* written scope; a clone on the target OS has LF files.

**Phase 1. Platform layer on Linux.** Section 4: move IPC, processes, locks, paths, sandbox start, system probes behind
interfaces. Fix B4, C5, F1, F3 so that "cannot check" is an error, never a silent pass.
*Accept:* targeted Linux tests pass; `docket config` output unchanged; no `std::os::unix` or `libc::` outside the platform
modules and Linux-only files (grep check).

**Phase 2. Core compiles.** `docket-core`, `docket-proto`, `docket-knowledge`, then `docketd` with Linux-only features
compiled out. Python package imports.
*Accept:* `cargo build -p docketd --no-default-features` succeeds; `cargo test -p docket-core -p docket-knowledge` passes
or has a listed reason per skipped test; `python -m docket --help` runs; arithmetic and verification fixtures give
identical results to Linux.

**Phase 3. Daemon serves.** A1 to A3, B1 to B3, C3, C4, G1, G4, N.
*Accept:* `docket-cli` asks a question on a test library of text files and gets a cited answer; **a second OS user is
refused** (P1); killing the daemon forcibly leaves no worker or helper process (P8); Rust and Python exclude each other on
the writer lock in both directions (P7); library files are not readable by the second user (P9).

**Phase 4. Document import.** D1, D2, L1, L2, C2, C5.
*Accept:* a PDF, a scanned PDF, DOCX, XLSX and PPTX import and are cited; an escape test run inside each sandbox cannot
open a canary file in the home folder, cannot open a network connection, and is killed when over memory or time; with the
sandbox disabled, import is refused with a clear message (P11); parity fixtures match; a backup from Linux restores (note
C7 on stored paths), and an interrupted restore recovers.

**Phase 5. Window, approval, keys.** H1, H2, A5, A6, E1.
*Accept:* the window starts from the daemon and approves one action through the native dialog; a process that is not that
window cannot approve (connecting to the socket and posting a decision is refused); the web page has no new permissions
(`capabilities/main.json` unchanged); encrypted records survive restart; key export and import work; reminders fire at the
right local time.

**Phase 6. Launcher and installer.** O, P, section 8.
*Accept:* on a clean user account with no developer tools: install, install Ollama, pull the two models, import, ask,
quit, uninstall keeping the library. With the network off, everything after installation still works.

**Phase 7. Voice.** Section I, push-to-talk first, hands-free and echo cancellation later.
*Accept:* permission prompt appears; one spoken question gets a spoken answer on real hardware; no helper left after quit.

**Phase 8. Optional features.** C1 first (it gates workspace tools), then D4, K, J. Each needs its own security review.
*Accept:* the `fsafe` tests, extended with Windows names, junctions and case variants, pass on that OS.

## 11. The earlier portability audit, checked

`docs/engineering/PORTABILITY_AUDIT.md` (23 December) is about **moving a checkout to another Linux machine**, not about
other operating systems; it says it claims no Windows or macOS support. Do not use it as a porting inventory.

| Its claim | Check on 28 December |
|---|---|
| Linux only | Still true. |
| `crates/`, `services/`, `tooling/` paths | Old layout; now `agent/`, `scripts/`, `voice/` (`AGENTS.md`). |
| Models `qwen3:14b` | Out of date: launcher default is `qwen3.5:9b-q4_K_M` (`scripts/launch/inference.sh`). |
| Provider settings are explicit and local-first | Holds; `provider.env` is read by daemon, window, Python and launchers. |
| Kernel model address is loopback only and not covered by the new settings | Loopback rule holds (`kernel/mod.rs:151`). It now follows a configured server (`mod.rs:142-175`), so "not covered" is out of date. |
| No executable code depends on `/home/pc` | Not re-checked in full; no such path appeared in the OS-dependency searches. |
| Linked venvs, ledger hook pointing at another checkout (findings 1 to 3) | Machine-local; a fresh clone does not inherit them. `scripts/launch/kernel.sh` still falls back to `agent/python/.venv-worker`. |
| System packages: Python 3.12, egui graphics libraries, LibreOffice, `secretstorage` | Incomplete for today: also GTK and WebKitGTK, `bubblewrap`, `curl`, PDFium from the venv, and for voice ALSA, speexdsp, WebRTC audio processing, PulseAudio/PipeWire tools. |

What the audit does not cover at all: sockets and peer checks, the approval channel, `openat2`, atomic exchange,
sandboxes, locks, process lifecycle, `/proc`, the desktop shell and audio.

## 12. What is not verified

- No build or test was run for Windows or macOS, or for this document at all.
- `AppContainer` with Python, torch and PDFium inside it. **Do this spike first on Windows.**
- `sandbox-exec` or XPC with the same stack on macOS. **Do this spike first on macOS.**
- Whether the Windows web view passes the `tauri://localhost` navigation check.
- `protobuf-src` under MSVC; other wheels' availability; Obscura, WebRTC audio processing and speech engines off Linux.
- `O_RESOLVE_BENEATH` on macOS; memory limits under `setrlimit` on macOS.
- GPU speed of the chosen model on Windows with an AMD RX 9000 card.
- Line numbers were taken from a search of head `aff82e04`; ranges are approximate to the function.
- The search for OS dependencies was by pattern. A compile on the target OS will find more. Python's `subprocess`,
  path-string handling and text encodings (Windows defaults to a non-UTF-8 code page unless UTF-8 mode is on) deserve a
  pass of their own: set `PYTHONUTF8=1` for the worker (**Proposed**).
