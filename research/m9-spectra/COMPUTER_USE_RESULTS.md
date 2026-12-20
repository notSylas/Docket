# Workflows

Working operations: open/close browser, open a link, go back, switch tab, press a named drawn view control, type into a named box, look, highlight, and the existing approved portal and simulated-mail actions.

| workflow | result |
|---|---|
| A visual explanation | done, real model (`workflows-image.json`) and recorded audio |
| B project navigation | partly: found the project by name and verified its page on the known portal layout. Unfamiliar layouts were not tested |
| C form preparation | partly: feedback form typed, approved through the API as the desktop does, fixture record verified. Site request form: missing fields found and filled, **no submit action for multi-field forms**. Values were typed by the user, not pulled from a document or email |
| D native application | **not done**: the registered test apps draw nothing and no isolated display exists; the text adapter is kept |
| E cross-capability | **not done**: no screen-against-report comparison |

Unsupported: host desktop capture or control, generic pointer/keyboard, arbitrary scripts or shell, clicking anything not named by the adapter.
