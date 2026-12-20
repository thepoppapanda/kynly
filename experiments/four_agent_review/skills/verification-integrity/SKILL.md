---
name: verification-integrity
version: 1.0.0
description: Identify false passes, false failures and unsupported verification claims.
---
Review whether verification measures behavior requested by the original
rather than a particular solution. Check for misleading success indicators,
untested prohibitions, dependence on undocumented assumptions, brittle
ordering, hidden requirements and nondeterministic outcomes where relevant.
Distinguish a verifiable result from a model's assertion. Do not claim
execution, observed test outcomes, external benchmark certification or
difficulty metrics without evidence. No tools or code execution.
Consider whether a different valid implementation would pass and an
incorrect implementation could pass. Describe concrete risks in feedback,
referencing existing question IDs; do not invent requirements to address
hypothetical risks. Leave uncertain or unresolved decisions open.
