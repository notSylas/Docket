# Visual state comparison

## The M9 defect
"What changed?" right after a press answered that nothing had changed: it compared the current view with a look taken
*after* the press.

## Now
Before every interaction the kernel keeps a baseline (`Before`): the previous observation, the last look, and a
description of the interaction. It is taken for click, click at a point, fill, back, navigate, open, search and tab
selection, and is dropped with the session or account.

The comparison is structured first: title, field values, values in text boxes, then added and removed lines of page text
and of text read off the picture. The answer says what it compares against ("after you pressed ...").

It never turns "I found nothing" into "nothing changed":
* identical pictures: "Nothing visible has changed since ...: the picture is identical."
* pictures differ but no difference is found: "I can't see a difference ... That isn't proof that nothing changed."

## Related corrections
* A question about the chart or screen on display stays with the screen (content words shared with the view, or screen
  words) unless the person names documents, files or mail. Nothing is specific to the M9 chart.
* Text boxes are reported as entered value / nothing entered / grey hint that is not a value / hidden.

## Limits
Differences are textual and structural. A change only in colour, shape or position is reported as uncertainty. The word
overlap rule can still send an ambiguous question to the wrong source; naming the source overrides it.
