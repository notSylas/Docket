# Founder test guide

Start (from the repository root of the `Local_Agent-mnemosyne` worktree):

```
research/m10-mnemosyne/start.sh
```

Closing the window stops everything. All data is synthetic, under `~/docket-m10-scratch`.
If something is left running: `research/m10-mnemosyne/start.sh stop`.

Say or type these, in order:

1. `remember that the Atlas testing deadline is January 15`, then `save it`
2. Start a new conversation. `when is the Atlas testing deadline?`, then `when did I tell you that?`
3. `the Atlas testing deadline is January 20 now, not January 15`, then `yes`
4. `remind me about the Atlas testing deadline`, then `schedule it`
5. Close the window, run the start command again, then `what do you remember about Atlas?` and `what reminders are active?`
6. Open **Memory** in the sidebar: search, Correct, Forget (asks twice). Open **Tasks**: scheduled items and notifications.
7. `open the pump record in the record viewer`, then `what should someone be careful about?`
8. `close the record viewer`, then `back to the pump record please`
9. `tell me if the Beacon project changes`, then `schedule it`
10. `forget that deadline`, then `yes, forget it`

Expected: nothing is saved or scheduled before you agree, and after step 10 the date is gone from the earlier conversations.

Not tested by anyone yet: a physical microphone and speaker, and a person using the desktop window.
