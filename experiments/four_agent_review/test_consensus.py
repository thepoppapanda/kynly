"""Offline orchestration tests; no model calls or benchmark execution."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from review import review_until_consensus, main
from clarify import prepare_report

class Sim:
    def __init__(self, reject_first=False, question=False, audit_revise=False,
                 audit_question=False, omit=False, never_change=False):
        self.calls=[]
        self.reject_first=reject_first
        self.question=question
        self.audit_revise=audit_revise
        self.audit_question=audit_question
        self.omit=omit
        self.never_change=never_change
        self.repair_count=0
    def models(self):
        return ["a","b","c","d"]
    def complete(self,model,system,payload):
        self.calls.append((model,system,payload))
        if "independent read-only readiness review" in system:
            reject=(self.reject_first and self.repair_count==0 and model=="b")
            concerns=["Specify input format"] if self.question and model=="c" else []
            return {"verdict":"revise" if reject else "pass",
                    "feedback":"Correct an identified inconsistency" if reject else "No defect",
                    "open_questions":concerns}
        if "Perform a read-only final audit" in system:
            return {"verdict":"revise" if self.audit_revise else "pass",
                    "feedback":"Inspect audit","open_questions":["Author decision"] if self.audit_question else [],
                    "resolutions":[] if self.omit else [
                        {"id":q["id"],"status":"open","evidence":"Not answered"}
                        for q in payload["prior_questions"]]}
        if "current" in payload:
            current=payload["current"]
            if payload.get("prior_round_findings"):
                self.repair_count+=1
                if not self.never_change:
                    current+=" corrected"
            return {"prompt":current,"rationale":"Preserve scope","open_questions":[]}
        return {"verdict":"pass","feedback":"No issue","open_questions":[]}

class ConsensusTests(unittest.TestCase):
    def run_review(self,client,**kwargs):
        return review_until_consensus(client,"original",["a","b","c"],"d",**kwargs)

    def test_all_three_vote_on_exact_same_candidate(self):
        client=Sim()
        result=self.run_review(client,max_rounds=3)
        gate=result["consensus"]
        self.assertTrue(gate["ready_for_human_review"])
        self.assertEqual(result["status"],"human_review_required")
        self.assertEqual(result["review_cycle"]["stop_reason"],"unanimous_and_audited")
        self.assertEqual(result["review_cycle"]["rounds_completed"],1)
        self.assertEqual(len(client.calls),10)
        votes=client.calls[-3:]
        self.assertEqual([v[0] for v in votes],["a","b","c"])
        self.assertTrue(all(v[2]==votes[0][2] for v in votes))
        self.assertEqual(gate["candidate_sha256"],hashlib.sha256(b"original").hexdigest())

    def test_repair_feedback_preserves_original_and_revotes(self):
        client=Sim(reject_first=True)
        result=self.run_review(client,max_rounds=2)
        self.assertEqual(result["review_cycle"]["rounds_completed"],2)
        self.assertEqual(result["final_prompt"],"original corrected")
        self.assertTrue(result["consensus"]["ready_for_human_review"])
        repaired=[p for _,_,p in client.calls if p.get("prior_round_findings")]
        self.assertEqual(len(repaired),1)
        self.assertEqual(repaired[0]["original"],"original")
        self.assertEqual(repaired[0]["prior_round_findings"][0]["role"],"implementation")
        self.assertEqual(set(t["round"] for t in result["call_trace"]),{1,2})

    def test_new_question_overrides_claimed_pass_and_stops(self):
        client=Sim(question=True)
        result=self.run_review(client,max_rounds=3)
        self.assertEqual(result["review_cycle"]["stop_reason"],"author_clarification_required")
        self.assertFalse(result["consensus"]["ready_for_human_review"])
        self.assertEqual(result["consensus"]["votes"][-1]["claimed_verdict"],"pass")
        self.assertEqual(result["consensus"]["votes"][-1]["verdict"],"revise")
        self.assertEqual(len(client.calls),10)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"report.json"
            path.write_text(json.dumps(result),encoding="utf-8")
            _,_,form=prepare_report(path)
            self.assertEqual(form["questions"][0]["question"],"Specify input format")

    def test_audit_open_question_short_circuits_votes(self):
        client=Sim(audit_question=True)
        result=self.run_review(client,max_rounds=3)
        self.assertEqual(result["review_cycle"]["stop_reason"],"author_clarification_required")
        self.assertEqual(result["consensus"]["votes"],[])
        self.assertEqual(len(client.calls),7)

    def test_omitted_audit_stops_for_integrity_review(self):
        result=self.run_review(Sim(omit=True),max_rounds=2,
            initial_ledger=[{"id":"Q1","question":"Define format","source":"specification"}])
        self.assertEqual(result["review_cycle"]["stop_reason"],"audit_integrity_review_required")
        self.assertFalse(result["consensus"]["ready_for_human_review"])

    def test_foreign_batch_id_is_rejected_without_losing_report(self):
        class CrossBatch(Sim):
            def complete(self,model,system,payload):
                result=super().complete(model,system,payload)
                if "Perform a read-only final audit" in system:
                    batch=payload["prior_questions"]
                    result["resolutions"]=[{"id":q["id"],"status":"resolved",
                        "evidence":"Explicit answer","evidence_lines":[1]} for q in batch]
                    if batch[0]["id"]=="Q9":
                        result["resolutions"].append({"id":"Q1","status":"open",
                            "evidence":"Contradictory foreign entry","evidence_lines":[]})
                return result
        initial=[{"id":f"Q{i}","question":f"Question {i}","source":"specification"} for i in range(1,10)]
        result=self.run_review(CrossBatch(),max_rounds=2,initial_ledger=initial)
        audit=result["final_audit"]
        self.assertEqual(result["status"],"human_review_required")
        self.assertEqual(audit["questions_audited"],9)
        self.assertEqual(audit["rejected_resolutions"],
            [{"stage":"final_audit_2","id":"Q1","reason":"outside_audit_batch"}])
        self.assertEqual(audit["resolutions"][0]["status"],"resolved")
        self.assertEqual(audit["verdict"],"revise")
        self.assertEqual(result["consensus"]["votes"],[])
        self.assertEqual(result["review_cycle"]["stop_reason"],"audit_integrity_review_required")

    def test_duplicate_claims_require_recovery_and_block_approval(self):
        class Duplicate(Sim):
            def complete(self,model,system,payload):
                result=super().complete(model,system,payload)
                if "Perform a read-only final audit" in system:
                    item={"id":"Q1","status":"resolved","evidence":"Explicit answer","evidence_lines":[1]}
                    result["resolutions"]=[item] if "targeted completion" in system else [
                        item,{"id":"Q1","status":"open","evidence":"Unanswered","evidence_lines":[]}]
                return result
        result=self.run_review(Duplicate(),max_rounds=2,
            initial_ledger=[{"id":"Q1","question":"Define format","source":"specification"}])
        audit=result["final_audit"]
        self.assertEqual(audit["initially_omitted_question_ids"],["Q1"])
        self.assertEqual(audit["audit_recovery_attempted_ids"],["Q1"])
        self.assertEqual(audit["questions_audited"],1)
        self.assertEqual(len(audit["rejected_resolutions"]),2)
        self.assertTrue(all(r["reason"]=="duplicate_resolution" for r in audit["rejected_resolutions"]))
        self.assertFalse(result["consensus"]["ready_for_human_review"])
        self.assertEqual(result["consensus"]["votes"],[])

    def test_recovered_resolution_does_not_erase_initial_revise(self):
        class Recover(Sim):
            def complete(self,model,system,payload):
                result=super().complete(model,system,payload)
                if "Perform a read-only final audit" in system:
                    if "targeted completion" in system:
                        result["resolutions"]=[{"id":"Q1","status":"resolved",
                            "evidence":"Explicit requirement","evidence_lines":[1]}]
                    else:
                        result.update(verdict="revise",feedback="Other defect",resolutions=[])
                return result
        result=self.run_review(Recover(),max_rounds=1,
            initial_ledger=[{"id":"Q1","question":"Define format","source":"specification"}])
        self.assertEqual(result["final_audit"]["questions_audited"],1)
        self.assertEqual(result["final_audit"]["omitted_question_ids"],[])
        self.assertEqual(result["final_audit"]["verdict"],"revise")
        self.assertTrue(result["consensus"]["unanimous"])
        self.assertFalse(result["consensus"]["ready_for_human_review"])

    def test_source_line_evidence_reaches_independent_votes(self):
        class Lines(Sim):
            def complete(self,model,system,payload):
                result=super().complete(model,system,payload)
                if "Perform a read-only final audit" in system:
                    self.numbered=payload["candidate_lines"]
                    result["resolutions"]=[{"id":"Q1","status":"resolved",
                        "evidence":"Invalid UTF-8 has an explicit failure outcome.",
                        "evidence_lines":[2,3]}]
                return result
        client=Lines()
        original="Requirements\nReject invalid UTF-8.\nExit 2 with a diagnostic.\nNo extra output."
        result=review_until_consensus(client,original,["a","b","c"],"d",
            initial_ledger=[{"id":"Q1","question":"What happens with invalid UTF-8?","source":"specification"}])
        item=result["final_audit"]["resolutions"][0]
        self.assertEqual(item["evidence"],"Reject invalid UTF-8.\nExit 2 with a diagnostic.")
        self.assertEqual(item["evidence_validation"],"exact_source_lines")
        self.assertEqual(client.numbered[1],{"line":2,"text":"Reject invalid UTF-8.\n"})
        self.assertEqual(item["resolution_reason"],"Invalid UTF-8 has an explicit failure outcome.")
        self.assertTrue(result["consensus"]["ready_for_human_review"])
        self.assertEqual(len(result["consensus"]["votes"]),3)
        self.assertEqual(result["final_prompt"],original)

    def test_invalid_line_ranges_fail_closed(self):
        class Lines(Sim):
            def complete(self,model,system,payload):
                result=super().complete(model,system,payload)
                if "Perform a read-only final audit" in system:
                    result["resolutions"]=[{"id":"Q1","status":"resolved",
                        "evidence":"Claims resolution","evidence_lines":self.indices}]
                return result
        for indices in ([],[0],[4],[1,3],[2,1],[1,1],[True],["1"],None,[2]):
            with self.subTest(indices=indices):
                client=Lines()
                client.indices=indices
                result=review_until_consensus(client,"First\n\nThird",["a","b","c"],"d",
                    initial_ledger=[{"id":"Q1","question":"Define format","source":"specification"}])
                self.assertEqual(result["final_audit"]["resolutions"][0]["status"],"open")
                self.assertEqual(result["consensus"]["status"],"audit_integrity_review_required")
                self.assertEqual(result["consensus"]["votes"],[])

    def test_unanimous_votes_do_not_override_audit_revise(self):
        result=self.run_review(Sim(audit_revise=True),max_rounds=1)
        self.assertTrue(result["consensus"]["unanimous"])
        self.assertFalse(result["consensus"]["ready_for_human_review"])
        self.assertEqual(result["review_cycle"]["stop_reason"],"round_limit")

    def test_repeated_candidate_stops_before_third_round(self):
        result=self.run_review(Sim(audit_revise=True,never_change=True),max_rounds=3)
        self.assertEqual(result["review_cycle"]["stop_reason"],"candidate_repeated")
        self.assertEqual(result["review_cycle"]["rounds_completed"],2)

    def test_refuses_non_distinct_model_ids_and_invalid_round_limit(self):
        client=Sim()
        for models,manager,limit in ((["a","a","c"],"d",1),(["a","b","c"],"a",1),(["a","b","c"],"d",4)):
            with self.assertRaises(ValueError):
                review_until_consensus(client,"original",models,manager,max_rounds=limit)
        self.assertEqual(client.calls,[])

    def test_cli_consensus_opt_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            inp=root/"fixture.txt";inp.write_text("original",encoding="utf-8")
            out=root/"report.json"
            with patch("review.LocalClient",return_value=Sim()):
                self.assertEqual(main(["--input",str(inp),"--output",str(out),"--reviewers","a","b","c",
                    "--coordinator","d","--independent-content","--consensus-rounds","1"]),0)
            self.assertTrue(json.loads(out.read_text())["consensus"]["ready_for_human_review"])

if __name__=="__main__":
    unittest.main()
