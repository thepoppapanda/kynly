"""Opt-in exclusive LM Studio CLI residency manager (Windows host)."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import uuid

def cli(args, timeout=60):
    try:
        result = subprocess.run(["lms", *args], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"LM Studio CLI failed: {exc}") from exc
    if result.returncode:
        raise ValueError(f"lms {args[0]} exited {result.returncode}: {result.stderr[-500:]}")
    return result.stdout

def rows(raw, key):
    data = json.loads(raw)
    if not isinstance(data, list) or any(not isinstance(row, dict) or
            not isinstance(row.get(key), str) or not row[key] for row in data):
        raise ValueError(f"Unexpected lms JSON: expected array with {key}")
    return data

class ManagedClient:
    """Owns only UUID-named models; requires an empty server at entry."""
    def __init__(self, client, models, runner=cli, lock_path=None):
        self.client = client
        self.models = set(models)
        self.runner = runner
        self.lock_path = Path(lock_path or (Path(tempfile.gettempdir()) / "kynly-review-model.lock"))
        self.active_id = None
        self.active_key = None
        self.events = []
        self.locked = False

    def loaded(self):
        return rows(self.runner(["ps", "--json"]), "identifier")

    def __enter__(self):
        try:
            with self.lock_path.open("x", encoding="utf-8") as f:
                self.locked = True
                f.write(str(os.getpid()))
        except FileExistsError as exc:
            raise ValueError(f"Managed pilot session lock exists: {self.lock_path}") from exc
        try:
            if self.loaded():
                raise ValueError("Managed mode requires empty LM Studio memory. No existing model was unloaded.")
            installed = {r["modelKey"] for r in rows(self.runner(["ls", "--llm", "--json"]), "modelKey")}
            if self.models - installed:
                raise ValueError("Unknown exact model keys: " + ", ".join(sorted(self.models-installed)))
            return self
        except BaseException:
            self.release_lock()
            raise

    def release_lock(self):
        if self.locked:
            self.lock_path.unlink(missing_ok=True)
            self.locked = False

    def unload_owned(self):
        if not self.active_id:
            return
        owned = self.active_id
        started = time.monotonic()
        present = [r for r in self.loaded() if r["identifier"] == owned]
        if present:
            if any(str(r.get("status", "")).lower() != "idle" for r in present):
                raise ValueError(f"Owned model {owned} is not confirmed idle; left loaded for manual inspection or TTL.")
            self.runner(["unload", owned], timeout=90)
        if any(r["identifier"] == owned for r in self.loaded()):
            raise ValueError(f"Owned model still resident after unload: {owned}")
        self.events.append({"action":"unload", "model":self.active_key, "identifier":owned,
                            "seconds":round(time.monotonic()-started,3)})
        self.active_id = None
        self.active_key = None

    def select(self, key):
        if key not in self.models:
            raise ValueError("Model not admitted in this run")
        residents = self.loaded()
        if any(r["identifier"] != self.active_id for r in residents):
            raise ValueError("Unowned model detected; stopping without unloading it.")
        if self.active_key == key and any(r["identifier"] == self.active_id for r in residents):
            return self.active_id
        self.unload_owned()
        if self.loaded():
            raise ValueError("LM Studio not empty after owned model release.")
        self.active_id = "kynly-review-" + uuid.uuid4().hex
        self.active_key = key
        started = time.monotonic()
        self.runner(["load", key, "--identifier", self.active_id, "--gpu", "max",
                     "--context-length", "16384", "--parallel", "1", "--ttl", "600", "--yes"],
                    timeout=300)
        residents = self.loaded()
        if len(residents) != 1 or residents[0]["identifier"] != self.active_id or residents[0].get("modelKey") != key:
            raise ValueError("Unexpected loaded identity/model; stopping before inference.")
        if self.active_id not in self.client.models():
            raise ValueError("Owned model identifier not exposed by local API.")
        self.events.append({"action":"load", "model":key, "identifier":self.active_id,
                            "seconds":round(time.monotonic()-started,3)})
        return self.active_id

    def complete(self, model, system, payload):
        alias = self.select(model)
        return self.client.complete(alias, system, payload)

    def __exit__(self, exc_type, exc, tb):
        try:
            self.unload_owned()
        except (OSError, ValueError) as cleanup:
            self.events.append({"action":"cleanup_failed", "error":str(cleanup)})
            if exc is None:
                raise
        finally:
            self.release_lock()
        return False
