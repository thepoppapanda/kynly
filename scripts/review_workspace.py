"""Local-only browser workspace for explicitly authorized prompt review jobs."""
import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import sqlite3
import sys

import job_queue as queue

ASSETS = Path(__file__).resolve().parent / "review_workspace"
JOB_PATH = re.compile(r"/api/jobs/(job-[0-9a-f]{32})(/cancel)?")
FIELDS = ("job_id", "status", "created_at", "started_at", "finished_at", "exit_code")
REPORT_LIMIT = 2 * 1024 * 1024


def metadata(job):
    return {key: job[key] for key in FIELDS}


def list_reviews(root):
    with queue.database(root) as db:
        return [metadata(row) for row in db.execute(
            "SELECT * FROM jobs WHERE task=? ORDER BY sequence DESC LIMIT 100", (queue.REVIEW_TASK,))]


def detail(root, job_id):
    job = queue.inspect(root, job_id)
    if job["task"] != queue.REVIEW_TASK:
        raise ValueError("Job not found")
    with queue.database(root) as db:
        saved = db.execute("SELECT prompt FROM review_inputs WHERE job_id=?", (job_id,)).fetchone()
    result = {"job": metadata(job), "original": saved["prompt"] if saved else None,
              "progress": queue.review_progress(root, job_id), "report": None}
    # Only ever read the fixed artifact under a validated queue job ID.
    path = Path(root) / "runs" / job_id / "review.json"
    if path.is_file() and result["progress"].get("status") not in (None, "running"):
        try:
            with path.open("rb") as source:
                raw = source.read(REPORT_LIMIT + 1)
            if len(raw) > REPORT_LIMIT:
                raise ValueError("Report exceeds workspace preview limit")
            report = json.loads(raw.decode("utf-8"))
            if not isinstance(report, dict):
                raise ValueError("Invalid report")
            result["report"] = {k: report.get(k) for k in ("status","final_prompt","question_ledger",
                                "final_audit","consensus","review_cycle","error","failed_stage")}
        except (OSError, ValueError):
            result["report_notice"] = "Report is unavailable for preview; inspect the saved artifact."
    return result


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self, *_):
        pass

    def send_content(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def reply(self, status, value):
        self.send_content(status, json.dumps(value, ensure_ascii=True).encode("utf-8"), "application/json")

    def body(self):
        if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) != 1:
            raise ValueError("Content-Length required")
        length = int(self.headers["Content-Length"])
        if not 0 < length <= 100_000 or self.headers.get_content_type() != "application/json":
            raise ValueError("Expected JSON request within size limit")
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def dispatch(self):
        # Prevent DNS rebinding, cross-origin mutation and embedding. No CORS.
        if self.headers.get_all("Host", []) != [self.server.host_header]:
            self.reply(403, {"error":"Invalid local host"})
            return
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            self.reply(403, {"error":"Cross-site requests are not allowed"})
            return
        if self.command == "GET" and self.path in ("/", "/workspace.css", "/workspace.js"):
            filename, mime = {"/":("index.html","text/html; charset=utf-8"),
                              "/workspace.css":("workspace.css","text/css; charset=utf-8"),
                              "/workspace.js":("workspace.js","text/javascript; charset=utf-8")}[self.path]
            value = (ASSETS / filename).read_bytes()
            if self.path == "/":
                value = value.replace(b"__WORKSPACE_TOKEN__", self.server.token.encode("ascii"))
            self.send_content(200, value, mime)
            return
        tokens = self.headers.get_all("X-Kynly-Workspace", [])
        if len(tokens) != 1 or not hmac.compare_digest(tokens[0].encode("utf-8"), self.server.token.encode("ascii")):
            self.reply(403, {"error":"Workspace authorization required"})
            return
        if self.command == "POST" and self.headers.get_all("Origin", []) != ["http://" + self.server.host_header]:
            self.reply(403, {"error":"Invalid request origin"})
            return
        match = JOB_PATH.fullmatch(self.path)
        root = self.server.data_dir
        try:
            if self.command == "GET" and self.path == "/api/jobs":
                self.reply(200, {"jobs":list_reviews(root)})
            elif self.command == "GET" and match and not match[2]:
                self.reply(200, detail(root, match[1]))
            elif self.command == "POST" and self.path == "/api/jobs":
                body = self.body()
                if not isinstance(body, dict) or set(body) != {"prompt","request_key","independent_content"}:
                    raise ValueError("Expected prompt, request key and confirmation")
                key = body["request_key"]
                if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9-]{1,100}", key):
                    raise ValueError("Invalid request key")
                job = queue.submit_review(root, body["prompt"], 900, key,
                                          independent_content=body["independent_content"])
                self.reply(200, metadata(job))
            elif self.command == "POST" and match and match[2]:
                if self.body() != {}:
                    raise ValueError("Cancellation expects empty JSON")
                job = queue.inspect(root, match[1])
                if job["task"] != queue.REVIEW_TASK:
                    raise ValueError("Job not found")
                if job["status"] != "queued":
                    raise ValueError("Only queued reviews can be cancelled here")
                self.reply(200, metadata(queue.cancel(root, match[1])))
            else:
                self.reply(404, {"error":"Not found"})
        except ValueError as error:
            self.reply(404 if str(error) == "Job not found" else 400, {"error":str(error)})
        except (OSError, sqlite3.Error, KeyError):
            self.reply(503, {"error":"Workspace storage temporarily unavailable"})

    do_GET = dispatch
    do_POST = dispatch


def make_server(data_dir, port=8790):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.host_header = f"127.0.0.1:{server.server_port}"
    server.token = secrets.token_urlsafe(32)
    server.data_dir = Path(data_dir).expanduser().resolve()
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--port", type=int, default=8790)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Port must be 1 to 65535")
    try:
        with make_server(args.data_dir, args.port) as server:
            print(f"Kynly Prompt Review Workspace: http://{server.host_header}", flush=True)
            print("Start an explicitly enabled queue worker separately for inference.", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError) as error:
        print(f"Workspace stopped: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
