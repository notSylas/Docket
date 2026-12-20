# Grounding

| question | answered from |
|---|---|
| missing required fields | page data (required, filled). No model |
| where is X | element or drawn-region box, with "covered" state. No model |
| what changed | difference of page and OCR text between two looks |
| anything else | model reading, labelled "my reading, not checked"; numbers not found in OCR or page text are flagged; replies claiming an action are withheld |

Pressing a drawn control: fresh capture → exactly one region with that name and no page element of that name → effect must be `view` → `click_at` with version and name → the adapter re-checks version, picture hash and region → capture again → success only if the picture changed.

Verified with the real adapter: wrong name, old version, out of bounds and a button covered by a dialog are refused. Not tested: window resizing and other scale factors (the viewport is fixed), and moving elements beyond the existing replaced-element test.
