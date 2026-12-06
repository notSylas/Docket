# DQC-1 reference audit (blind, three independent AI auditors; AI-prepared, NOT human-verified)

Auditors saw only question, documents, scope and history (no references, no author files, no Docket output) and computed each of the 110 answerable
items from the source documents. Mechanical comparison against each reference's required-fact regexes: 102 of 110 independently reproduce every
required fact; the other 8 were read by hand: f07, p03, u11, u15, u16, u19 agree semantically (wording/regex format only); g03 and g05 are the
ambiguity controls where the auditor silently chose one reading (the reference requires both readings, so a silent single reading fails).
Auditor-flagged design concerns (not value disagreements): s15, g02/s08 (no Farm Credit System total row: the references sum the two lines), p18,
x07 (tie), m06 (no fee in text), u04, p09 (142,653 vs 142,652 rounding), s12 (dagger), s20 (two rates for one quarter-end), s13, x16, g01, g04, c01-c05
(versions disagree; intended). History answers inside f01-f10 were all confirmed correct. Questions are frozen as written; none is reclassified later.
