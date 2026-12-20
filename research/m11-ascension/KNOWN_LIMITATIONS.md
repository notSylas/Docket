# Known limitations

**M11 is an engineering alpha. It is not production-ready and not recommended for daily use.**

## Understanding (measured, unfixed)

- Held-out 56% of utterances by hand. Corrections, reminders, watches, returning to a record and "write back to …" fail on
  ordinary wording.
- "Is anyone waiting on me for something?" is read as a question about pending approvals.
- "Forget …" matches words only, so it can miss what recall found by meaning.
- Wrong general-knowledge explanations and unfinished calculations.

## Not verified

- Any use by a person; any real microphone or speaker.
- The default model qwen3:14b in this build's integrated journeys.
- Gmail against Google. Encryption with your real keyring. A fresh checkout on another machine.
- The held-out score after the consent fix.

## Design limits

- Programs running as you are inside the trust boundary. The document library is not sealed. Deletion is logical.
- Reminders run only while Docket runs. Replies are not streamed. With talk-over off, speech over a reply is lost unless it
  starts with the wake name or is "stop".
- Finished scheduled jobs are never pruned. No schema migration. Gmail tokens are not kept, so consent is repeated.
- Voice and notification preferences are not enforced. Clippy warnings remain (at least one from earlier work).
