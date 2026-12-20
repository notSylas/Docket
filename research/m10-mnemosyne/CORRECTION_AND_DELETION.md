# Correction, conflict and forgetting

- A statement disagreeing with a record is offered as "Replace A with B?". The old record becomes superseded.
- What an application shows is compared with memory; a difference is stated and "update it" proposes a replacement.
  Memory is never changed by a page, document or record.
- "That's wrong" / "I'm not sure" marks a record withdrawn or uncertain.

## Forgetting removes
the record and every earlier version it replaced; reminders and notifications made from it; pending proposals naming it;
and every conversation turn that quoted or proposed it, including the words that first stated it.

## It does not remove
source documents and workspace files; the action journal and tasks; scheduled **checks and summaries** not tied to a
record id; the generation ledger or a capture file if one was enabled; replies that used a preference only to word
themselves; backups. A record that contains the same fact as another, saved separately, stays.

## Logical, not physical
Files are unlinked. The filesystem, SSD and any backup may still hold the bytes. No irreversible erasure is claimed. No
SQLite is involved, so `secure_delete`, WAL and FTS shadow tables do not apply to memory.
