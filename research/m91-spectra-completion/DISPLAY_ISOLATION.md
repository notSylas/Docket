# Display isolation

A virtual display alone is not a sandbox. The isolation comes from `app/visual/desk.sh`, which runs Xvfb, the application
and the controller together inside bubblewrap.

## Mechanism
`--unshare-all` (own network, PID, IPC, UTS, user namespaces), `--clearenv`, `--die-with-parent`, `--new-session`,
read-only `/usr` and fonts, tmpfs `/tmp`, no `/home` and no `/run/user`, read-only root, one writable session folder for
the pictures. Xvfb runs with `-nolisten tcp`. The private network namespace also hides the host's abstract X sockets.

## Exercised, not assumed (`app/visual/test_desk.py`, probe mode)
| wall | how tested | result |
|---|---|---|
| host windows / screen | connect to host X sockets (abstract and file) | unreachable; no `DISPLAY` inherited |
| clipboard | owner of CLIPBOARD on the private display | none; host clipboard not reachable without the host X server |
| keyboard and pointer | XTEST goes only to the display started inside the sandbox | host display unreachable |
| network | canary TCP listeners on the host; model ports; a public address | none reached; only `lo` |
| files | canary file in the host's home; write outside the session folder | not readable; write refused |
| credentials, browser profiles | `/home` empty, `/run/user` absent | not present |

The canaries are first shown to be reachable from outside, so a pass is not an empty test.

## What this is not
Not a virtual machine: the kernel is shared. A kernel or bubblewrap flaw is outside what was tested. The application run
inside is our own; hostile native applications were not tried.

## Separate from the above: the approval-window check
`approval_gui.py` runs the real desktop app on another private Xvfb that is **not** inside bubblewrap (the app needs
docketd's socket). It keeps the window off the person's screen; it is test plumbing, not a security boundary.
