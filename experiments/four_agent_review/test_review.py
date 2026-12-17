import json
import unittest
from review import review, LocalClient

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
    def test_sequential_handoff(self):
        client = FakeClient()
        result = review(client, "independent fixture", ["a", "b", "c"], "manager")
        self.assertEqual([x[0] for x in client.calls], ["a", "manager", "b", "manager", "c", "manager", "a"])
        self.assertEqual(client.calls[2][1]["prompt"], "independent fixture revised")
        self.assertEqual(result["final_prompt"], "independent fixture revised revised revised")
        self.assertEqual(result["status"], "human_review_required")
        self.assertEqual(result["distinct_reviewer_models"], 3)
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
    def test_missing_resolution_fails(self):
        class Missing(FakeClient):
            def complete(self, model, system, payload):
                result = super().complete(model, system, payload)
                if len(self.calls) == 7:
                    result["resolutions"] = []
                return result
        with self.assertRaisesRegex(ValueError, "every prior question"):
            review(Missing(), "fixture", ["a","b","c"], "manager")
    def test_stops_on_invalid_response(self):
        client = FakeClient(fail_at=3)
        with self.assertRaises(ValueError):
            review(client, "fixture", ["a", "b", "c"], "manager")
        self.assertEqual(len(client.calls), 3)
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
    def test_valid_response_parsed(self):
        client = LocalClient()
        client.request = lambda *_: {"choices":[{"finish_reason":"stop","message":{"content":json.dumps({"ok":True})}}]}
        self.assertEqual(client.complete("a","system",{}), {"ok":True})

if __name__ == "__main__":
    unittest.main()

