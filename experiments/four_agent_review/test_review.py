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
        if len(self.calls) % 2:
            return {"verdict": "revise", "feedback": "Clarify acceptance"}
        return {"prompt": payload["current"] + " revised", "rationale": "Clarified"}

class ReviewTests(unittest.TestCase):
    def test_sequential_handoff(self):
        client = FakeClient()
        result = review(client, "independent fixture", ["a", "b", "c"], "manager")
        self.assertEqual([x[0] for x in client.calls], ["a", "manager", "b", "manager", "c", "manager"])
        self.assertEqual(client.calls[2][1]["prompt"], "independent fixture revised")
        self.assertEqual(result["final_prompt"], "independent fixture revised revised revised")
        self.assertEqual(result["status"], "human_review_required")
        self.assertEqual(result["distinct_reviewer_models"], 3)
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
