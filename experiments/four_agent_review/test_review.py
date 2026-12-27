import json
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from review import review, LocalClient, main, ModelFormatError, response_schema, ProgressTrace

class FakeClient:
    def __init__(self, fail_at=None):
        self.calls = []
        self.fail_at = fail_at
    def complete(self, model, system, payload):
        self.calls.append((model, payload))
        if len(self.calls) == self.fail_at:
            return {"bad": "schema"}
        if len(self.calls) == 7:
            return {"verdict": "pass", "feedback": "Audit", "open_questions": [],
                    "resolutions": [{"id": q["id"], "status": "open", "evidence": "Unanswered"}
                                    for q in payload["prior_questions"]]}
        if len(self.calls) % 2:
            return {"verdict": "revise", "feedback": "Clarify acceptance", "open_questions": ["Define acceptance"]}
        return {"prompt": payload["current"] + " revised", "rationale": "Clarified", "open_questions": []}

class ReviewTests(unittest.TestCase):
    def test_progress_trace_contains_metadata_not_prompt_or_response(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"progress.json"
            trace=ProgressTrace(path)
            review(FakeClient(),"private fixture",["a","b","c"],"manager",trace=trace)
            data=json.loads(path.read_text())
            self.assertEqual(len(data["calls"]),7)
            self.assertEqual(data["calls"][0]["stage"],"specification")
            self.assertTrue(all(c["status"]=="returned" for c in data["calls"]))
            self.assertNotIn("private fixture",path.read_text())
            self.assertNotIn("response",data["calls"][0])
    def test_sequential_handoff(self):
        client = FakeClient()
        result = review(client, "independent fixture", ["a", "b", "c"], "manager")
        self.assertEqual([x[0] for x in client.calls], ["a", "manager", "b", "manager", "c", "manager", "a"])
        self.assertEqual(client.calls[2][1]["prompt"], "independent fixture revised")
        self.assertEqual(result["final_prompt"], "independent fixture revised revised revised")
        self.assertEqual(result["status"], "human_review_required")
        self.assertEqual(result["distinct_reviewer_models"], 3)
    def test_exact_question_reference_deduplicated_but_new_concern_preserved(self):
        class Repeat(FakeClient):
            def complete(self,model,system,payload):
                result=super().complete(model,system,payload)
                if len(self.calls)==2:
                    result["open_questions"]=["Q1: Define acceptance","Q1: Define input format"]
                return result
        report=review(Repeat(),"fixture",["a","b","c"],"manager")
        self.assertEqual([q["question"] for q in report["question_ledger"]],
                         ["Define acceptance","Q1: Define input format"])
        self.assertEqual(report["stages"][0]["coordinator_questions"],
                         ["Q1: Define acceptance","Q1: Define input format"])
        self.assertEqual(report["final_audit"]["questions_audited"],2)

    def test_known_bare_id_is_reference_not_new_question(self):
        class Repeat(FakeClient):
            def complete(self,model,system,payload):
                result=super().complete(model,system,payload)
                if len(self.calls)==3:
                    result["open_questions"]=["Q1","Q99","Define input format"]
                return result
        report=review(Repeat(),"fixture",["a","b","c"],"manager")
        self.assertEqual([q["question"] for q in report["question_ledger"]],
                         ["Define acceptance","Q99","Define input format"])
        self.assertEqual(report["stages"][1]["reviewer_questions"],
                         ["Q1","Q99","Define input format"])
        self.assertEqual(report["final_audit"]["questions_audited"],3)

    def test_exact_suffixed_reference_deduplicated_only_for_known_ids(self):
        class Repeat(FakeClient):
            def complete(self,model,system,payload):
                result=super().complete(model,system,payload)
                if len(self.calls)==2:
                    result["open_questions"]=["Define input format","Define acceptance [Q1]",
                        "Define acceptance [Q1/Q2]","Define acceptance [Q1/Q99]",
                        "Define another concern [Q1]"]
                return result
        report=review(Repeat(),"fixture",["a","b","c"],"manager")
        self.assertEqual([q["question"] for q in report["question_ledger"]],
                         ["Define acceptance","Define input format",
                          "Define acceptance [Q1/Q99]","Define another concern [Q1]"])
        self.assertEqual(report["final_audit"]["questions_audited"],4)

    def test_large_ledger_is_audited_in_batches(self):
        class Batch(FakeClient):
            def complete(self,model,system,payload):
                if "Perform a read-only final audit" in system:
                    self.calls.append((model,payload))
                    self.assert_batch_size = len(payload["prior_questions"])
                    assert self.assert_batch_size<=8
                    return {"verdict":"pass","feedback":"Audit","open_questions":[],
                            "resolutions":[{"id":q["id"],"status":"open","evidence":"Unanswered"}
                                           for q in payload["prior_questions"]]}
                return super().complete(model,system,payload)
        initial=[{"id":f"Q{i}","question":f"Question {i}","source":"specification"} for i in range(1,32)]
        report=review(Batch(),"fixture",["a","b","c"],"manager",initial_ledger=initial)
        self.assertEqual(report["final_audit"]["questions_total"],32)
        self.assertEqual(report["final_audit"]["questions_audited"],32)
        self.assertEqual(report["final_audit"]["audit_batches"],4)
        self.assertEqual(report["final_audit"]["verdict"],"revise")
        self.assertEqual(report["final_audit"]["audit_warnings"],[])
        self.assertEqual(len(report["call_trace"]),10)

    def test_question_persists_and_blocks_pass(self):
        result = review(FakeClient(), "fixture", ["a","b","c"], "manager")
        self.assertEqual(len(result["question_ledger"]), 1)
        self.assertEqual(result["final_audit"]["verdict"], "revise")
        self.assertEqual(result["final_audit"]["resolutions"][0]["status"], "open")
    def test_invalid_resolution_evidence_keeps_report_and_reopens_question(self):
        class BadEvidence(FakeClient):
            def complete(self, model, system, payload):
                result = super().complete(model, system, payload)
                if len(self.calls) == 7:
                    result["resolutions"][0].update(status="resolved", evidence="not present")
                return result
        result = review(BadEvidence(), "fixture", ["a","b","c"], "manager")
        audit = result["final_audit"]
        self.assertEqual(audit["claimed_verdict"], "pass")
        self.assertEqual(audit["verdict"], "revise")
        self.assertEqual(audit["resolutions"][0]["claimed_status"], "resolved")
        self.assertEqual(audit["resolutions"][0]["status"], "open")
        self.assertEqual(audit["resolutions"][0]["evidence"], "not present")
        self.assertEqual(audit["resolutions"][0]["evidence_validation"], "not_found_in_final_prompt")
        self.assertEqual(len(audit["evidence_warnings"]), 1)
    def test_exact_resolution_evidence_is_recorded(self):
        class ValidEvidence(FakeClient):
            def complete(self, model, system, payload):
                result = super().complete(model, system, payload)
                if len(self.calls) == 7:
                    result["resolutions"][0].update(status="resolved", evidence="revised")
                return result
        audit = review(ValidEvidence(), "fixture", ["a","b","c"], "manager")["final_audit"]
        self.assertEqual(audit["resolutions"][0]["evidence_validation"], "exact_quote_found")
        self.assertEqual(audit["verdict"], "pass")
        self.assertEqual(audit["evidence_warnings"], [])
    def test_wrapped_literal_quote_accepted_but_ellipsis_rejected(self):
        class Quotes(FakeClient):
            def __init__(self, evidence):
                super().__init__()
                self.evidence = evidence
            def complete(self, model, system, payload):
                result = super().complete(model, system, payload)
                if len(self.calls) == 7:
                    result["resolutions"][0].update(status="resolved", evidence=self.evidence)
                return result
        good = review(Quotes('"fixture revised"'), "fixture", ["a","b","c"], "manager")["final_audit"]
        self.assertEqual(good["resolutions"][0]["evidence_validation"], "exact_quote_found_after_unwrap")
        bad = review(Quotes('"fixture ... revised"'), "fixture", ["a","b","c"], "manager")["final_audit"]
        self.assertEqual(bad["resolutions"][0]["status"], "open")
    def test_missing_resolution_remains_open(self):
        class Missing(FakeClient):
            def complete(self, model, system, payload):
                if "Perform a read-only final audit" in system:
                    self.calls.append((model,payload))
                    return {"verdict":"pass","feedback":"Audit","open_questions":[],"resolutions":[]}
                return super().complete(model, system, payload)
        audit = review(Missing(), "fixture", ["a","b","c"], "manager")["final_audit"]
        self.assertEqual(audit["verdict"], "revise")
        self.assertEqual(audit["omitted_question_ids"], ["Q1"])
        self.assertEqual(audit["resolutions"][0]["status"], "open")
        self.assertEqual(audit["resolutions"][0]["evidence_validation"], "not_audited")
        self.assertEqual(audit["questions_audited"], 0)
        self.assertEqual(audit["questions_total"], 1)
        self.assertEqual(audit["audit_recovery_batches"],1)

    def test_partial_audit_recovers_missing_ids_only(self):
        class Partial(FakeClient):
            def complete(self,model,system,payload):
                if "Perform a read-only final audit" in system:
                    self.calls.append((model,payload))
                    batch=payload["prior_questions"]
                    recovery="targeted completion" in system
                    return {"verdict":"pass","feedback":"Audit","open_questions":[],
                            "resolutions":[{"id":q["id"],"status":"open",
                                           "evidence":"Unanswered","evidence_lines":[]}
                                           for q in (batch if recovery else batch[:1])]}
                return super().complete(model,system,payload)
        initial=[{"id":f"Q{i}","question":f"Question {i}","source":"specification"} for i in range(1,8)]
        client=Partial()
        report=review(client,"fixture",["a","b","c"],"manager",initial_ledger=initial)
        audit=report["final_audit"]
        self.assertEqual(audit["initially_omitted_question_ids"],[f"Q{i}" for i in range(2,9)])
        self.assertEqual(audit["audit_recovery_batches"],4)
        self.assertEqual(audit["questions_audited"],8)
        self.assertEqual(audit["omitted_question_ids"],[])
        self.assertEqual(audit["verdict"],"revise")
        self.assertEqual([q["id"] for _,p in client.calls[7:] for q in p["prior_questions"]],
                         [f"Q{i}" for i in range(2,9)])

    def test_recovery_budget_is_bounded_and_cannot_close_omissions(self):
        class Missing(FakeClient):
            def complete(self,model,system,payload):
                if "Perform a read-only final audit" in system:
                    self.calls.append((model,payload))
                    return {"verdict":"pass","feedback":"Audit","open_questions":[],"resolutions":[]}
                return super().complete(model,system,payload)
        initial=[{"id":f"Q{i}","question":f"Question {i}","source":"specification"} for i in range(1,16)]
        audit=review(Missing(),"fixture",["a","b","c"],"manager",initial_ledger=initial)["final_audit"]
        self.assertEqual(audit["audit_recovery_batches"],4)
        self.assertEqual(audit["audit_recovery_attempted_ids"],[f"Q{i}" for i in range(1,9)])
        self.assertEqual(audit["questions_audited"],0)
        self.assertEqual(len(audit["omitted_question_ids"]),16)
        self.assertEqual(audit["verdict"],"revise")
    def test_stops_on_invalid_response(self):
        client = FakeClient(fail_at=3)
        with self.assertRaises(ValueError):
            review(client, "fixture", ["a", "b", "c"], "manager")
        self.assertEqual(len(client.calls), 3)
    def test_question_schema_retry_once(self):
        class Retry(FakeClient):
            def __init__(self):
                super().__init__()
                self.invalid = True
            def complete(self, model, system, payload):
                if self.invalid:
                    self.invalid = False
                    return {"verdict":"revise", "feedback":"Clarify", "open_questions":None}
                return super().complete(model, system, payload)
        result = review(Retry(), "fixture", ["a","b","c"], "manager")
        self.assertEqual(len(result["call_trace"]), 8)
        self.assertEqual(result["call_trace"][0]["validation_error"], "Invalid open_questions")
        self.assertEqual(result["call_trace"][1]["attempt"], 2)
    def test_repeated_question_failure_saves_partial_report(self):
        class BadQuestions:
            def models(self):
                return ["a"]
            def complete(self, *_):
                return {"verdict":"revise","feedback":"Clarify","open_questions":None}
        with tempfile.TemporaryDirectory() as directory:
            inp = Path(directory) / "input.txt"
            out = Path(directory) / "output.json"
            inp.write_text("fixture", encoding="utf-8")
            with patch("review.LocalClient", return_value=BadQuestions()):
                code = main(["--input", str(inp), "--output", str(out), "--reviewers",
                             "a","a","a","--coordinator","a","--independent-content"])
            report = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(code, 1)
            self.assertEqual(report["status"], "failed")
            self.assertEqual(report["failed_stage"], "specification")
            self.assertEqual(len(report["call_trace"]), 2)
            self.assertIsNone(report["call_trace"][0]["response"]["open_questions"])
    def test_single_model_smoke(self):
        result = review(FakeClient(), "fixture", ["a"]*3, "a")
        self.assertEqual(result["distinct_reviewer_models"], 1)
    def test_reject_empty_or_large(self):
        for value in (" ", "x"*12001):
            with self.assertRaises(ValueError):
                review(FakeClient(), value, ["a"]*3, "a")
    def test_requires_three_reviewers(self):
        with self.assertRaises(ValueError):
            review(FakeClient(), "fixture", ["a"], "a")
    def test_truncated_response_rejected(self):
        client = LocalClient()
        client.request = lambda *_: {"choices":[{"finish_reason":"length","message":{"content":"{}"}}]}
        with self.assertRaises(ValueError):
            client.complete("a", "system", {})
    def test_fenced_json_parsed(self):
        client = LocalClient()
        client.request = lambda *_: {"choices":[{"finish_reason":"stop","message":{"content":"```json\n{\"ok\":true}\n```"}}]}
        self.assertEqual(client.complete("a","system",{}), {"ok":True})
    def test_structured_schema_selected(self):
        client = LocalClient(structured=True)
        bodies=[]
        def request(path, body):
            bodies.append(body)
            return {"choices":[{"finish_reason":"stop","message":{"content":"{}"}}]}
        client.request=request
        client.complete("a","review",{})
        client.complete("a","coordinator",{"current":"x"})
        client.complete("a","Perform a read-only final audit",{})
        self.assertEqual([b["response_format"]["json_schema"]["name"] for b in bodies],
                         ["reviewer","coordinator","final_audit"])
        self.assertIn("resolutions",bodies[2]["response_format"]["json_schema"]["schema"]["required"])
    def test_audit_schema_limits_ids_to_current_batch(self):
        schema=response_schema("Perform a read-only final audit",
            {"prior_questions":[{"id":"Q9"},{"id":"Q10"}]})
        field=schema["json_schema"]["schema"]["properties"]["resolutions"]
        self.assertEqual(field["items"]["properties"]["id"]["enum"],["Q9","Q10"])
        self.assertEqual(field["maxItems"],2)
        empty=response_schema("Perform a read-only final audit",{"prior_questions":[]})
        self.assertEqual(empty["json_schema"]["schema"]["properties"]["resolutions"]["maxItems"],0)
    def test_format_retry_captures_raw_response(self):
        class Retry(FakeClient):
            def __init__(self):
                super().__init__()
                self.invalid=True
            def complete(self,*args):
                if self.invalid:
                    self.invalid=False
                    raise ModelFormatError("Not JSON","example prose")
                return super().complete(*args)
        result=review(Retry(),"fixture",["a","b","c"],"manager")
        self.assertEqual(len(result["call_trace"]),8)
        self.assertEqual(result["call_trace"][0]["raw_model_content"],"example prose")
    def test_valid_response_parsed(self):
        client = LocalClient()
        client.request = lambda *_: {"choices":[{"finish_reason":"stop","message":{"content":json.dumps({"ok":True})}}]}
        self.assertEqual(client.complete("a","system",{}), {"ok":True})

if __name__ == "__main__":
    unittest.main()

