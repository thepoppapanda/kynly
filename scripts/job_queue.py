"""Persistent Kynly queue storage. Stores jobs and drains them through the bounded Docker runner."""
import argparse
from contextlib import contextmanager
import json
import math
import threading
from pathlib import Path
import sqlite3
import sys
import uuid

from run_job import TASKS, TERMINAL, now, run_job, workspace_lock, cleanup_container, save_json
from review_worker import TASK as REVIEW_TASK, MAX_INPUT, run_review_job, verify_idle


@contextmanager
def database(data_dir):
    root = Path(data_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(root / 'queue.sqlite3', timeout=15)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute('''CREATE TABLE IF NOT EXISTS jobs (
            sequence INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL UNIQUE,
            request_key TEXT NOT NULL UNIQUE,
            task TEXT NOT NULL,
            timeout_seconds REAL NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('queued', 'cancelled')),
            created_at TEXT NOT NULL,
            finished_at TEXT
        )''')
        connection.commit()
        # Migrate checkpoint-1 tables transactionally, preserving IDs and order.
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            columns = {row['name'] for row in connection.execute('PRAGMA table_info(jobs)')}
            if 'exit_code' not in columns:
                connection.execute('ALTER TABLE jobs RENAME TO jobs_v1')
                connection.execute("""CREATE TABLE jobs (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL UNIQUE, request_key TEXT NOT NULL UNIQUE,
                    task TEXT NOT NULL, timeout_seconds REAL NOT NULL,
                    status TEXT NOT NULL CHECK(status IN
                    ('queued','running','passed','failed','timed_out','cancelled','interrupted')),
                    created_at TEXT NOT NULL, finished_at TEXT,
                    started_at TEXT, exit_code INTEGER, result_path TEXT
                )""")
                connection.execute("""INSERT INTO jobs
                    (sequence,job_id,request_key,task,timeout_seconds,status,created_at,finished_at)
                    SELECT sequence,job_id,request_key,task,timeout_seconds,status,created_at,finished_at FROM jobs_v1""")
                connection.execute('DROP TABLE jobs_v1')
            connection.execute('''CREATE TABLE IF NOT EXISTS review_inputs (
                job_id TEXT PRIMARY KEY, prompt TEXT NOT NULL)''')
        yield connection
    finally:
        connection.close()


def submit(data_dir, task, timeout, request_key):
    if task not in TASKS:
        raise ValueError('Unknown task')
    return _submit(data_dir, task, timeout, request_key)


def submit_review(data_dir, prompt, timeout, request_key, *, independent_content=False):
    if independent_content is not True:
        raise ValueError('Explicit independent-content confirmation required')
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_INPUT:
        raise ValueError('Prompt must be 1 to 12000 characters')
    return _submit(data_dir, REVIEW_TASK, timeout, request_key, prompt)


def _submit(data_dir, task, timeout, request_key, prompt=None):
    if not 0 < timeout <= 3600:
        raise ValueError('Timeout must be greater than 0 and at most 3600')
    if not request_key or len(request_key) > 200:
        raise ValueError('Request key must contain 1 to 200 characters')
    with database(data_dir) as db:
        # Serialize the lookup and insert across independent submitting processes.
        with db:
            db.execute('BEGIN IMMEDIATE')
            existing = db.execute('SELECT * FROM jobs WHERE request_key=?', (request_key,)).fetchone()
            if existing:
                if existing['task'] != task or existing['timeout_seconds'] != timeout:
                    raise ValueError('Request key already belongs to different job parameters')
                if prompt is not None:
                    saved = db.execute('SELECT prompt FROM review_inputs WHERE job_id=?', (existing['job_id'],)).fetchone()
                    if saved is None or saved['prompt'] != prompt:
                        raise ValueError('Request key already belongs to different review input')
                return dict(existing)
            job_id = 'job-' + uuid.uuid4().hex
            db.execute('''INSERT INTO jobs
                (job_id, request_key, task, timeout_seconds, status, created_at)
                VALUES (?, ?, ?, ?, 'queued', ?)''', (job_id, request_key, task, timeout, now()))
            if prompt is not None:
                db.execute('INSERT INTO review_inputs(job_id,prompt) VALUES (?,?)', (job_id,prompt))
            return dict(db.execute('SELECT * FROM jobs WHERE job_id=?', (job_id,)).fetchone())


def inspect(data_dir, job_id=None, limit=50):
    with database(data_dir) as db:
        if job_id:
            row = db.execute('SELECT * FROM jobs WHERE job_id=?', (job_id,)).fetchone()
            if row is None:
                raise ValueError('Job not found')
            return dict(row)
        return [dict(row) for row in db.execute('SELECT * FROM jobs ORDER BY sequence DESC LIMIT ?', (limit,))]


def review_progress(data_dir, job_id):
    job = inspect(data_dir, job_id)
    if job['task'] != REVIEW_TASK:
        raise ValueError('Not a local review job')
    suffix = job_id.removeprefix('job-')
    if not job_id.startswith('job-') or len(suffix) != 32 or any(c not in '0123456789abcdef' for c in suffix):
        raise ValueError('Invalid stored job ID')
    directory = Path(data_dir).expanduser().resolve() / 'runs' / job_id
    result = {'job_id': job_id, 'queue_status': job['status'], 'calls': []}
    progress = directory / 'progress.json'
    if progress.exists():
        result['calls'] = json.loads(progress.read_text(encoding='utf-8'))['calls']
    receipt = directory / 'result.json'
    if receipt.exists():
        saved = json.loads(receipt.read_text(encoding='utf-8'))
        result.update({k: saved.get(k) for k in ('status','review_status','ready_for_human_review','report','cleanup')})
    return result


def cancel(data_dir, job_id):
    with database(data_dir) as db:
        with db:
            row = db.execute('SELECT * FROM jobs WHERE job_id=?', (job_id,)).fetchone()
            if row is None:
                raise ValueError('Job not found')
            if row['status'] == 'running':
                raise ValueError('Active cancellation: use run_job.py cancel with the runs directory')
            db.execute("UPDATE jobs SET status='cancelled', finished_at=? WHERE job_id=? AND status='queued'", (now(), job_id))
        return dict(db.execute('SELECT * FROM jobs WHERE job_id=?', (job_id,)).fetchone())


def drain(data_dir, execute=run_job, watch=False, poll_seconds=2, stop_event=None,
          *, enable_local_review=False, review_execute=run_review_job):
    if not math.isfinite(poll_seconds) or not 0.1 <= poll_seconds <= 60:
        raise ValueError('Poll interval must be between 0.1 and 60 seconds')
    stop_event = stop_event if stop_event is not None else threading.Event()
    root = Path(data_dir).expanduser().resolve()
    repo = Path(__file__).resolve().parents[1]
    completed = []
    # Fixed checkout lock also prevents workers with different data directories.
    with workspace_lock(repo / '.kynly' / 'queue-worker.lock'):
        while not stop_event.is_set():
            with database(root) as db:
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    if db.execute("SELECT 1 FROM jobs WHERE status='running'").fetchone():
                        raise RuntimeError('Unresolved running job: recovery required; no jobs started')
                    row = db.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY sequence LIMIT 1").fetchone()
                    if row is not None:
                        job = dict(row)
                        review_input = None
                        if job['task'] == REVIEW_TASK:
                            if not enable_local_review:
                                raise RuntimeError('Local prompt review requires an explicitly enabled worker; job remains queued')
                            saved = db.execute('SELECT prompt FROM review_inputs WHERE job_id=?', (job['job_id'],)).fetchone()
                            if saved is None or not saved['prompt'].strip() or len(saved['prompt']) > MAX_INPUT:
                                raise RuntimeError('Missing or invalid review input; job remains queued')
                            review_input = saved['prompt']
                        elif job['task'] not in TASKS:
                            raise RuntimeError('Unknown stored task; job remains queued')
                        result_path = root / 'runs' / job['job_id'] / 'result.json'
                        db.execute("UPDATE jobs SET status='running', started_at=?, result_path=? WHERE job_id=?",
                                   (now(), str(result_path), job['job_id']))
            # Close the transaction before waiting so submissions remain available.
            if row is None:
                if not watch:
                    return completed
                stop_event.wait(poll_seconds)
                continue
            args = argparse.Namespace(task=job['task'], timeout=job['timeout_seconds'],
                                      data_dir=str(root / 'runs'), job_id=job['job_id'])
            # Any unexpected failure leaves a running receipt and stops dispatch.
            # Never guess that a crashed run is safe to retry.
            if job['task'] == REVIEW_TASK:
                args.review_input = review_input
                review_execute(args)
            else:
                execute(args)
            result = json.loads(result_path.read_text(encoding='utf-8'))
            if result.get('job_id') != job['job_id'] or result.get('status') not in TERMINAL:
                raise RuntimeError('Runner returned an invalid completion receipt')
            cleanup = result.get('cleanup', {})
            cleanup_output = cleanup.get('output', '').lower()
            if cleanup.get('exit_code') != 0 and (job['task'] == REVIEW_TASK or 'no such container' not in cleanup_output):
                raise RuntimeError('Runner cleanup unconfirmed; queue stopped for recovery')
            with database(root) as db:
                with db:
                    db.execute("UPDATE jobs SET status=?, exit_code=?, finished_at=? WHERE job_id=? AND status='running'",
                               (result['status'], result['exit_code'], result['finished_at'], job['job_id']))
            if not watch:
                completed.append(job['job_id'])
            if result['status'] == 'interrupted':
                raise KeyboardInterrupt
        return completed


def recover(data_dir, cleanup=cleanup_container, *, confirm_local_review_stopped=False, review_cleanup=verify_idle):
    root = Path(data_dir).expanduser().resolve()
    repo = Path(__file__).resolve().parents[1]
    recovered = []
    with workspace_lock(repo / '.kynly' / 'queue-worker.lock'):
        with workspace_lock(repo / '.kynly' / 'worker-sandbox.lock'):
            with database(root) as db:
                jobs = [dict(row) for row in db.execute("SELECT * FROM jobs WHERE status='running' ORDER BY sequence")]
            for job in jobs:
                job_id = job['job_id']
                suffix = job_id.removeprefix('job-')
                if not job_id.startswith('job-') or len(suffix) != 32 or any(c not in '0123456789abcdef' for c in suffix):
                    raise RuntimeError('Invalid stored job ID; recovery stopped')
                directory = root / 'runs' / job_id
                directory.mkdir(parents=True, exist_ok=True)
                # Recompute paths and names; never execute stored command text.
                result_path = directory / 'result.json'
                receipt = None
                receipt_error = None
                try:
                    candidate = json.loads(result_path.read_text(encoding='utf-8'))
                    if (isinstance(candidate, dict) and candidate.get('job_id') == job_id
                            and candidate.get('status') in TERMINAL
                            and type(candidate.get('exit_code')) is int
                            and isinstance(candidate.get('finished_at'), str)):
                        receipt = candidate
                    else:
                        receipt_error = 'No valid terminal receipt'
                except (OSError, ValueError) as error:
                    receipt_error = str(error)
                if job['task'] == REVIEW_TASK:
                    if not confirm_local_review_stopped:
                        raise RuntimeError('Confirm the review process and its CLI children have stopped before local recovery')
                    cleanup_result = review_cleanup()
                else:
                    cleanup_result = cleanup('kynly-' + job_id)
                if (cleanup_result.get('exit_code') != 0
                        and (job['task'] == REVIEW_TASK or 'no such container' not in cleanup_result.get('output', '').lower())):
                    raise RuntimeError('Recovery cleanup unconfirmed for ' + job_id + '; job remains running')
                outcome = {
                    'job_id': job_id,
                    'status': receipt['status'] if receipt else 'interrupted',
                    'exit_code': receipt['exit_code'] if receipt else 130,
                    'finished_at': receipt['finished_at'] if receipt else now(),
                    'recovered_at': now(), 'cleanup': cleanup_result,
                    'source': 'terminal_receipt' if receipt else 'interrupted_without_terminal_receipt',
                    'receipt_error': receipt_error,
                }
                # Persist recovery evidence before committing the queue state.
                # Original result/log files are retained unchanged.
                save_json(directory / 'recovery.json', outcome)
                with database(root) as db:
                    with db:
                        db.execute("UPDATE jobs SET status=?,exit_code=?,finished_at=? WHERE job_id=? AND status='running'",
                                   (outcome['status'],outcome['exit_code'],outcome['finished_at'],job_id))
                recovered.append(outcome)
    return recovered


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', required=True)
    commands = parser.add_subparsers(dest='operation', required=True)
    add = commands.add_parser('submit')
    add.add_argument('task', choices=TASKS)
    add.add_argument('--timeout', type=float, default=30)
    add.add_argument('--request-key', required=True)
    review = commands.add_parser('submit-review')
    review.add_argument('--input', type=Path, required=True)
    review.add_argument('--timeout', type=float, default=900)
    review.add_argument('--request-key', required=True)
    review.add_argument('--independent-content', action='store_true')
    work = commands.add_parser('work')
    work.add_argument('--watch', action='store_true')
    work.add_argument('--poll-seconds', type=float, default=2)
    work.add_argument('--enable-local-review', action='store_true')
    recovery = commands.add_parser('recover')
    recovery.add_argument('--confirm-local-review-stopped', action='store_true')
    listing = commands.add_parser('list')
    listing.add_argument('--limit', type=int, default=50)
    for command in ('show', 'cancel', 'review-progress'):
        commands.add_parser(command).add_argument('job_id')
    args = parser.parse_args()
    try:
        if args.operation == 'recover':
            result = {'recovered': recover(args.data_dir, confirm_local_review_stopped=args.confirm_local_review_stopped)}
        elif args.operation == 'work':
            if args.watch:
                print('Watching queue; Ctrl+C to stop. Poll interval: ' + str(args.poll_seconds), flush=True)
            result = {'completed': drain(args.data_dir, watch=args.watch, poll_seconds=args.poll_seconds,
                                         enable_local_review=args.enable_local_review)}
        elif args.operation == 'submit':
            result = submit(args.data_dir, args.task, args.timeout, args.request_key)
        elif args.operation == 'submit-review':
            if not args.independent_content:
                raise ValueError('Explicit independent-content confirmation required')
            with args.input.open('rb') as source:
                raw = source.read(MAX_INPUT * 4 + 4)
            if len(raw) > MAX_INPUT * 4 + 3:
                raise ValueError('Review input exceeds byte limit')
            result = submit_review(args.data_dir, raw.decode('utf-8-sig'), args.timeout,
                                   args.request_key, independent_content=True)
        elif args.operation == 'cancel':
            result = cancel(args.data_dir, args.job_id)
        elif args.operation == 'show':
            result = inspect(args.data_dir, args.job_id)
        elif args.operation == 'review-progress':
            result = review_progress(args.data_dir, args.job_id)
        else:
            if not 1 <= args.limit <= 1000:
                raise ValueError('Limit must be between 1 and 1000')
            result = inspect(args.data_dir, limit=args.limit)
        print(json.dumps(result, indent=2))
        return 0
    except KeyboardInterrupt:
        print('Worker stopped.', flush=True)
        return 130
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
        print('Error: ' + str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

