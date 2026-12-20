# Memory architecture

Memory lives in the trusted Rust kernel. No memory agent, no new database, no new dependency.

```mermaid
flowchart TD
  U[User words] --> R{Recognised by rule?}
  R -- yes --> P[Typed proposal]
  R -- no --> M[Model reads the wording] --> C{Carried by the user's own words?}
  C -- yes --> P
  C -- no --> A[Ask for it plainly]
  P --> V[Preview] --> Y{Owner agrees}
  Y --> S[(One file per record)]
  S --> Q[Owner filter, then keyword and entity match] --> X[At most 5 entries as data]
```

## Why this storage
The kernel already keeps one JSON file per conversation and task with atomic rename. Records reuse that: deletion removes
a file, with no write-ahead log, full-text shadow table or vector index left holding the text. The Python side's SQLite
holds documents and was not extended, so documents and the task journal are not duplicated. Retrieval is word, attribute
synonym and entity matching: **no embeddings**, so a paraphrase sharing no words with a record is found only if the model
names the subject. Typed links between records are `supersedes`, `project` and `memory_id` on a job; there is no graph.

## Categories
episodic, semantic, procedural (a built-in task plus its subject), preference, prospective. Working memory is the existing
conversation context and is not stored separately.
