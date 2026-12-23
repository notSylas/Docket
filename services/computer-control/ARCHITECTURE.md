# Computer control foundation (Stage 6A)

Status: mock-only foundation, now wired into the kernel as the permissioned tool `computer.act` (crates/docketd/src/kernel/computer.rs,
off by default; only the simulated `fixture` backend exists). It injects no real input, takes no screenshot and touches no real
application. A real X11 + AT-SPI backend is not built; see NOTICE for the step-hygiene attribution.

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
kernel (`crates/docketd/src/kernel/approval.rs`: bound to a digest, expires, single use); the digest here is FNV-1a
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

## Not verified / not implemented
- A real AT-SPI backend (D-Bus via atspi/zbus), its event handling and real-app tree quirks.
- Any input injection, portal use, or screenshot capture; Wayland versus X11 behaviour is documented, not tested.
- Kernel wiring, SHA-256 digests, durable approval storage, audit journal.
- The observe-then-perform gap (TOCTOU) cannot be closed by software here: a node can change between revalidation and
  delivery. Mitigations are the immediate revalidation, post-condition verification, and per-batch approval; AT-SPI
  action invocation by object path narrows the gap compared with coordinate clicks.
- Steps whose targets only appear after an earlier step (a dialog's buttons) cannot be in the same batch; the planner must re-plan.
