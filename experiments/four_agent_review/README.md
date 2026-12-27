# Four-agent local review pilot

An isolated, manually invoked Python pilot for independently authored practice prompts and authorized non-confidential work. It does not modify OpenClaw, n8n, Docker, or the database. It does not solve or submit tasks. Do not use this with assessment questions, confidential customer material, or third-party platform tasks that prohibit assistance. For Outlier, independently complete assessments and paid tasks unless the administrator explicitly requires the specific assistance. The CLI confirmation is a human attestation, not an automated content classifier.

## Workflow

One specification reviewer -> coordinator revision -> implementation reviewer -> coordinator revision -> verification reviewer -> coordinator revision -> human review. Seven sequential calls (including a final read-only specification audit), with at most one extra call for invalid JSON or an invalid open_questions field; no tool access or automated submissions. Every stage is included in the JSON report; each model call is recorded with stage and elapsed time. A failed run saves an incomplete diagnostic report containing captured responses when a call was attempted. The final prompt receives a read-only model audit. Prior questions are carried forward in an immutable ledger. Every question remains represented in the report; omitted questions are automatically marked open/not audited; claimed resolutions require exact source evidence from the final prompt. If the evidence is invalid, the report is retained, the claimed status and quote are recorded, and the issue is reopened; the final verdict becomes revise. Structurally malformed responses still stop the run. One shared JSON/question-schema retry is allowed per run; repeated invalid responses stop the run and retain a diagnostic report. Human review is always required; a quote is not proof of semantic correctness. This is not a certification of any external benchmark.

## Windows smoke test

From the repository root, with LM Studio server already started and a model loaded:
 
```powershell
cd experiments/four_agent_review
python --version
python -m unittest -v
python review.py --list-models
```

Use the exact identifier printed by the last command. For the first test use one loaded model for all four roles, avoiding VRAM pressure. For example, if the list includes the previously known Qwen ID:

```powershell
$m = "qwen/qwen3-14b"
python review.py --input fixture.txt --output "$env:TEMP/kynly-review-smoke.json" --reviewers $m $m $m --coordinator $m --independent-content
```

Use a new timestamped output path if the file already exists. Review the JSON locally; do not commit its contents. A successful smoke test demonstrates role handoff, not model diversity or review quality. If LM Studio requires an API token, set LM_API_TOKEN locally without sharing it. Requests go only to 127.0.0.1:1234; redirects and proxy routing are disabled.

## Next steps

1. Confirm actual model IDs, context lengths, and usable VRAM on the Windows host. Test one model and the sample fixture.
2. Select three different local reviewer models and a coordinator from the installed inventory. Candidate families: Qwen3, Gemma 3, DeepSeek reasoning variants. Use measured quality and latency rather than presumed recency. On the 24 GB GPU, verify model loading/eviction behavior before multi-model runs; sequential requests do not by themselves guarantee one resident model. Do not attempt multi-model execution until residency is controlled.
3. Compare original and revised prompts against a small, independently authored set of fixtures and human-scored rubrics. Record malformed output, latency, and unresolved issues.
4. Validate the new final re-review and add persistent run state, then integrate with existing Kynly queue/n8n only after the manual baseline passes. Keep OpenClaw tool permissions unchanged.
5. Add optional paid provider adapters later, with explicit cost caps and permission for the data. No outbound paid API calls in this pilot.

Official local API documentation: https://lmstudio.ai/docs/developer/openai-compat


## Exclusive managed-model experiment

The opt-in `--managed-models` flag runs the local Windows `lms` CLI from Python.
It requires an empty LM Studio memory at entry and exact installed model keys
from `lms ls --llm --json`. Pause OpenClaw/n8n or other inference clients before
the experiment; do not run while another job may launch a model. The pilot
refuses pre-existing models and never unloads them. A local exclusive lock
prevents concurrent managed pilot processes, not other independent clients.

Each selected model is loaded under a random pilot-owned identifier, with full
GPU offload, 16384 context, one parallel prediction and a 600-second idle TTL.
Only that identifier can be unloaded, and only when reported idle. Consecutive
calls reuse the same loaded model. Both initial load and later switches are
checked using `lms ps --json`; missing or unexpected model identities stop the
run. Cleanup is attempted on exit and failures are diagnostic, not permission to
unload other models. The manager does not restore models that were manually
unloaded before the run. If the process is forcibly killed, inspect the owned
identifier and lock before removing anything. TTL is a fallback, not a guarantee
of cleanup.

After pausing other clients and manually freeing memory, invoke:

```powershell
$output = "$env:TEMP/kynly-review-managed-$(Get-Date -Format yyyyMMdd-HHmmss).json"
python review.py --input fixture.txt --output $output --reviewers google/gemma-3-27b deepseek-coder-33b-instruct unsloth/deepseek-r1-distill-qwen-32b --coordinator qwen/qwen3-14b --managed-models --independent-content
```

The report includes model load/unload timing. The manager has mocked tests, not
live Windows CLI validation. Full-offload estimates are not actual VRAM usage or
a guarantee that a model will load; LM Studio resource guardrails remain in force.

Managed mode requests role-specific JSON schemas through LM Studio structured output. A single fenced JSON object is also accepted; arbitrary prose is not. Invalid model text is retained up to 12,000 characters for diagnosis and shares the existing one-retry budget. Model/backend capability and real inference results remain to be verified.

## Live Windows multi-model checkpoint

User-reported test at commit 746509d: 21 unit tests passed; 7 calls across four
models completed in 213.052 seconds, including 82.109 seconds of model lifecycle
events. All 7 loads/unloads succeeded and LM Studio was empty at exit. All 11
ledger questions were addressed in the final audit; the auditor returned revise.
Eight claimed resolutions were rejected because their otherwise exact quotes
were wrapped in quotation delimiters. The follow-up permits one matching outer
quotation pair when the inner text is an exact substring, not paraphrases or
ellipses. Replaying the captured responses verifies this fix; semantic
resolution, scope preservation and live retesting remain human-reviewed.

## Reusable team profile (version 1)

`profiles/local-review.json` captures the previously validated four-model
selection, ordered reviewer roles and criteria, coordinator model and bounded
inference parameters. It is local trusted operator configuration, not model
generated. The managed-mode flag remains an explicit command-line decision;
configuration cannot grant tool permissions, change network destinations, or
automatically authorize GPU access. The final audit still reuses reviewer 1.

From the experiment directory, validate without contacting LM Studio:

```powershell
python -m unittest -v
python review.py --team profiles/local-review.json --validate-team
```

When other inference clients are paused and memory is empty, run the same
independent fixture using only the profile:

```powershell
$output = "$env:TEMP/kynly-profile-$(Get-Date -Format yyyyMMdd-HHmmss).json"
python review.py --team profiles/local-review.json --input fixture.txt --output $output --managed-models --independent-content
```

The output contains a snapshot of the selected profile. Direct model flags
remain supported, but cannot be combined with a profile. Profile validation
does not establish model availability or actual inference quality.

### Next: bounded host job admission

The existing `scripts/job_queue.py`, `scripts/queue_api.py`, and
`scripts/background_host.py` already implement persistent named-task admission,
idempotency, an authenticated local API, and a sequential worker. Its current
execution backend is the bounded Docker runner. The review pilot needs a
separate explicitly allowlisted Windows-host inference task behind the same
queue, with fixed profile and approved input/artifact paths, exclusive GPU
admission, cancellation/timeout cleanup, crash reconciliation, and a local
review gate. Do not mount the Docker socket or broaden existing OpenClaw agent
tool permissions to implement this. An API/n8n submission must not supply a
shell command or arbitrary model/profile path. Start with the bundled fixture;
private or user-generated input admission is a later separately bounded change.
No job-queue or production configuration changes are included in this profile
checkpoint.

## Skill-based review profile (version 2)

The pilot now includes five trusted operator-authored Markdown skill files in
`skills/<id>/SKILL.md`, plus a versioned public-reference rubric in `rubrics/`.
The format deliberately uses simple three-field frontmatter (name, version,
description), then a Markdown body. Version 2 profiles reference the exact
skill and rubric versions. The loader rejects missing, reordered, unknown,
mismatched or oversized assets and prevents resolved paths outside the trusted
library. It composes the foundation in a deterministic order, recording
SHA-256 file digests in the report. A digest records actual content, not a
signature or proof of trust. Operators must review changes before use.
All four agent roles receive this common foundation; stage-specific schemas,
tool restrictions, and code-enforced resource and validation rules are not
changed. No skills grant permissions or execute commands.

The public-reference rubric is derived from publicly documented Terminal-Bench
guidelines, not any private or project-specific Frontier Terminal Bench rubric.
Independent practice and explicitly authorized non-confidential content only.

The version 1 `profiles/local-review.json` is unchanged for comparison.
Validate the new profile without loading models:

```powershell
python -m unittest -v
python review.py --team profiles/local-review-skills.json --validate-team
```

Then, during an exclusive LM Studio session with memory empty:

```powershell
$output = "$env:TEMP/kynly-skills-$(Get-Date -Format yyyyMMdd-HHmmss).json"
python review.py --team profiles/local-review-skills.json --input fixture.txt --output $output --managed-models --independent-content
```

The report includes a snapshot of the profile and asset manifest. Compare
quality and scope preservation against the previous baseline. The five
foundations do not establish project-specific compliance or proven model
quality. Reviewer-specific and coordinator-specific skills are subsequent
phases. No changes are made to OpenClaw or the production queue.

## Specification specialization (version 3)

The version 3 profile `profiles/local-review-specialized.json` adds
requirements-analysis and difficulty-assessment to the specification reviewer
and its read-only final audit only. The role map is explicitly validated,
and the report records each role-specific asset's version, role and digest in
a separate specialization manifest. Version 1 and 2 profiles remain usable.
The question ledger avoids exact duplicates, including exact repeats prefixed
with their existing question ID. Models are asked to use prior IDs in prose;
paraphrased or differently worded concerns are deliberately retained rather
than silently merged. The full model output remains in the call trace.

Validate and compare against the same independent fixture:

```powershell
python -m unittest -v
python review.py --team profiles/local-review-specialized.json --validate-team
$output = "$env:TEMP/kynly-specialized-$(Get-Date -Format yyyyMMdd-HHmmss).json"
python review.py --team profiles/local-review-specialized.json --input fixture.txt --output $output --managed-models --independent-content
```

Run managed inference only with exclusive LM Studio access and no models
already loaded. The report is advisory; it proves neither difficulty tier
nor compliance with any private benchmark. No production integration.

## Full reviewer specialization (version 4)

The profile `profiles/local-review-reviewers.json` adds technical-feasibility
and environment-analysis for the implementation reviewer and acceptance-criteria,
test-analysis and verification-integrity for the verification reviewer.
All three reviewers now load their own approved role-specific skills, while
the coordinator receives the common foundation only. The final audit still
uses the specification reviewer. Versions 1–3 remain usable.
A bare existing question ID is treated as a reference, not a new question;
the raw response is preserved. Paraphrases are retained deliberately.

Validate with `python -m unittest -v` and
`python review.py --team profiles/local-review-reviewers.json --validate-team`.
Compare the same independent fixture using the managed-model command above,
with the new profile. The coordinator skills and broader independent
evaluation fixtures remain future work. No production integration.

## Complete skill profile (version 5)

The profile `profiles/local-review-full.json` loads all 15 skills (five
shared foundations, seven reviewer specializations, three coordinator
specializations) plus the public-reference rubric. Coordinator skills
cover reconciliation, revision, and issue lifecycle management. They are
injected only during the three coordinator calls. Final audit remains
read-only and human approval remains required. Exact repeats with a
recognized bracketed ID suffix are deduplicated; altered wording and
unknown references remain available for inspection. Prior profiles remain usable.

For the next independent test, validate the profile and run
`fixtures/authorized-revision.txt` instead of the ambiguous baseline.
It includes an explicit author-approved CSV contract and one conflicting
draft reference to JSON. A desirable outcome corrects the draft to CSV
while preserving the full contract and prohibition against implementation.
The audit should identify any unresolved issues honestly; a pass alone
does not establish correctness. Review the actual revised text manually.
The fixture is independently authored and does not use any private benchmark
content. No execution of the task, production integration, or interactive
author response cycle is included in this checkpoint.

## Human clarification cycle

For a completed advisory report with unresolved questions, generate a local
JSON answer form (no network or model calls):

```powershell
$answers = "$env:TEMP/kynly-answers-$(Get-Date -Format yyyyMMdd-HHmmss).json"
python clarify.py --report $output --output $answers
notepad $answers
```

Edit only each answer string; leave unknown answers blank. Save before
resuming. JSON syntax must remain valid. The form is bound to the exact
source report bytes with SHA-256 (integrity reference, not authentication).
Unresolved final-audit-only questions are assigned stable IDs too.

```powershell
$next = "$env:TEMP/kynly-resume-$(Get-Date -Format yyyyMMdd-HHmmss).json"
python review.py --team profiles/local-review-full.json --resume-report $output --answers $answers --output $next --managed-models --independent-content
```

Resumption requires at least one nonempty answer and an unchanged source
report. It starts a fresh review from the original plus explicitly provided
author answers, not an unapproved model revision. All prior question IDs
are retained and re-audited, even previously resolved ones. New findings
can still appear; an answer is not automatic closure. The new report
records the source report digest and author answers. Keep both reports.
At most 64 prior ledger entries and 1000 characters per answer are allowed;
the original plus clarifications remains subject to the 12000-character
input limit. For a larger or conflicting scope change, prepare a new
human-reviewed input. Repeated cycles are manual, not autonomous.
A revise verdict with no open questions is flagged for inspection, not
automatically converted to pass. Output is always advisory.

## Grouped clarifications and bounded final audit

For a completed independent practice report, the optional grouped form uses
one local coordinator inference with exclusive LM Studio access to propose
a partition of open questions into decisions:

```powershell
$answers = "$PWD/reports/grouped-$(Get-Date -Format yyyyMMdd-HHmmss).json"
python clarify.py --report $prior --output $answers --grouped-team profiles/local-review-full.json --independent-content
notepad $answers
```

Each group displays its proposed question and all original member IDs and text.
Inspect the members before answering; one answer can address several questions.
If a group combines unrelated decisions, leave it blank or use the original
ungrouped command instead. Grouping is not a resolution: all original questions
remain in the ledger, and partition coverage is validated (no missing,
duplicate or unknown IDs). The generated grouped form remains bound to
the source report. The normal resume command accepts either form version.
A model's proposed grouping may be imperfect and requires human inspection.
An invalid partition fails without creating a form; ungrouped mode remains
available.

Final auditing uses batches of at most eight ledger IDs, retaining the
exact-source validation and marking omitted IDs open. The auditor receives
numbered candidate lines and returns a contiguous selection of 1–8 line
numbers plus its reason for each resolved ID. Python extracts the actual
verbatim text rather than trusting the model to transcribe it. Empty, invalid,
noncontiguous, or overlong selections cannot close an issue. Open IDs use
an empty selection. Older literal-quote responses remain subject to the same
strict substring check. An exact excerpt establishes provenance, not semantic
correctness; the audit and independent votes still need human inspection.
It may require
more inference calls but the managed client reuses the loaded audit model.
When the first audit sweep omits IDs, a bounded recovery sweep requests only
those missing IDs, at most two per call and four additional calls per review
round. Previously recorded findings and verdicts are retained; recovery does
not override them. Any IDs still missing remain open and prevent approval.
The report lists initially omitted IDs, attempted recovery IDs, recovery
batch count, and remaining omissions separately.
Structured audit responses are constrained to the IDs in the current
batch. Runtime validation independently rejects foreign IDs and every
claim for a duplicated ID within a batch, without abandoning other valid
audit entries. The original response remains in the call trace, and
`rejected_resolutions` identifies each rejected ID and stage. Missing IDs
are eligible for bounded recovery; any rejection still blocks readiness
and requires human inspection even if subsequent evidence is valid.
A new independent practice fixture, `fixtures/ambiguous-log-summary.txt`,
exercises a different task with three deliberately unresolved decisions.
Local reports are excluded from Git in this directory.

## Bounded same-candidate consensus (optional)

Use `--consensus-rounds 1` to request three separate read-only final votes
after the existing revision and audit workflow. Each receives the exact same
original and final candidate, without seeing other votes. The candidate is
fingerprinted with SHA-256 and each vote names its role, model and digest.
Four distinct model IDs are required. Unanimity alone is not sufficient:
the final audit must also pass without unresolved questions or integrity
warnings. The result always requires human review and does not certify
benchmark compliance or execute the task.

```powershell
$output = "$PWD/reports/consensus-$(Get-Date -Format yyyyMMdd-HHmmss).json"
python review.py --team profiles/local-review-full.json --input fixtures/ready-log-summary.txt --output $output --managed-models --independent-content --consensus-rounds 1
```

Use `--consensus-rounds 2` or `3` to allow more bounded revision rounds
only when no author decisions or audit integrity errors remain. Later rounds
preserve the original, start from the preceding candidate, retain the question
ledger, and pass remaining material audit/vote feedback to the first coordinator.
The cycle stops on audited unanimity, clarification, audit integrity warnings,
round limit, a repeated candidate after a retry, or the feedback budget.
A stop for missing/invalid audit evidence requires manual inspection rather
than automatic approval. A new question discovered during the final vote
is included in the next clarification form, even if the prior audit passed.
Prior CLI behavior is unchanged when the flag is omitted.

The report records the final independent votes and round summaries in
`consensus` and `review_cycle`; the final audit is reported separately.
Review both. The bundled ready-log fixture is independently authored:
expect no material ambiguity, but inspect any contrary findings manually.
## Local queue pilot

See [the local prompt review queue guide](../../docs/prompt-review-queue.md)
for explicit local submission, queued host execution, stage progress,
advisory receipts and conservative recovery. This does not enable remote
or autonomous execution, and checkpoint replay is not yet implemented.
