# Native computer use: what exists

One registered application, written for this test: a GTK record viewer on a private Xvfb inside bubblewrap. It is **not**
general computer use and not arbitrary desktop applications.

| step (assignment section 16) | how |
|---|---|
| locate an authorized file | words matched against workspace files the session may read; none or several: it says so or asks |
| launch and open | "open the <words> record in the record viewer" |
| observe | widgets, fields, dialog and list from the application; screenshot of the private display |
| answer about it | Qwen4 with the picture; labelled "my reading, not checked" |
| bounded interaction | named button (real XTEST pointer), up to 80 plain characters into a named box, list scroll, Close |
| observe and verify | wait for a settled screen; typed text is read back; what is newly shown is quoted |
| close | "close the record viewer"; the display and application die with the session |

## Limits on input
Effects are a table in the controller, not something the application or the model declares: view actions only. "Save record"
is refused. A click by coordinate needs the current view version and the name of the control at that point. Covered controls,
stale references and unknown controls are refused. No global input, macros, shell or scripts.

## Not implemented
Arbitrary applications, drag, keyboard shortcuts, menus, file dialogs, saving or any change through the native application,
accessibility-tree discovery for third-party programs, mixed scaling on a real monitor.

## Evidence
`app/visual/test_desk.py` (8, deterministic, sizes 700x640 to 1400x1000 and 2x scale), kernel tests for open, press,
typed text, refusal and hostile content, `dev-native.json.out` (real Qwen4).
