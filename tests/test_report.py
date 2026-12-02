import os
import subprocess
import tempfile
import unittest

from conductor_orca import report


SPEC = {
    "schema_version": 1, "task": "gate", "profile": "personal", "repo": "toolkit", "role": "implement",
    "budget": {"max_cost_usd": 2, "max_time": "30m"}, "files_in_scope": ["src/a.py", "tests/test_a.py"],
    "criteria": [
        {"id": "C1", "text": "unit works", "level": "unit", "test": "python -m unittest"},
        {"id": "C2", "text": "flow works", "level": "e2e", "test": "browser test"},
    ],
    "context_pack": "none", "rules": ["test first"],
}


def good_report():
    return {
        "schema_version": 1, "result": "done",
        "criteria": [
            {"id": "C1", "status": "met", "red": {"cmd": "unit", "exit": 1},
             "green": {"cmd": "unit", "exit": 0}},
            {"id": "C2", "status": "met", "e2e": {"script": "flow", "exit": 0, "screens": []}},
        ],
        "files_changed": ["src/a.py", "tests/test_a.py"], "tests_added": 1, "tests_removed": 0,
        "risks": [], "nano_brain_queries": 1,
    }


class ReportCheckTest(unittest.TestCase):
    def make_repo(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        subprocess.run(["git", "init", "-q", "-b", "main", temp.name], check=True)
        os.makedirs(os.path.join(temp.name, "src"))
        with open(os.path.join(temp.name, "src", "a.py"), "w") as f:
            f.write("VALUE = 1\n")
        subprocess.run(["git", "-C", temp.name, "add", "."], check=True)
        subprocess.run(["git", "-C", temp.name, "-c", "user.name=Test", "-c", "user.email=t@t",
                        "commit", "-qm", "base"], check=True)
        base = subprocess.check_output(["git", "-C", temp.name, "rev-parse", "HEAD"], text=True).strip()
        return temp.name, base

    def test_complete_report_passes(self):
        self.assertEqual(report.check_report(good_report(), SPEC)["errors"], [])

    def test_every_criterion_must_be_present_once_and_met(self):
        value = good_report()
        value["criteria"] = [value["criteria"][0], value["criteria"][0]]
        codes = [e["code"] for e in report.check_report(value, SPEC)["errors"]]
        self.assertIn("criterion_duplicate", codes)
        self.assertIn("criterion_missing", codes)

    def test_unit_requires_real_red_and_green_exit_codes(self):
        value = good_report()
        value["criteria"][0]["red"]["exit"] = 0
        value["criteria"][0]["green"]["exit"] = 2
        codes = [e["code"] for e in report.check_report(value, SPEC)["errors"]]
        self.assertIn("red_not_failing", codes)
        self.assertIn("green_not_passing", codes)

    def test_scope_and_removed_tests_are_hard_failures(self):
        value = good_report()
        value["files_changed"].append("secrets.txt")
        value["tests_removed"] = 1
        codes = [e["code"] for e in report.check_report(value, SPEC)["errors"]]
        self.assertIn("file_out_of_scope", codes)
        self.assertIn("tests_removed", codes)

    def test_worktree_diff_detects_test_weakening(self):
        d = tempfile.mkdtemp()
        subprocess.run(["git", "init", "-q", "-b", "main", d], check=True)
        os.makedirs(os.path.join(d, "tests"))
        with open(os.path.join(d, "tests", "test_a.py"), "w") as f:
            f.write("def test_a():\n    assert 1 == 1\n")
        subprocess.run(["git", "-C", d, "add", "."], check=True)
        subprocess.run(["git", "-C", d, "-c", "user.name=Test", "-c", "user.email=t@t", "commit", "-qm", "base"], check=True)
        base = subprocess.check_output(["git", "-C", d, "rev-parse", "HEAD"], text=True).strip()
        with open(os.path.join(d, "tests", "test_a.py"), "w") as f:
            f.write("def test_a():\n    pass\n")
        result = report.check_report(good_report(), SPEC, worktree=d, base=base)
        self.assertTrue(any(e["code"] == "test_weakening" for e in result["errors"]), result)

    def test_actual_committed_change_outside_scope_is_rejected_when_report_omits_it(self):
        worktree, base = self.make_repo()
        with open(os.path.join(worktree, "secrets.txt"), "w") as f:
            f.write("not in scope\n")
        subprocess.run(["git", "-C", worktree, "add", "secrets.txt"], check=True)
        subprocess.run(["git", "-C", worktree, "-c", "user.name=Test", "-c", "user.email=t@t",
                        "commit", "-qm", "out-of-scope"], check=True)

        result = report.check_report(good_report(), SPEC, worktree=worktree, base=base)
        actual_scope_errors = [e for e in result["errors"]
                               if e["code"] == "file_out_of_scope" and e.get("path") == "secrets.txt"]
        self.assertEqual(len(actual_scope_errors), 1, result)
        self.assertIn("file_not_reported", [e["code"] for e in result["errors"]])

    def test_actual_untracked_change_outside_scope_is_rejected(self):
        worktree, base = self.make_repo()
        with open(os.path.join(worktree, "untracked-secret.txt"), "w") as f:
            f.write("not in scope\n")

        result = report.check_report(good_report(), SPEC, worktree=worktree, base=base)

        actual_scope_errors = [e for e in result["errors"]
                               if e["code"] == "file_out_of_scope"
                               and e.get("path") == "untracked-secret.txt"
                               and e.get("source") == "git"]
        self.assertEqual(len(actual_scope_errors), 1, result)

    def test_untracked_test_is_quality_checked_without_touching_index(self):
        worktree, base = self.make_repo()
        with open(os.path.join(worktree, "src", "a.py"), "w") as f:
            f.write("VALUE = 2\n")
        subprocess.run(["git", "-C", worktree, "add", "src/a.py"], check=True)
        os.makedirs(os.path.join(worktree, "tests"))
        with open(os.path.join(worktree, "tests", "test_a.py"), "w") as f:
            f.write("import unittest\n\n@unittest.skip('later')\ndef test_a():\n    assert True\n")
        with open(os.path.join(worktree, ".git", "index"), "rb") as f:
            index_before = f.read()

        result = report.check_report(good_report(), SPEC, worktree=worktree, base=base)

        with open(os.path.join(worktree, ".git", "index"), "rb") as f:
            self.assertEqual(f.read(), index_before)
        self.assertIn({"kind": "skip_or_only_added", "path": "tests/test_a.py", "count": 1},
                      result["quality_flags"])


if __name__ == "__main__":
    unittest.main()
