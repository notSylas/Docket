# Session isolation

## Boundary
The principal is the local OS user (socket 0600 in a 0700 folder). `local` is the owner's own session, shared on purpose
by the desktop, voice and terminal. Any other session name needs a key issued once by `POST /v1/kernel/sessions`; only
its SHA-256 is kept. A process of the same user can use `local` or read the files: sessions do not protect against that.

## What is bound to the owning session
| Resource | Rule |
|---|---|
| Browser and record viewer | Owned by the session that opened it until closed or the process ends. Others cannot see, operate, scroll, close, read the last observation or screenshot, or reuse element references |
| Conversations | List, read, select and delete require the owning session and key |
| Tasks | List, read, act and create require the key |
| Memory, proposals, schedules, notifications | Filtered by owner before anything, including the model, looks |

## Corrected in M10
1. A second session could read and operate the first session's viewer (M9.1 defect 3).
2. `GET`/`DELETE` of a conversation checked no session at all.

## Verified by (deterministic, real daemon)
`tests/mnemosyne`: intruder with its own valid key against viewer, browser, conversations, memory; missing, wrong and
unclaimed keys. `web.rs`: an application that dies is released. `sessions.rs`: claim and key survive a restart.

## Deliberately owner-wide, not per session
Actions list and approval (the approval window is the owner's), grants, mail and workspace status, and `cancel`
(stopping is always allowed). The workspace revoke applies to everyone. One browser and one viewer exist per service, so a
second session waits while the first holds one; a scheduled check retries in five minutes.
