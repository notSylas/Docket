# Memory security (OWASP ASI06, LLM01:2026, AI Agent Security Cheat Sheet, read for M10)

| Risk | Control | Tested |
|---|---|---|
| Poisoning from a document or record | Nothing is written without the owner's agreement; memory-writing goals must be carried by the user's words | record text asking to approve payments and schedule mail: nothing saved or scheduled |
| Model invents a memory or adds figures | carried-words and new-figure check | yes |
| Saved text that reads as an instruction | sent as data; grants and approvals never read memory | yes |
| Re-ingesting the assistant's output | refused as a source | by construction |
| Cross-session retrieval | owner filter before anything | yes |
| Hidden characters | zero-width, direction and tag characters stripped before preview and save | unit test |
| Secrets | pattern refusal; the turn's text is replaced | yes (patterns only) |
| Forgotten data returning | turns erased; no autonomous consolidation | yes |
| Unrequested future action | jobs come only from the user's words and need agreement; a job can only read and notify | yes |

## At rest
Plain JSON, 0600 files in 0700 folders, no encryption. This stops other users, not a process running as you, a stolen
unencrypted disk, or a backup. No custom cryptography was added.

## Not covered
Secret detection is a pattern list and will miss unfamiliar forms. No integrity MAC on records, no rate limit on writes,
no quarantine or rollback. Prompt injection has no reliable prevention; the controls above bound what it can cause.
