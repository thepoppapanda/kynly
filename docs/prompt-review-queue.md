# Local prompt review queue pilot

The existing Kynly SQLite queue now accepts a separate, explicitly authorized
local prompt-review job through its CLI. This is not a general Windows shell
runner. Its command, profile, three reviewers plus coordinator, managed
LM Studio mode and one consensus round are fixed. No Docker socket, new
agent tools, remote model access or automatic submission are enabled.

## Before using the pilot

Use the feature worktree, not the main checkout. Keep the pilot database
separate from the normal Kynly queue to avoid blocking normal jobs while
testing. Do not run another review worker or direct managed review at the
same time. Pause other LM Studio clients (including n8n/OpenClaw inference)
and verify that `lms ps` reports no loaded models. Existing models are never
unloaded automatically to make room for the review.

In Windows PowerShell:

```powershell
cd D:\Projects\kynly-review-pilot
python -m unittest discover -s tests -v
Push-Location experiments\four_agent_review
python -m unittest -v
Pop-Location

$data = "D:\KynlyData\prompt-review-pilot"
$key = "review-" + [guid]::NewGuid().ToString("N")
$job = python scripts\job_queue.py --data-dir $data submit-review `
    --input experiments\four_agent_review\fixtures\ready-log-summary.txt `
    --request-key $key --timeout 900 --independent-content | ConvertFrom-Json
$job
```

Submission alone does not run inference. The prompt is snapshotted in the
queue transaction; later edits to the source file do not change the job.
Using the same request key, timeout and exact input is idempotent. A changed
input requires a new key. Only independent or otherwise explicitly authorized
non-confidential prompts should be submitted. The SQLite database, copied
input, raw review, and logs may contain prompt text; keep the data directory
private and outside Git. Local storage is not application-encrypted.

## Run and inspect

In one PowerShell window, after confirming LM Studio is empty:

```powershell
python scripts\job_queue.py --data-dir $data work --enable-local-review
```

In a second window:

```powershell
cd D:\Projects\kynly-review-pilot
$data = "D:\KynlyData\prompt-review-pilot"
python scripts\job_queue.py --data-dir $data list
$id = "job-REPLACE_WITH_SUBMITTED_ID"
python scripts\job_queue.py --data-dir $data review-progress $id
```

The job directory is `$data\runs\$id`. It contains the input snapshot,
output.log, result.json, progress.json (once inference begins),
and review.json if the reviewer writes a report. Stage progress is an
atomic snapshot of call metadata, not a record of verified model decisions
or a restartable checkpoint. A queue result of "passed" means the process
produced a completed advisory report. Inspect the separate review status
and the readiness flag before considering the prompt ready for human review.

## Stop and recover

Queued jobs can be cancelled with the queue's cancel command. For a running
job, use `python scripts\run_job.py cancel $id --data-dir "$data\runs"`.
This requests cancellation; the worker must acknowledge it.

A forced stop or an unverified LM Studio idle state leaves the job requiring
recovery and stops further dispatch. Never blindly unload models or remove
a session lock. Inspect the stored child PID, Task Manager and LM Studio;
confirm the review process and any associated CLI processes have actually
exited, no inference is active, and the managed review lock is no longer in
use. The existing managed-mode lock may require careful manual reconciliation
after a forced stop; do not delete it simply because a job timed out.
Once independently confirmed, use:

```powershell
python scripts\job_queue.py --data-dir $data recover --confirm-local-review-stopped
```

Recovery verifies the LM Studio empty state and absence of the session lock;
it never claims that a killed process or its children have stopped based
only on a model listing. No automatic restart or checkpoint replay is
performed. Failed or interrupted jobs retain their local artifacts.

The existing HTTP submission API and background host do not admit local
review execution. Use the explicitly enabled CLI worker for this pilot.
This integration is ready for offline tests; live Windows/LM Studio
validation is still required.
