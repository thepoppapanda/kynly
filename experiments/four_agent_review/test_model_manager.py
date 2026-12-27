import json
import tempfile
from pathlib import Path
import unittest
from model_manager import ManagedClient

class FakeCLI:
    def __init__(self):
        self.residents = []
        self.commands = []
    def __call__(self, args, timeout=60):
        self.commands.append(args)
        if args[0] == "ps":
            return json.dumps(self.residents)
        if args[0] == "ls":
            return json.dumps([{"modelKey":"a"},{"modelKey":"b"}])
        if args[0] == "load":
            self.residents.append({"modelKey":args[1], "identifier":args[3], "status":"idle"})
        if args[0] == "unload":
            self.residents = [r for r in self.residents if r["identifier"] != args[1]]
        return ""

class FakeAPI:
    def __init__(self, cli):
        self.cli = cli
    def models(self):
        return [r["identifier"] for r in self.cli.residents]
    def complete(self, alias, *_):
        return alias

class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.cli = FakeCLI()
        self.lock = Path(self.temp.name)/"lock"
        self.manager = ManagedClient(FakeAPI(self.cli), ["a","b"], self.cli, self.lock)
    def test_switch_and_reuse_owned_model(self):
        with self.manager:
            first = self.manager.complete("a","",{})
            self.assertEqual(self.manager.complete("a","",{}), first)
            self.assertNotEqual(self.manager.complete("b","",{}), first)
        self.assertEqual(self.cli.residents, [])
        self.assertEqual([a[0] for a in self.cli.commands if a[0] in ("load","unload")],
                         ["load","unload","load","unload"])
        self.assertFalse(self.lock.exists())
    def test_refuses_existing_model(self):
        self.cli.residents = [{"identifier":"existing","modelKey":"a","status":"idle"}]
        with self.assertRaisesRegex(ValueError,"empty"):
            with self.manager:
                pass
        self.assertEqual(len(self.cli.residents), 1)
        self.assertFalse(self.lock.exists())
    def test_foreign_model_never_unloaded(self):
        with self.assertRaisesRegex(ValueError,"Unowned"):
            with self.manager:
                self.manager.complete("a","",{})
                self.cli.residents.append({"identifier":"foreign","modelKey":"b","status":"idle"})
                self.manager.complete("b","",{})
        self.assertEqual([r["identifier"] for r in self.cli.residents], ["foreign"])
    def test_busy_owned_model_not_unloaded(self):
        with self.assertRaisesRegex(ValueError,"not confirmed idle"):
            with self.manager:
                self.manager.complete("a","",{})
                self.cli.residents[0]["status"]="busy"
        self.assertEqual(len(self.cli.residents),1)
        self.assertFalse(self.lock.exists())
    def test_lock_refuses_second_run(self):
        self.lock.write_text("other")
        with self.assertRaisesRegex(ValueError,"lock exists"):
            with self.manager:
                pass
        self.assertEqual(self.lock.read_text(),"other")

if __name__ == "__main__":
    unittest.main()
