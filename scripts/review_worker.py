"""Explicitly authorized, fixed-profile prompt review on the Windows host."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from run_job import monitor, now, save_json, stop_process

TASK = "prompt-review"
MAX_INPUT = 12000
PROFILE = "profiles/local-review-full.json"


def verify_idle():
    """Read-only check; never unload a model or remove a session lock."""
    lock = Path(tempfile.gettempdir()) / "kynly-review-model.lock"
    if lock.exists():
        return {"exit_code": 1, "output": "Managed review session lock exists; inspect manually."}
    try:
        result = subprocess.run(["lms", "ps", "--json"], capture_output=True,
                                text=True, encoding="utf-8", timeout=30)
        if result.returncode == 0 and json.loads(result.stdout) == [] and not lock.exists():
            return {"exit_code": 0, "output": "LM Studio reports no loaded models."}
        return {"exit_code": 1, "output": "LM Studio empty state not confirmed."}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {"exit_code": 1, "output": "Unable to verify LM Studio idle state."}


def run_review_job(args):
    repo = Path(__file__).resolve().parents[1]
    pilot = repo / "experiments" / "four_agent_review"
    directory = Path(args.data_dir).resolve() / args.job_id
    directory.mkdir(parents=True)
    prompt = args.review_input
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_INPUT:
        raise ValueError("Invalid queued review input")
    input_path = directory / "input.txt"
    input_path.write_text(prompt, encoding="utf-8", newline="")
    report_path = directory / "review.json"
    progress_path = directory / "progress.json"
    result = {"job_id": args.job_id, "task": TASK, "status": "running",
              "started_at": now(), "timeout_seconds": args.timeout,
              "report": str(report_path), "progress": str(progress_path),
              "log": str(directory / "output.log")}
    save_json(directory / "result.json", result)
    command = [sys.executable, str(pilot / "review.py"),
               "--input", str(input_path), "--output", str(report_path),
               "--progress-file", str(progress_path), "--team", str(pilot / PROFILE),
               "--managed-models", "--independent-content", "--consensus-rounds", "1"]
    process = None
    child_exited = False
    try:
        with (directory / "output.log").open("wb") as log:
            process = subprocess.Popen(command, cwd=pilot, stdin=subprocess.DEVNULL,
                                       stdout=log, stderr=subprocess.STDOUT)
            result["child_pid"] = process.pid
            save_json(directory / "result.json", result)
            status, code = monitor(process, args.timeout, directory / "cancel.request")
            child_exited = status in ("passed", "failed")
            result.update(status=status, exit_code=code)
        if result["status"] == "passed":
            # A successful process exit means an advisory report, NOT approval.
            try:
                report = json.loads(report_path.read_text(encoding="utf-8"))
                if report.get("status") != "human_review_required" or not isinstance(report.get("consensus"), dict):
                    raise ValueError("Expected completed advisory report")
                result["review_status"] = report["consensus"].get("status")
                result["ready_for_human_review"] = report["consensus"].get("ready_for_human_review") is True
            except (OSError, ValueError, AttributeError):
                result.update(status="failed", exit_code=1, error="Missing or invalid advisory report")
    except KeyboardInterrupt:
        result.update(status="interrupted", exit_code=130)
    except Exception as error:
        result.update(status="failed", exit_code=1, error=str(error))
    finally:
        # After a forced stop a CLI grandchild might remain alive or own a model.
        # Do not claim cleanup based only on an instantaneous empty snapshot.
        stop_process(process)
        if child_exited:
            result["cleanup"] = verify_idle()
        elif process is None:
            result["cleanup"] = {"exit_code": 0, "output": "No review child was started."}
        else:
            result["cleanup"] = {"exit_code": 1, "output": "Forced stop; manual review recovery required."}
        result["finished_at"] = now()
        save_json(directory / "result.json", result)
    return result["exit_code"]
