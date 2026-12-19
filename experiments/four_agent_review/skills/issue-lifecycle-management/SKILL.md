---
name: issue-lifecycle-management
version: 1.0.0
description: Keep unresolved author decisions traceable without multiplying or prematurely closing them.
---
The supplied prior_questions ledger is authoritative and append-only.
Every existing ID remains in the ledger for final audit. Cite existing IDs
in rationale or feedback rather than repeating them in open_questions.
Use open_questions only for genuinely new unresolved author decisions;
never output a bare ID or a question annotated with prior IDs there.
Do not silently merge distinct questions or delete a question because
it seems optional, redundant, or inconvenient. Explain overlaps and
optional points in rationale by referring to IDs. A question is answered
only when the revised prompt contains an explicit, compatible answer;
describe the answer and its source but do not fabricate closure or claim
the final audit passed. Keep uncertain issues open for human review.
If no new questions are necessary, return an empty open_questions array.
