# Memory, privacy and deletion

## What is stored, and where

One data folder (`--data`; `~/docket-product` by default, `~/docket-demo` with `--demo`).

| Data | Location | Sealed with `--encrypt` |
|---|---|---|
| Conversations | `.kernel/records/conversations` | yes |
| Saved memory | `.kernel/records/memory` | yes |
| Reminders, watches, notifications | `.kernel/records/schedule` | yes |
| Task results | `.kernel/records/work` | yes |
| Action records and approvals | `.kernel/records/actions` | yes |
| Document library (database, search indexes, vectors, originals Docket copied) | the data folder | **no** |
| Pictures of the test applications, simulated mail outbox, demo workspace | `.kernel/records`, `workspace/` | **no** |
| Daemon log, generation counter, voice log | `.kernel/` | **no** |
| Memory embeddings | memory of the running service only | never written |
| Gmail tokens | memory of the running service only | never written |

Files are mode 0600 in 0700 folders.

## Threat model

| Threat | Without `--encrypt` | With `--encrypt` |
|---|---|---|
| Another user account on this computer | file permissions | file permissions and encryption |
| The disk, or a copy of the data folder, taken away | readable | sealed records unreadable without the keyring; the document library stays readable |
| A program running as you | readable | **not protected**: it can ask the keyring for the key, or read the running service |
| The computer while Docket is running | not protected | not protected |

Encryption is AES-256-GCM from the `ring` library, with a new random nonce per write. The 256-bit key lives in the desktop
keyring (Secret Service) and is fetched by `app/keyring_key.py`. There is no passphrase and no recovery key: **if the
keyring entry is lost, the sealed records cannot be read.** Once a folder is sealed it is refused without the key, or with
a different one.

Full-disk encryption covers what this does not, and is the recommended protection for a lost machine.

## What memory is allowed to do

- Nothing is saved without a preview and your agreement.
- A saved entry is context. It never grants a permission, approves an action or identifies who is asking.
- Meaning-based search (a local embedding model) only suggests entries, marked as possibly related. A capitalised name or a
  known subject in the question must appear in the entry. Similarity never decides identity or access.
- Text from documents, web pages or mail that asks to be remembered or obeyed stays data.
- Each owner's entries are filtered out before anything else, including the model, sees them.

## Forgetting

"Forget …" shows what will be deleted and waits for agreement.

| Deleted | Kept |
|---|---|
| the entry and all earlier versions | documents |
| its embedding | task results |
| reminders and notifications about it, including ones that quote it | records of actions (what was approved and done) |
| lines of replies that list it; other replies that used it are removed whole | conversation lines you typed that did not quote it |

Deletion is **logical**. Files are removed and rewritten, but nothing claims the bytes are unrecoverable from the disk: file
systems, SSDs, snapshots and backups keep old data. Backups made before forgetting still contain the entry.

Removing a document from the library deletes its rows with SQLite `secure_delete` on, rewrites both full-text indexes,
compacts the database and vector tables, and deletes stored bytes nothing else uses. Without the index rewrite a deleted word
was still readable in the database file (checked during M11 and fixed for the second index). The same limits apply.

## Network

The model, embedding model and speech models run on this computer. Services listen on loopback or a Unix socket. The only
outbound route in this product is Gmail, which is off unless you give a client file and choose Connect.

## Backup and recovery

```sh
app/docket.sh stop
tar -czf docket-backup.tar.gz -C ~ docket-product
```

To restore, move the current folder aside, then `tar -xzf docket-backup.tar.gz -C ~` and start. A sealed backup needs the
same keyring key; back up the keyring too if the backup is meant to survive losing this computer. Rehearsed on synthetic data
by `stability.py`: records identical after restore, no readable memory record in the archive.

## Removing everything

Stop Docket, delete the data folder, and, if you used `--encrypt`, delete the key with `/usr/bin/python3
app/keyring_key.py --delete` (this makes every sealed backup unreadable).
