import json
import os
import tempfile
import unittest

from conductor_orca import profiles
from tests.o2_fixtures import ALIASES


class NewProfileTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.policy = os.path.join(self.d, "policy")
        os.makedirs(os.path.join(self.policy, "profiles"))
        with open(os.path.join(self.policy, "aliases.json"), "w") as f:
            json.dump(ALIASES, f)
        self.root = os.path.join(self.d, "company-root")

    def test_dry_run_reports_without_writing(self):
        plan = profiles.new_profile("acme", "Ada", self.root, self.policy, apply=False)
        self.assertFalse(os.path.exists(os.path.join(self.policy, "profiles", "acme.json")))
        self.assertFalse(os.path.exists(self.root))
        self.assertIn("orca bot create --offer", plan["commands"][1])
        self.assertIn(self.root, plan["commands"][0])

    def test_apply_writes_profile_null_alias_and_root_only(self):
        profiles.new_profile("acme", "Ada", self.root, self.policy, apply=True)
        with open(os.path.join(self.policy, "profiles", "acme.json")) as f:
            profile = json.load(f)
        with open(os.path.join(self.policy, "aliases.json")) as f:
            aliases = json.load(f)
        self.assertEqual(profile["schema_version"], 1)
        self.assertEqual(profile["providers_allowed"], None)
        self.assertEqual(aliases["profiles"]["acme"]["git_emails"], None)
        self.assertTrue(os.path.isdir(self.root))

    def test_existing_profile_is_never_overwritten(self):
        path = os.path.join(self.policy, "profiles", "acme.json")
        with open(path, "w") as f:
            f.write("keep")
        with self.assertRaises(profiles.ProfileError):
            profiles.new_profile("acme", "Ada", self.root, self.policy, apply=True)
        with open(path) as f:
            self.assertEqual(f.read(), "keep")


if __name__ == "__main__":
    unittest.main()
