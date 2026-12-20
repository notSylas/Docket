# M8.5: task status, references and cancellation

- Status text is built from the supervisor's records. The model may only say that status was asked for.
- A task is referred to by number ("task 4", "task number four", "number two"), kind, subject, or "the task" when one fits. Several fits are asked about.
- A numbered task means only that task: a missing one is reported missing, a finished one is reported finished.
- "Call off task N", "give up on", "forget about", "get rid of" and similar cancel without a model call. Questions beginning "did", "is", "why" and the like never cancel.
- "Stop" ends speech or the current reply and leaves background tasks running.
- A change waiting for approval that no task prepared is not cancelled by a task number, and the reverse.

Tested by `taskchat` unit tests and `tests/nexus` (real daemon, scripted model). Real-model interpretation: `diag.json` (exposed development probes, not an evaluation).

Limit: a request that needs the model waits for the generation a background task is running. Code-read commands do not.
