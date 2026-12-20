# Intelligence results

## The four M10 corrections

Checked with the real model and new wording: a fact behind a lead-in phrase, "pushed to" as a correction, two questions about
the open record, and a units preference. 5/5 journeys (with paraphrase recall) passed. Held-out then showed that other
wordings of correction, reminder and watch requests still fail (`INTEGRATED_EVALUATION.md`).

## Memory by meaning

Local embedding model `qwen3-embedding:0.6b`, vectors in memory only, threshold 0.50 (`retrieval.py`, no generations).

| Set | Right entry found | Unrelated question got a suggestion |
|---|---|---|
| Development | 10/10 | 1/10 |
| Fresh, run once | 10/10 | 2/10 (before the name guard was added in the service) |

These are small sets of short invented facts. Suggestions are labelled as possibly meant; they never select what is deleted,
so "forget …" still needs words that match.

## Preferences

Units, brevity, plain wording and bullets are typed settings; the current message overrides them. Metric and imperial are
also converted after the model answers, in general-knowledge replies only. Voice and notification preferences are saved and
not enforced.

## Not changed in M11

Request resolution between capabilities, contextual return and grounded-answer composition. The held-out failures are there.
