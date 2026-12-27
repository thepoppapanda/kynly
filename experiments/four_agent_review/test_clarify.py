import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from clarify import prepare_report, resume_input, grouped_form, main as form_main
from review import main
from test_review import FakeClient

class ClarificationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.report=self.root/"report.json"
        self.answers=self.root/"answers.json"
        self.prior={"status":"human_review_required","original":"Independent practice original",
                    "final_prompt":"Unapproved model change",
                    "question_ledger":[{"id":"Q1","question":"Define acceptance","source":"specification"},
                                       {"id":"Q2","question":"Define format","source":"verification"}],
                    "final_audit":{"open_questions":["Define format","Define error behavior"],
                                   "resolutions":[{"id":"Q1","status":"open"},{"id":"Q2","status":"resolved"}]}}
        self.write(self.report,self.prior)

    def write(self,path,obj):
        path.write_text(json.dumps(obj),encoding="utf-8")

    def form(self):
        return prepare_report(self.report)[2]

    def test_template_and_final_only_question(self):
        self.assertEqual(form_main(["--report",str(self.report),"--output",str(self.answers)]),0)
        form=json.loads(self.answers.read_text())
        self.assertEqual([q["id"] for q in form["questions"]],["Q1","Q2","Q3"])
        self.assertTrue(all(q["answer"]=="" for q in form["questions"]))
        self.assertEqual(form_main(["--report",str(self.report),"--output",str(self.answers)]),1)

    def test_partial_answer_preserves_ids_and_original(self):
        form=self.form()
        form["questions"][0]["answer"]="Return an explicit result."
        self.write(self.answers,form)
        prompt,ledger,meta=resume_input(self.report,self.answers)
        self.assertTrue(prompt.startswith(self.prior["original"]))
        self.assertNotIn(self.prior["final_prompt"],prompt)
        self.assertIn("Return an explicit result.",prompt)
        self.assertEqual([q["id"] for q in ledger],["Q1","Q2","Q3"])
        self.assertEqual([q["id"] for q in meta["author_answers"]],["Q1"])

    def test_tampered_or_empty_forms_rejected(self):
        for mutate in (lambda f:f.update(source_report_sha256="x"),
                       lambda f:f["questions"][0].update(id="Q99"),
                       lambda f:f["questions"][0].update(question="changed"),
                       lambda f:f["questions"][0].update(answer="x"*1001),
                       lambda f:f["questions"].pop(),
                       lambda f:None):
            form=self.form()
            mutate(form)
            self.write(self.answers,form)
            with self.assertRaises(ValueError):
                resume_input(self.report,self.answers)

    def test_grouped_answers_preserve_all_member_questions_and_compact_prompt(self):
        form=grouped_form(self.form(),[
            {"question":"Describe acceptance and format","ids":["Q1","Q2"]},
            {"question":"Describe errors","ids":["Q3"]}])
        form["groups"][0]["answer"]="Use JSON and require an explicit result."
        self.write(self.answers,form)
        prompt,ledger,meta=resume_input(self.report,self.answers)
        self.assertEqual(len(ledger),3)
        self.assertEqual(len(meta["author_answers"]),1)
        self.assertEqual([m["id"] for m in meta["author_answers"][0]["members"]],["Q1","Q2"])
        self.assertEqual(prompt.count("Use JSON and require an explicit result."),1)

    def test_group_partition_rejects_missing_duplicate_unknown_and_tampered(self):
        for ids in (["Q1","Q2"],["Q1","Q2","Q2","Q3"],["Q1","Q2","Q99"]):
            with self.assertRaises(ValueError):
                grouped_form(self.form(),[{"question":"Test group","ids":ids}])
        form=grouped_form(self.form(),[{"question":"Test group","ids":["Q1","Q2","Q3"]}])
        form["groups"][0]["members"][0]["question"]="Changed"
        form["groups"][0]["answer"]="answer"
        self.write(self.answers,form)
        with self.assertRaises(ValueError):
            resume_input(self.report,self.answers)

    def test_grouped_cli_requires_authorization_and_preserves_groups(self):
        args=["--report",str(self.report),"--output",str(self.answers),
              "--grouped-team","profiles/local-review-full.json"]
        with patch("clarify.propose_groups") as propose:
            self.assertEqual(form_main(args),1)
            propose.assert_not_called()
            propose.return_value=grouped_form(self.form(),[{"question":"Test group","ids":["Q1","Q2","Q3"]}])
            self.assertEqual(form_main(args+["--independent-content"]),0)
            self.assertEqual(json.loads(self.answers.read_text())["version"],2)

    def test_changed_report_invalidates_form(self):
        form=self.form()
        form["questions"][0]["answer"]="a"
        self.write(self.answers,form)
        self.prior["original"]="Different original"
        self.write(self.report,self.prior)
        with self.assertRaisesRegex(ValueError,"does not match"):
            resume_input(self.report,self.answers)

    def test_closed_and_incomplete_reports(self):
        self.prior["final_audit"]["open_questions"]=[]
        for item in self.prior["final_audit"]["resolutions"]:
            item["status"]="resolved"
        self.write(self.report,self.prior)
        self.assertEqual(form_main(["--report",str(self.report),"--output",str(self.answers)]),1)
        self.prior["final_audit"]["resolutions"].pop()
        self.write(self.report,self.prior)
        with self.assertRaises(ValueError):
            prepare_report(self.report)

    def test_resume_cli_preserves_ledger_and_requires_fresh_audit(self):
        form=self.form()
        form["questions"][0]["answer"]="Explicit result"
        self.write(self.answers,form)
        output=self.root/"next.json"
        class Sim(FakeClient):
            def models(self):
                return ["a","b","c","manager"]
        with patch("review.LocalClient",return_value=Sim()):
            status=main(["--resume-report",str(self.report),"--answers",str(self.answers),
                         "--output",str(output),"--reviewers","a","b","c",
                         "--coordinator","manager","--independent-content"])
        self.assertEqual(status,0)
        result=json.loads(output.read_text())
        self.assertEqual(result["question_ledger"],prepare_report(self.report)[1])
        self.assertEqual(result["final_audit"]["questions_audited"],3)
        self.assertEqual(result["final_audit"]["verdict"],"revise")
        self.assertEqual(result["clarification"]["author_answers"][0]["id"],"Q1")
        self.assertEqual(result["final_audit"]["resolutions"][0]["status"],"open")

if __name__=="__main__":
    unittest.main()
