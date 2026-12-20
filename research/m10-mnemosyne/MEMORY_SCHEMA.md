# Schema (`<data>/.kernel/records/memory/records/<id>.json`, file 0600 under a 0700 folder)

| Field | Meaning |
|---|---|
| id, owner | stable id; owning session |
| category | episodic, semantic, procedural, preference, prospective |
| subject, attribute, value | typed content; `note` keeps a sentence that fits no shape |
| provenance | user_instruction, user_confirmed_preference, verified_app_state, authorized_document, verified_task_result |
| source {kind,id,version} | the turn, application or document version it came from |
| created_ms, observed_ms | when saved; when stated or seen |
| expires_ms | optional ("until …", "for today") |
| confirmed | always true on disk: proposals are held in service memory only |
| project | optional scope |
| sensitivity | general, project, personal, financial, health, business, read from the words themselves |
| validity | active, superseded, withdrawn, uncertain, disputed |
| supersedes | the record this one replaced |

`settings.json` holds the sessions that switched memory off. Unknown or damaged files are not used. There is no schema
version or migration yet: a later field must be optional.
