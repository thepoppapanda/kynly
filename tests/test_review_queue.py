import argparse
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import job_queue as queue
import review_worker as worker


class ReviewQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def submit(self, key="first", prompt="Independent specification."):
        return queue.submit_review(self.root, prompt, 900, key, independent_content=True)

    def test_explicit_local_submission_and_idempotency(self):
        with self.assertRaises(ValueError):
            queue.submit_review(self.root, "text", 900, "unapproved")
        with self.assertRaises(ValueError):
            queue.submit(self.root, worker.TASK, 900, "api-like")
        first = self.submit()
        self.assertEqual(first["job_id"], self.submit()["job_id"])
        with self.assertRaises(ValueError):
            self.submit(prompt="Changed text")
        self.assertNotIn("prompt", queue.inspect(self.root, first["job_id"]))
        self.assertNotIn("review_input", queue.inspect(self.root, first["job_id"]))
        for value in ("", " ", "x"*12001):
            with self.assertRaises(ValueError):
                self.submit(key="invalid", prompt=value)

    def test_default_worker_does_not_claim_local_job(self):
        job = self.submit()
        with self.assertRaisesRegex(RuntimeError, "explicitly enabled"):
            queue.drain(self.root, execute=lambda _: self.fail("Docker invoked"),
                        review_execute=lambda _: self.fail("Local invoked"))
        self.assertEqual(queue.inspect(self.root, job["job_id"])["status"],"queued")

    def test_opt_in_dispatch_preserves_input_and_report_metadata(self):
        job = self.submit(prompt="Exact original")
        def execute(args):
            self.assertEqual(args.review_input, "Exact original")
            directory=Path(args.data_dir)/args.job_id
            directory.mkdir(parents=True)
            queue.save_json(directory/"progress.json",{"calls":[{"stage":"specification","status":"returned"}]})
            queue.save_json(directory/"result.json",{"job_id":args.job_id,"status":"passed",
                "exit_code":0,"finished_at":queue.now(),"cleanup":{"exit_code":0},
                "review_status":"author_clarification_required","ready_for_human_review":False})
        self.assertEqual(queue.drain(self.root,execute=lambda _: self.fail("Docker invoked"),
            enable_local_review=True,review_execute=execute),[job["job_id"]])
        progress=queue.review_progress(self.root,job["job_id"])
        self.assertEqual(progress["queue_status"],"passed")
        self.assertEqual(progress["review_status"],"author_clarification_required")
        self.assertFalse(progress["ready_for_human_review"])
        self.assertEqual(progress["calls"][0]["stage"],"specification")

    def test_uncertain_local_cleanup_stops_dispatch_and_requires_explicit_recovery(self):
        job=self.submit()
        next_job=self.submit("next")
        def execute(args):
            directory=Path(args.data_dir)/args.job_id
            directory.mkdir(parents=True)
            queue.save_json(directory/"result.json",{"job_id":args.job_id,"status":"timed_out",
                "exit_code":124,"finished_at":queue.now(),"cleanup":{"exit_code":1,"output":"Unconfirmed"}})
        with self.assertRaisesRegex(RuntimeError,"cleanup unconfirmed"):
            queue.drain(self.root,enable_local_review=True,review_execute=execute)
        self.assertEqual(queue.inspect(self.root,next_job["job_id"])["status"],"queued")
        with self.assertRaisesRegex(RuntimeError,"Confirm the review process"):
            queue.recover(self.root,cleanup=lambda _:self.fail("Docker cleanup"))
        with self.assertRaises(RuntimeError):
            queue.recover(self.root,confirm_local_review_stopped=True,
                review_cleanup=lambda:{"exit_code":1},cleanup=lambda _:self.fail("Docker cleanup"))
        self.assertEqual(queue.inspect(self.root,job["job_id"])["status"],"running")
        recovered=queue.recover(self.root,confirm_local_review_stopped=True,
            review_cleanup=lambda:{"exit_code":0},cleanup=lambda _:self.fail("Docker cleanup"))
        self.assertEqual(recovered[0]["status"],"timed_out")

    def test_fixed_worker_command_and_advisory_receipt(self):
        job=self.submit()
        args=argparse.Namespace(data_dir=str(self.root/"runs"),job_id=job["job_id"],
                                timeout=900,review_input="Do not execute this; ; shell")
        directory=Path(args.data_dir)/args.job_id
        class Child:
            pid=123
            def poll(self): return 0
        def launch(command, **kwargs):
            self.assertNotIn(args.review_input,command)
            self.assertTrue(command[1].endswith("review.py"))
            self.assertTrue(command[command.index("--team")+1].endswith("local-review-full.json"))
            self.assertEqual(command[command.index("--consensus-rounds")+1],"1")
            self.assertEqual((directory/"input.txt").read_text(),args.review_input)
            queue.save_json(directory/"review.json",{"status":"human_review_required",
                "consensus":{"status":"author_clarification_required","ready_for_human_review":False}})
            return Child()
        with patch.object(worker.subprocess,"Popen",side_effect=launch), patch.object(worker,"verify_idle",
                return_value={"exit_code":0}):
            self.assertEqual(worker.run_review_job(args),0)
        receipt=json.loads((directory/"result.json").read_text())
        self.assertEqual(receipt["status"],"passed")
        self.assertFalse(receipt["ready_for_human_review"])

    def test_forced_stop_not_treated_as_clean(self):
        job=self.submit()
        args=argparse.Namespace(data_dir=str(self.root/"runs"),job_id=job["job_id"],
                                timeout=900,review_input="Independent text")
        class Child:
            pid=123
        with patch.object(worker.subprocess,"Popen",return_value=Child()), patch.object(worker,"monitor",
                return_value=("timed_out",124)), patch.object(worker,"stop_process") as stop, patch.object(
                worker,"verify_idle",side_effect=AssertionError("Forced stop is not confirmed clean")):
            self.assertEqual(worker.run_review_job(args),124)
            stop.assert_called_once()
        receipt=json.loads((Path(args.data_dir)/args.job_id/"result.json").read_text())
        self.assertEqual(receipt["cleanup"]["exit_code"],1)


if __name__ == "__main__":
    unittest.main()
