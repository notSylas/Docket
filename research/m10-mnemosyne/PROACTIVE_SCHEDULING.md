# Proactive scheduling

| Kind | Does | May not |
|---|---|---|
| reminder | notifies; if the saved value changed, says so | act |
| check | reads one portal project, compares, notifies on change; closes a browser it opened | write anything |
| summary | lists saved entries and tasks about a subject | read documents or mail, write files |

Every job is shown first and starts on the owner's yes, has a purpose, a scope, a run budget (30 daily or 12 weekly by
default, 60 at most), a one-year expiry, and pause, resume, cancel.

- Runs on the existing task supervisor tick, **only while the service runs**. No system service is installed.
- A missed time is reported once, marked late; other missed repeats are skipped.
- Notification name = job + due time, written before the job advances, so a restart cannot duplicate it.
- Repeats are computed in local wall-clock time; a clock set back does not refire.
- Tests move time with `<data>/.kernel/records/clock-offset-ms`.

Not done: no monthly recurrence, no summary-to-report-file step with approval (journey C ends at the notification), and no
operating-system notification: they appear in the app and on asking.
