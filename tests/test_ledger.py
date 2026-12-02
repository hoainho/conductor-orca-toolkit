import json
import os
import subprocess
import tempfile
import unittest

from conductor_orca import ledger
from tests.o2_fixtures import OMP_CONFIG


RECORD = {
    "ts": "2026-11-23T12:00:00Z", "company": "personal", "item": "1", "dispatch": "d1",
    "role": "implement", "model_requested": "@implement", "model_actual": "devin/claude-sonnet-5-5:high",
    "provider": "devin", "attempt": 1, "outcome": "accepted",
}


class LedgerAppendTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.policy = os.path.join(self.d, "policy")
        os.makedirs(self.policy)
        with open(os.path.join(self.policy, "playbook.md"), "w") as f:
            f.write("# Company bot playbook (v7, 2026-11-23)\n")
        subprocess.run(["git", "init", "-q", "-b", "main", self.policy], check=True)
        subprocess.run(["git", "-C", self.policy, "add", "."], check=True)
        subprocess.run(["git", "-C", self.policy, "-c", "user.name=Test", "-c", "user.email=t@t",
                        "commit", "-qm", "policy"], check=True)
        self.path = os.path.join(self.d, "out", "ledger.jsonl")

    def test_stamps_provenance_validates_and_appends_one_line(self):
        out = ledger.append_record(RECORD, self.path, self.policy, OMP_CONFIG)
        self.assertEqual(out["schema_version"], 1)
        self.assertEqual(out["playbook_version"], "v7")
        self.assertEqual(len(out["policy_commit"]), 40)
        self.assertEqual(len(out["model_roles_hash"]), 64)
        with open(self.path) as f:
            self.assertEqual(json.loads(f.read()), out)

    def test_invalid_record_is_not_appended(self):
        bad = dict(RECORD)
        bad.pop("outcome")
        with self.assertRaises(ledger.LedgerError):
            ledger.append_record(bad, self.path, self.policy, OMP_CONFIG)
        self.assertFalse(os.path.exists(self.path))


if __name__ == "__main__":
    unittest.main()
