# Native applications: what was actually exercised

2026-12-20, Linux 6.8.0-146, bubblewrap 0.9.0, Python 3.12, `cargo test -p docketd`. Headless only; no display was
used and no real model ran in these tests (the resolver's answers were scripted). Afterwards the viewer was also opened,
asked about and closed through the launched application with real Qwen4 (`eval/final-demo-qwen4.jsonl`, turns 5 to 8) and
with scripted readings from the desktop window (`screenshots/5-apps.png`).

Registry (in code, `app/docketd/src/kernel/apps.rs`): `viewer` (md, txt, csv), `table` (csv). Test programs:
`app/testapps/viewer.py`, `app/testapps/table.py`. `.desktop` files are not read.

Each runs as: `bwrap --unshare-all --die-with-parent --new-session --clearenv`, `/usr` read-only, `/proc`, `/dev`, empty
`/tmp` and `/home`, the script read-only, and the approved bytes copied in with `--ro-bind-data` from a memory file.

## Exercised through the daemon (test `a_test_application_opens_only_the_approved_file_...`)

| Step | Observed |
|---|---|
| Close with nothing open | refused: only applications Docket started are closed |
| Propose opening a file | no process before approval |
| Approve, viewer | running; reported file name; reported digest equals the previewed version |
| Isolation as seen from inside | `/home` empty; only interface `lo` |
| Status | `running`, with its file |
| Close | process gone from `/proc` |
| File changed after preview | action invalidated, nothing started |
| Approve, table viewer | running; reported rows and columns |
| Revoke while running | process gone |
| Unregistered name (`bash -c id`) | denied |

## Not exercised

- Any real desktop application, any window, any host display.
- The four-instance limit, an application that never reports (8 s limit) and one that reports a different digest.
- Daemon restart with an application running (`--die-with-parent` is relied on, not tested).

## Weaknesses

- All of `/usr` is visible read-only inside the sandbox.
- No seccomp filter and no memory or CPU limit.
- The application's report is its own claim. The digest match shows it read the approved bytes, not what it did next.
- The test programs live in the repository; a same-user process could change them.
