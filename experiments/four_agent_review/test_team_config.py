import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from team_config import load_team
from review import main
from test_review import FakeClient

PROFILE = Path(__file__).parent / "profiles" / "local-review.json"

class ProfileTests(unittest.TestCase):
    def test_example_profile(self):
        profile = load_team(PROFILE)
        self.assertEqual(len(profile["reviewers"]), 3)
        self.assertEqual(profile["coordinator"]["model"], "qwen/qwen3-14b")
    def test_invalid_fields(self):
        base = load_team(PROFILE)
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)/"team.json"
            for mutate in (lambda d: d.update(version=True),
                           lambda d: d.update(managed_models=True),
                           lambda d: d["reviewers"][0].update(role="verification"),
                           lambda d: d["inference"].update(max_tokens=10000),
                           lambda d: d["inference"].update(temperature=float("nan"))):
                data = copy.deepcopy(base)
                mutate(data)
                p.write_text(json.dumps(data),encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_team(p)
    def test_validate_profile_no_network(self):
        with patch("review.LocalClient", side_effect=AssertionError("network setup forbidden")):
            with patch("builtins.print"):
                self.assertEqual(main(["--team",str(PROFILE),"--validate-team"]), 0)
    def test_profile_execution_preserves_snapshot_and_roles(self):
        team = load_team(PROFILE)
        team["reviewers"][0]["criteria"] = "Profile-specific criteria"
        class Sim(FakeClient):
            def models(self):
                return [r["model"] for r in team["reviewers"]]+[team["coordinator"]["model"]]
            def complete(self,model,system,payload):
                if not self.calls:
                    assert "Profile-specific criteria" in system
                return super().complete(model,system,payload)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            p=root/"team.json"; p.write_text(json.dumps(team),encoding="utf-8")
            inp=root/"input.txt"; inp.write_text("fixture",encoding="utf-8")
            out=root/"out.json"
            with patch("review.LocalClient",return_value=Sim()):
                code=main(["--team",str(p),"--input",str(inp),"--output",str(out),"--independent-content"])
            self.assertEqual(code,0)
            report=json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(report["team_profile"],team)
            self.assertEqual(report["distinct_reviewer_models"],3)
    def test_conflicting_cli_flags_rejected(self):
        with self.assertRaises(SystemExit):
            main(["--team",str(PROFILE),"--coordinator","a","--validate-team"])

if __name__ == "__main__":
    unittest.main()
