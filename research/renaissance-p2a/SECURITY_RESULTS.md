# Security results

## Boundaries

- Capability file grants 14 named commands to one window. No shell, filesystem, HTTP, opener or core plugin.
- Content policy allows bundled files only; no eval, inline script, frames, forms or remote connections.
- Navigation is limited to the bundled page; new windows are denied.
- Tauri 2.11.6 (patched for GHSA-w28w-mhc8-qvjv).

## Tried from inside the page

All refused: calling `approve`, a forged action id, path and header injection in ids, shell, filesystem, window, webview
and event plugin calls, a remote fetch, `window.open`, `eval`, an inline script. Hostile markup in an answer was shown as
text and ran nothing.

## Confirmation

The dialog is drawn by Rust from the daemon's record, not from the page; rewriting the page's preview changed nothing.
Approve is inactive for 1.2 s and Close is the default. One dialog at a time with a pause between. Before sending an
approval the action is read again and must have the same digest and rows. A decided action cannot be replayed. The dialog
is withdrawn if the action changes while open.

## Typed confirmation from the web window (found in review, fixed)

Saving, deleting and marking memory, and creating a schedule, waited for a typed "yes" that the page could send.

The adapter now marks every turn `webview`, which the page cannot change. The daemon accepts no agreement from such a
turn. Only the native dialog, over the private channel, applies a proposal, once, and only if a digest of the session,
conversation, shown text, exact change and the records it touches still matches.

| Tried | Result |
|---|---|
| "save it", "yes", "confirm", "schedule it", "yes, forget it" typed | nothing changed |
| forged id; empty or another proposal's digest | refused |
| same confirmation twice | refused |
| proposal replaced, its conversation deleted, its record removed, 16 minutes old | refused |
| one-off reminder whose time had passed | refused |
| `consent` command from the page | refused by the capability file |

Daemon tests are in `tests/renaissance`; the real window was run end to end. Cross-session: only the local session's
proposals are reachable over the channel.

## Residual risks

- Typing can still decline a proposal, cancel, pause or resume an existing reminder, and turn memory off or on. None of
  these creates or deletes stored content.
- egui, the terminal chat and voice still confirm by words. They have no web page.
- A client on the local socket running as you can still use the daemon's memory routes directly, as before.
- A compromised page could also reject actions or ask for dialogs repeatedly.
- On X11 another program running as you can watch the window and synthesise clicks, the dialog included.
- The adapter is new code without independent review. A native dialog is not proof of comprehensive security.
