# Computer control foundation (Stage 6A)

Status: wired into the kernel as the permissioned tool `computer.act` (agent/daemon/src/kernel/computer.rs, off by default).
Two backends: the simulated `fixture`, and `linux-atspi` (src/linux_atspi.rs + helper/atspi_helper.py), which only runs on an
explicitly named disposable display and session bus. It uses accessibility actions only (no XTEST, no synthetic input) and
takes no screenshot. See NOTICE for the step-hygiene attribution.

## From chat

With computer control on, fixed wording is read by code (kernel/computer_chat.rs), never by a model: "which windows can you
control", "use the X window", "what is in the window", "click Save", "tick the Agree box", "type \"...\" into the Name field",
"select Beta in the list", "scroll down", "stop controlling the window", "cancel that". Looking needs a selected window;
every input becomes a proposal for the approval control. It needs actions on, and for the real backend:

    DOCKET_KERNEL_ACTIONS=on  DOCKET_KERNEL_COMPUTER=linux-atspi  DOCKET_COMPUTER_DISPOSABLE=1
    DOCKET_COMPUTER_DISPLAY=:N (N >= 10)  DOCKET_COMPUTER_DBUS=unix:...  DOCKET_COMPUTER_APPS=name,name

`scroll` is one unit (most of a page) and is checked by the next hidden row coming into view. A click whose effect cannot
be named in advance declares `window_changed`, and its report says that only a change was seen. Vertical lists only; a
window with several lists, or a list whose rows are not exposed as list items, is not scrolled.

## Model (from the OpenSky comparison)
1. Whole-batch validation before any step (`validate`): every problem is listed, not the first.
2. Target identification: stable node id plus the role and name the planner saw (identity predicate), bound to the snapshot hash.
3. Revalidation immediately before every input (`exec::execute`): re-observe, then the same checks plus "still in the same
   app and window", "keystroke targets already focused", approval still unexpired.
4. Execution verification: a declared `Expectation` is checked against a fresh observation with a bounded wait.
5. Safe failure: the first mismatch stops the batch; no blind retry; typed `Outcome` and a step log. A cancelled batch never reports `Completed`.
6. Zero-wrong-action tests: the mock records which node actually received each input; refusal cases assert an empty log.

Fail-closed defaults: `Policy::default()` allows nothing; a node that does not state it is visible and enabled is neither;
unknown roles are never targetable; two matches (same id, or same role and name in one window) refuse; a visible modal
dialog of the same app, or any visible dialog covering the target, refuses; secret-like fields (password role, source
flag, name markers) refuse typing and keys; keys must be on an allow-list; approval-gated kinds need a single-use token
bound to the exact batch digest.

Node names and labels are data. They are compared, never interpreted; nothing in a name can widen the policy.

## Contract
`contract.rs` (version 1, serde JSON): `UiNode`, `Snapshot`, `Target`, `Action`, `Expectation`, `Step`, `ActionBatch`,
`ApprovalToken`, `Policy`, `Refusal`, `Problem`. `exec.rs`: `Outcome` (`Completed`, `Refused`, `StoppedAfterStep`,
`VerificationFailed`, `BackendFailed`, `Cancelled`), `StepLog`, `Report`, trait `Backend`. Approval vocabulary mirrors the
kernel (`agent/daemon/src/kernel/approval.rs`: bound to a digest, expires, single use); the digest here is FNV-1a
(change detection only), so kernel wiring must bind with the kernel's SHA-256 digest and its approval control.

## Linux mechanisms (research notes; NONE implemented here)
- Perception, primary: AT-SPI2 over D-Bus (`org.a11y.Bus`). Gives roles, names, states, extents, actions, text. Browsers and
  Electron expose it only when accessibility is enabled. `atspi_shape.rs` accepts an AT-SPI-shaped JSON dump
  ("push button", "password text", states such as showing/visible/enabled/sensitive) and converts it to `UiNode`.
- Input on X11: XTest (`XTestFakeKeyEvent`/`XTestFakeButtonEvent`) works across clients; any X client can also observe
  and inject, so there is no isolation between applications.
- Input on Wayland: no global injection by design. Options are `org.freedesktop.portal.RemoteDesktop` (user-granted
  session, compositor support varies) or libei/EIS, or per-compositor protocols. AT-SPI actions (`DoAction`) can click
  buttons without synthetic pointer input.
- Screenshots: `org.freedesktop.portal.Screenshot` / ScreenCast on Wayland (prompts the user), X11 `XGetImage`.
- Screenshot perception is secondary and approval-gated: pixels can contain secrets and cannot name a stable target, so
  they are a fallback for apps with no accessibility tree, never the basis of an unverified action.

## Verified here
Contract round trips, whole-batch validation, revalidation, verification, cancellation, failure outcomes and the
zero-wrong-action behaviour against the simulated app (`tests/zero_wrong_action.rs`, including a seeded 2000-case
randomized mutation test) and AT-SPI-shaped handwritten fixtures.

## Real backend: what the toolkits deliver (tests/real/run.sh, private Xvfb and buses)
- GTK 3: window identification, click, focus, text entry, dialogs, scrolling. `Component.scroll_to` is refused by GTK, so
  scrolling sets the enclosing scroll pane's scroll bar through the AT-SPI Value interface and succeeds only if the position
  is seen to change.
- GTK 4 (4.14): click and scrolling; no GrabFocus, so focus and therefore typing are refused. It reports SENSITIVE without
  ENABLED; for GTK 4 only, SENSITIVE counts as enabled (a disabled control has neither).
- WebKitGTK: click and focus; no EditableText, so typing is refused; static page text is not part of the snapshot.

## Not verified / not implemented
- Event handling, Wayland, Qt and Electron applications, portal use, screenshot perception.
- Durable approval storage and audit journal for this crate on its own (the kernel provides them for `computer.act`).
- The observe-then-perform gap (TOCTOU) cannot be closed by software here: a node can change between revalidation and
  delivery. Mitigations are the immediate revalidation, post-condition verification, and per-batch approval; AT-SPI
  action invocation by object path narrows the gap compared with coordinate clicks.
- Steps whose targets only appear after an earlier step (a dialog's buttons) cannot be in the same batch; the planner must re-plan.
