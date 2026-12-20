# Multi-field form workflow

Fixture only: the synthetic portal's site request form.

1. Ask to send it with required fields empty: it names them and prepares nothing.
2. "fill in the form from the <file words>": only `Label: value` lines of one workspace file whose labels match the form are
   typed. Two matching files or two values for one label: it asks or leaves the field empty and says so.
3. "change the <label> to <value>": types that one field. A waiting preview is replaced; the old one cannot be approved.
4. One preview lists the form, the application, every field, the page reading it came from and the effect.
5. Approval only in the desktop window the service opens. It expires and is used once.
6. Before submitting, the form's shape is checked; a changed form stops the action.
7. Afterwards the listed reference on the page is read back to verify.

## Checked in the real approval window (`approval_gui.py`, 15/15)
Release build, no debug hooks, private display, found by reading screenshots and pressed with real pointer events. Automated,
not a human. Zero generations (scripted model replies). Covered: form identity and all fields shown; only the window can
approve; correction replaces the preview; Reject sends nothing; Approve sends exactly the previewed values once; further
presses send nothing; expiry. Screenshots in `screens/`.

Not covered: physical input, a human reviewer, other window sizes for this panel.
