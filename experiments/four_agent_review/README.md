# Four-agent local review pilot

An isolated, manually invoked Python pilot for independently authored practice prompts and authorized non-confidential work. It does not modify OpenClaw, n8n, Docker, or the database. It does not solve or submit tasks. Do not use this with assessment questions, confidential customer material, or third-party platform tasks that prohibit assistance. For Outlier, independently complete assessments and paid tasks unless the administrator explicitly requires the specific assistance. The CLI confirmation is a human attestation, not an automated content classifier.

## Workflow

One specification reviewer -> coordinator revision -> implementation reviewer -> coordinator revision -> verification reviewer -> coordinator revision -> human review. Seven sequential calls (including a final read-only specification audit), with at most one extra call for an invalid open_questions field; no tool access or automated submissions. Every stage is included in the JSON report; each model call is recorded with stage and elapsed time. A failed run saves an incomplete diagnostic report containing captured responses when a call was attempted. The final prompt receives a read-only model audit. Prior questions are carried forward in an immutable ledger. Every question remains represented in the report; omitted questions are automatically marked open/not audited; claimed resolutions require an exact quote from the final prompt. If the quote is absent, the report is retained, the claimed status and quote are recorded, and the issue is reopened; the final verdict becomes revise. Structurally malformed responses still stop the run. One question-schema retry is allowed per run; repeated invalid responses stop the run and retain a diagnostic report. Human review is always required; a quote is not proof of semantic correctness. This is not a certification of any external benchmark.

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

