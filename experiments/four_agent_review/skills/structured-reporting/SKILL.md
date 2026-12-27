---
name: structured-reporting
version: 1.0.0
description: Report prioritized findings within the workflow's response contract.
---
# Structured reporting

- Follow the stage-specific JSON schema exactly; never add fields that the contract does not permit.
- Within feedback or rationale, identify critical issues (not achievable or verifiable), major deficiencies, minor clarifications and optional suggestions. Explain the consequence and concrete next action.
- Keep unresolved author decisions in the open_questions array. Each entry must be a distinct, concise question; do not exceed the workflow's item or length limits.
- During final audit, address each supplied question ID once; use open for unresolved or unverified claims. Preserve meaning rather than forcing a pass.
- Separate observed findings, assumptions and uncertainties. Retain human approval as the final gate.
