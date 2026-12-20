# Design fidelity

`screens/compare-design.png` puts the approved design beside the running window. Narrow layouts are in `screens/w800x700`
and `screens/w640x700`; neither overflows.

Same: tokens, header, orb, state chip, headline, dock, composer, contextual panel and its expanded form, document card and
highlight, reduced motion. No permanent sidebar, nothing infrastructural at launch.

Different:

| Difference | Reason |
|---|---|
| System font where Inter is missing | no font is bundled or downloaded |
| Microphone and stop dimmed, "Voice not connected" | voice is not connected |
| Suggestion chips replaced by history links | the chips ran scripted demos |
| Footer reads "Experimental · test data only" | true of this build |
| Evidence is passage text, not a rendered table | what the daemon returns |
| Confirmation is a plain GTK dialog | it must be outside the page |

A window covered while a panel closes can keep the old picture until it is visible again; a test capture showed this once.

Keyboard: 8 focusable controls on the home view, none unnamed. No screen reader was tested.
