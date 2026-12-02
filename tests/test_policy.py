import json
import os
import tempfile
import unittest

from conductor_orca import policy
from tests.o2_fixtures import ALIASES, OMP_CONFIG, PROFILE, PROVIDERS, clone


class PolicyCheckTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.d, "profiles"))
        self.write("providers.json", PROVIDERS)
        self.write("aliases.json", ALIASES)
        self.write("profiles/personal.json", PROFILE)
        with open(os.path.join(self.d, "playbook.md"), "w") as f:
            f.write("# Company bot playbook (v2, 2026-11-23)\n")

    def write(self, rel, value):
        with open(os.path.join(self.d, rel), "w") as f:
            json.dump(value, f)

    def errors(self, omp=None):
        return policy.check_policy(self.d, omp_config=omp or OMP_CONFIG)["errors"]

    def test_valid_policy_passes(self):
        self.assertEqual(self.errors(), [])

    def limits(self, **limits):
        providers = clone(PROVIDERS)
        providers["limits"] = limits
        self.write("providers.json", providers)
        return self.errors()

    def test_zero_limits_are_the_supported_unlimited_setting(self):
        self.assertEqual(self.limits(max_workers_total=0, max_workers_per_provider=0), [])
        self.assertEqual(self.limits(max_workers_total=0, max_workers_per_provider=2), [])
        self.assertEqual(self.limits(max_workers_total=4, max_workers_per_provider=0), [])

    def test_negative_or_malformed_limits_are_a_schema_error(self):
        for bad in (-1, True, 1.5, "0", None):
            for key in ("max_workers_total", "max_workers_per_provider"):
                with self.subTest(key=key, value=bad):
                    other = {"max_workers_total": 0, "max_workers_per_provider": 0}
                    other[key] = bad
                    errors = self.limits(**other)
                    self.assertTrue(any(e["code"] == "schema" and key in e["message"] for e in errors), errors)

    def test_missing_limits_stay_a_schema_error(self):
        errors = self.limits(max_workers_total=0)
        self.assertTrue(any(e["code"] == "schema" and "max_workers_per_provider" in e["message"] for e in errors), errors)

    def test_alias_owned_by_two_profiles_fails(self):
        aliases = clone(ALIASES)
        aliases["profiles"]["other"] = clone(aliases["profiles"]["personal"])
        aliases["profiles"]["other"]["bot"] = "Other"
        self.write("aliases.json", aliases)
        self.assertTrue(any(e["code"] == "alias_multiple_owners" for e in self.errors()))

    def test_required_role_must_route_to_allowed_capable_provider(self):
        providers = clone(PROVIDERS)
        providers["providers"]["devin"]["allowed_roles"].remove("implement")
        self.write("providers.json", providers)
        self.assertTrue(any(e["code"] == "provider_role_forbidden" for e in self.errors()))

    def test_minimax_cannot_serve_non_chore_role(self):
        omp = clone(OMP_CONFIG)
        omp["modelRoles"]["implement"] = "minimax-code/MiniMax-M3.1-Flash:high"
        self.assertTrue(any(e["code"] == "minimax_non_chore" for e in self.errors(omp)))

    def test_minimax_cannot_be_a_generic_fallback(self):
        omp = clone(OMP_CONFIG)
        omp["retry"]["fallbackChains"]["devin/*"].append("minimax-code/MiniMax-M3.1-Flash:high")
        self.assertTrue(any(e["code"] == "minimax_fallback" for e in self.errors(omp)))

    def test_schema_error_is_reported(self):
        profile = clone(PROFILE)
        profile.pop("schema_version")
        self.write("profiles/personal.json", profile)
        self.assertTrue(any(e["code"] == "schema" for e in self.errors()))


if __name__ == "__main__":
    unittest.main()
