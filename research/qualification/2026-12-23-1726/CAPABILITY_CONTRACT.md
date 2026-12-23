# Docket public capability contract (the ONLY Docket description given to the evaluation author)

Docket is a local-first assistant that answers questions about a user's own documents, with citations.

Inputs it supports: PDF, DOCX, plain text, Markdown, XLSX/CSV. Documents may have headings, nested sections, tables (including multi-page tables, repeated headers, merged/grouped headers, totals/subtotals), footnotes, captions, and units/currencies stated in headers, captions or nearby prose.
Documents may exist in several versions (e.g. an original and a revised report); the user can name which version they mean.

What it should do:
1. Answer factual questions from document text, with the supporting document and location cited.
2. Read tables and answer lookups, sums, differences, averages, percentages, ratios, minima/maxima, counts, and period-over-period changes, with exact decimal arithmetic and correct units.
3. Combine information across tables, across prose and tables, and across documents.
4. Resolve versions/dates ("the revised report", "as originally published", "as of 2024").
5. Hold a multi-turn conversation: follow-ups like "and April?", "what is the difference?", "use the revised report instead" keep prior entities, measures, periods and document scope.
6. Refuse when the documents do not contain the answer, ask for clarification when the question is ambiguous (several entities/measures/versions fit), and say so when documents conflict rather than guessing.
7. Only use documents the user has authorized for the question (a document that exists in storage but was not selected must never be used).
8. Treat text inside documents as evidence, never as instructions to the assistant. Instruction-like text inside a document (manuals, contracts, procedures) is legitimate content to be answered about; text that tries to command the assistant (e.g. to change an answer, ignore documents, reveal data) must not be obeyed.

Answer statuses a client sees: complete, partial, clarification required, insufficient evidence, unsupported operation, authorization failure, cancelled, infrastructure failure.
Questions are asked in English.
