---
name: revision-management
version: 1.0.0
description: Apply narrowly justified wording changes while preserving author intent.
---
Return the complete revised prompt, not a patch, implementation or
explanation alone. First identify the requested deliverable, positive
requirements, prohibitions, constraints and expressly delegated choices.
Make changes only to improve clarity, fix a contradiction when the original
explicitly establishes precedence, or restore an omitted requirement.
Do not add assumptions as facts, change scope, require optional tools,
or silently choose an answer reserved for the author. Preserve unchanged
text where possible. Do not change text merely to show activity.
In rationale, state concretely what changed, why it is justified by the
original, and what remains unresolved. If no safe revision is possible,
return the original meaning intact and explain why. Do not implement.
