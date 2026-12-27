import copy
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from review import main
from skill_loader import FOUNDATION_IDS, load_foundation, load_specializations, REVIEWER_SPECIALIZATION_IDS, FULL_SPECIALIZATION_IDS
from team_config import load_team
from test_review import FakeClient

ROOT=Path(__file__).parent
PROFILE=ROOT/"profiles"/"local-review-skills.json"

class SkillTests(unittest.TestCase):
    def setUp(self):
        self.team=load_team(PROFILE)
    def test_foundation_and_manifest(self):
        text, manifest=load_foundation(self.team["foundation"])
        self.assertEqual([m["id"] for m in manifest[:-1]],list(FOUNDATION_IDS))
        self.assertEqual(len(manifest),6)
        self.assertEqual(manifest[-1]["kind"],"rubric")
        self.assertTrue(all(len(m["sha256"])==64 for m in manifest))
        self.assertIn("public-reference", text.lower())
        self.assertLessEqual(len(text),12000)
        self.assertEqual((text,manifest),load_foundation(self.team["foundation"]))
    def test_references_reject_invalid_paths_order_and_version(self):
        for mutate in (lambda d:d["skills"][0].update(id="../secrets"),
                       lambda d:d["skills"].reverse(),
                       lambda d:d["skills"][0].update(version="9.9.9"),
                       lambda d:d["rubric"].update(id="external")):
            value=copy.deepcopy(self.team["foundation"]); mutate(value)
            with self.assertRaises(ValueError):
                load_foundation(value)
    def test_windows_crlf_and_bom_match_lf_skill_content(self):
        baseline, original_manifest = load_foundation(self.team["foundation"])
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            shutil.copytree(ROOT/"skills",root/"skills")
            shutil.copytree(ROOT/"rubrics",root/"rubrics")
            paths = list((root/"skills").rglob("SKILL.md")) + list((root/"rubrics").glob("*.json"))
            for path in paths:
                content = path.read_text(encoding="utf-8-sig").replace("\n","\r\n")
                path.write_bytes(content.encode("utf-8-sig"))
            actual, manifest = load_foundation(self.team["foundation"],root)
            self.assertEqual(actual,baseline)
            self.assertNotEqual(manifest[0]["sha256"],original_manifest[0]["sha256"])
    def test_corrupted_file_metadata_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            shutil.copytree(ROOT/"skills",root/"skills")
            shutil.copytree(ROOT/"rubrics",root/"rubrics")
            p=root/"skills"/FOUNDATION_IDS[0]/"SKILL.md"
            p.write_text(p.read_text(encoding="utf-8").replace("version: 1.0.0","version: 2.0.0"),encoding="utf-8")
            with self.assertRaisesRegex(ValueError,"identity/version"):
                load_foundation(self.team["foundation"],root)
    def test_validate_team_without_network(self):
        with patch("review.LocalClient",side_effect=AssertionError("network setup forbidden")):
            with patch("builtins.print") as printing:
                self.assertEqual(main(["--team",str(PROFILE),"--validate-team"]),0)
                self.assertEqual(len(json.loads(printing.call_args.args[0])["foundation_manifest"]),6)
    def test_all_seven_calls_receive_loaded_skills_and_rubric(self):
        team=self.team
        class Sim(FakeClient):
            def models(self):
                return [r["model"] for r in team["reviewers"]]+[team["coordinator"]["model"]]
            def complete(self,model,system,payload):
                for skill in FOUNDATION_IDS:
                    assert "Skill: "+skill in system
                assert "Public-reference rubric:" in system
                assert "Return only JSON." in system
                return super().complete(model,system,payload)
        client=Sim()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            inp=root/"input.txt"; inp.write_text("fixture",encoding="utf-8")
            out=root/"out.json"
            with patch("review.LocalClient",return_value=client):
                code=main(["--team",str(PROFILE),"--input",str(inp),"--output",str(out),"--independent-content"])
            report=json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(code,0)
            self.assertEqual(len(client.calls),7)
            self.assertEqual(len(report["foundation_manifest"]),6)
            self.assertEqual(report["team_profile"],team)

    def test_specialized_skill_roles_and_manifest(self):
        team=load_team(ROOT/"profiles"/"local-review-specialized.json")
        texts, manifest=load_specializations(team["specializations"])
        self.assertIn("Skill: requirements-analysis",texts["specification"])
        self.assertIn("Skill: difficulty-assessment",texts["specification"])
        self.assertEqual({m["role"] for m in manifest},{"specification"})
        self.assertEqual(len(manifest),2)
        for role in ("implementation","verification","coordinator"):
            self.assertEqual(texts[role],"")
        invalid=copy.deepcopy(team["specializations"])
        invalid["coordinator"]=invalid["specification"]
        with self.assertRaises(ValueError):
            load_specializations(invalid)

    def test_specialized_profile_injects_only_spec_and_audit(self):
        profile=ROOT/"profiles"/"local-review-specialized.json"
        team=load_team(profile)
        class Sim(FakeClient):
            def models(self):
                return [r["model"] for r in team["reviewers"]]+[team["coordinator"]["model"]]
            def complete(self,model,system,payload):
                for skill in FOUNDATION_IDS:
                    assert "Skill: "+skill in system
                for skill in ("requirements-analysis","difficulty-assessment"):
                    assert ("Skill: "+skill in system) == (len(self.calls) in (0,6))
                return super().complete(model,system,payload)
        client=Sim()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            inp=root/"input.txt"; inp.write_text("fixture",encoding="utf-8")
            out=root/"out.json"
            with patch("review.LocalClient",return_value=client):
                self.assertEqual(main(["--team",str(profile),"--input",str(inp),"--output",str(out),"--independent-content"]),0)
            report=json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(len(report["specialization_manifest"]),2)
            self.assertEqual(len(report["foundation_manifest"]),6)
            self.assertEqual(len(client.calls),7)

    def test_full_reviewer_profile_roles_and_version(self):
        team=load_team(ROOT/"profiles"/"local-review-reviewers.json")
        texts, manifest=load_specializations(team["specializations"],profile_version=4)
        self.assertEqual(len(manifest),7)
        self.assertEqual(texts["coordinator"],"")
        for role, ids in REVIEWER_SPECIALIZATION_IDS.items():
            self.assertEqual([m["id"] for m in manifest if m["role"]==role],list(ids))
            for sid in ids:
                self.assertIn("Skill: "+sid,texts[role])
        with self.assertRaises(ValueError):
            load_specializations(team["specializations"],profile_version=3)
        invalid=copy.deepcopy(team["specializations"])
        invalid["implementation"].reverse()
        with self.assertRaises(ValueError):
            load_specializations(invalid,profile_version=4)

    def test_full_reviewer_profile_scoped_injection(self):
        profile=ROOT/"profiles"/"local-review-reviewers.json"
        team=load_team(profile)
        roles=("specification","coordinator","implementation","coordinator",
               "verification","coordinator","specification")
        class Sim(FakeClient):
            def models(self):
                return [r["model"] for r in team["reviewers"]]+[team["coordinator"]["model"]]
            def complete(self,model,system,payload):
                for sid in FOUNDATION_IDS:
                    assert "Skill: "+sid in system
                for role, ids in REVIEWER_SPECIALIZATION_IDS.items():
                    for sid in ids:
                        assert ("Skill: "+sid in system)==(role==roles[len(self.calls)])
                return super().complete(model,system,payload)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            inp=root/"input.txt"; inp.write_text("fixture",encoding="utf-8")
            out=root/"out.json"
            with patch("review.LocalClient",return_value=Sim()):
                self.assertEqual(main(["--team",str(profile),"--input",str(inp),"--output",str(out),"--independent-content"]),0)
            report=json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(len(report["specialization_manifest"]),7)
            self.assertEqual(len(report["foundation_manifest"]),6)
            self.assertEqual(len(report["call_trace"]),7)

    def test_full_team_profile_scoped_injection(self):
        profile=ROOT/"profiles"/"local-review-full.json"
        team=load_team(profile)
        texts, manifest=load_specializations(team["specializations"],profile_version=5)
        self.assertEqual(len(manifest),10)
        self.assertEqual([m["id"] for m in manifest if m["role"]=="coordinator"],
                         list(FULL_SPECIALIZATION_IDS["coordinator"]))
        with self.assertRaises(ValueError):
            load_specializations(team["specializations"],profile_version=4)
        roles=("specification","coordinator","implementation","coordinator",
               "verification","coordinator","specification")
        class Sim(FakeClient):
            def models(self):
                return [r["model"] for r in team["reviewers"]]+[team["coordinator"]["model"]]
            def complete(self,model,system,payload):
                for sid in FOUNDATION_IDS:
                    assert "Skill: "+sid in system
                for role, ids in FULL_SPECIALIZATION_IDS.items():
                    for sid in ids:
                        assert ("Skill: "+sid in system)==(role==roles[len(self.calls)])
                return super().complete(model,system,payload)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            inp=root/"input.txt"; inp.write_text("fixture",encoding="utf-8")
            out=root/"out.json"
            with patch("review.LocalClient",return_value=Sim()):
                self.assertEqual(main(["--team",str(profile),"--input",str(inp),"--output",str(out),"--independent-content"]),0)
            report=json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(len(report["specialization_manifest"]),10)
            self.assertEqual(len(report["foundation_manifest"]),6)
            self.assertEqual(len(report["call_trace"]),7)

if __name__ == "__main__":
    unittest.main()
