# M8.5: names, aliases and coverage

`app/docketd/src/kernel/alias.rs`. Each alias keeps its label, where it came from, and why it was refused if it was.

- Names come from the portal title, the portal address, the words you used, and "also known as / short name / code name" statements in a source that already names the project.
- A label that also fits another project is refused. Shared words never merge projects.
- Files match by name, by a "Project:" line, or by mention (workspace report only). Documents and mail are searched under every usable name, inside the same authorised sources as before.
- A check now says which kinds of source held nothing, and lists the names searched.

Not done: no embedding or FTS5 candidate search was added. Lexical stated aliases covered the observed failure, and recall and false associations have not been measured at scale.
