# Workspace capability: what is and is not guaranteed

Experimental, off by default (`app/kernel.sh ... --workspace`, `DOCKET_KERNEL_WORKSPACE`), synthetic files only.
Evidence: `app/docketd/tests/kernel.rs` (scripted model server). Real-model runs on the same fixtures are in `eval/final-*.jsonl`; they test behaviour, not the security boundary and the unit tests in
`kernel/{fsafe,workspace,apps}.rs`.

## Guaranteed, and tested

- The folder is refused if it is the home folder or above it, lies inside a git repository (links resolved first), or
  already holds files Docket did not make. Nothing is created in a refused folder.
- Every path is opened with `openat2` under one held directory descriptor, with `RESOLVE_BENEATH`, `NO_SYMLINKS`,
  `NO_MAGICLINKS` and `NO_XDEV`. Checks are made with `fstat` on the opened descriptor.
- Refused: absolute paths, `..`, symbolic links, hard-linked files, pipes, hidden names, credential-like names, files
  over 256 KB, more than four folder levels.
- Default deny. The grant (workspace id, root, `read`/`write`, principal `local`, session `local`, revoked) is read at
  proposal, at approval and again right before execution. Revocation survives a restart. There is no route that grants.
- Revocation erases stored answers and proposal text taken from the workspace, voids waiting actions, drops their
  stored content, stops opened applications and removes file names from what the model is told.
- Every change needs the existing approval (bound to a digest of arguments and file version), journal and deadline.
  Words, typed or spoken, approve nothing.
- No delete. No write over another file: new names use `renameat2(RENAME_NOREPLACE)`. A created or copied file appears
  whole (temporary file, then rename). An edit swaps the two versions atomically, checks the one that came out and swaps
  back if it is not the approved one.
- A change in content, inode, or a swap for a link between preview and approval invalidates the action.
- After a crash nothing is repeated; reconciliation only reads.
- A file's **text** reaches the model in one place only: a question about that file (`ask_file`), in a separate call
  with no schema and no goals, so nothing in the file can name an operation. The reply is only shown. It is never part of
  the context that decides actions, on that turn or later. A reply claiming a change was made is refused. Reading,
  searching and comparing send no file text to the model.

## Not guaranteed

- **A hostile process of the same user is out of scope.** It can edit the workspace, the grant file, the journal, the
  test-application scripts or the daemon's environment, and can send input to the approval window.
- Between the last check and a rename or copy there is a window. A rename moves whatever has the name at that instant;
  the read-back then reports "unknown", it does not prevent it.
- A writer that keeps a descriptor open can change a file after it was checked.
- A crash in the middle of an edit or create can leave a hidden `.docket-tmp-*` file, which may hold the old or the new
  content. No tool lists it and nothing cleans it up.
- The previous content of an edited file is not kept. There is no undo.
- File **names** are sent to the model. A file name is untrusted text too; names here are either the fixtures or words
  the user used. A workspace filled by others would break that assumption.
- A dictated text, a shown result saved to a file, or words in an edit can carry hostile text into a file. It is shown in
  the preview; it has no authority.
- Records, previews and conversations hold file content in plain files with user-only permissions. Deletion is not
  forensic erasure.
- Mount crossing (`NO_XDEV`) and the refusal on a kernel without `openat2` are written to fail closed but were not
  exercised: no mount was made and the kernel here is 6.8.
- Time bounds are coarse: search stops after 2 s or 20 hits and a walk after 500 entries; single file system calls are not
  interruptible.
