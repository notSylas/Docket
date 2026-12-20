# Limitations of this checkpoint (experimental; native flow NOT verified)

* **Native application reliability is insufficient.** Frozen: 2 of 9. Targeted verification after the routing fix: 7 of 9
  graded by hand (8 of 9 by script), below the bar of 8. Both results stand.
* **Cross-session viewer isolation failed.** A second session could press a button in the first session's viewer and read
  what appeared.
* **An unsupported grounded claim occurred.** A follow-up was answered without observing the record, with invented risks
  attributed to it.
* **Free-wording return to the viewer failed** and wandered into browser exploration.
* **The automated evaluator produced a false positive:** the expected word "live" matched inside "delivered".

Off by default. Not general computer use. Not production ready.
