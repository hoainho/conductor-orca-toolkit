import unittest

from conductor_orca import picker
from tests.o2_fixtures import OMP_CONFIG, PROFILE, PROVIDERS, clone, usage


class PickTest(unittest.TestCase):
    def choose(self, role="implement", against=None, status=None, workers=None, conductor_running=None, quota=None,
               profile=None, providers=None, omp=None):
        return picker.choose(
            profile or PROFILE, role, against=against, providers=providers or PROVIDERS,
            omp_config=omp or OMP_CONFIG, status=status or {"blocked": []}, workers=workers or [],
            conductor_running=conductor_running or [],
            usage=quota or usage(("devin", .5, 2000), ("openai-codex", .8, 3000),
                                 ("anthropic", .7, 1000), ("minimax-code", .9, 4000)),
        )

    def test_prefers_more_remaining_quota_then_earlier_reset(self):
        got = self.choose(quota=usage(("devin", .4, 1000), ("openai-codex", .8, 3000),
                                      ("anthropic", .8, 2000)))
        self.assertEqual(got["selector"], "anthropic/claude-sonnet-5-5:high")
        self.assertIn("remaining=0.800", got["reasons"][-1])

    def test_independence_is_model_vendor_not_access_provider(self):
        # devin/gpt-* is OpenAI, so openai-codex/gpt-* is not independent; Claude is.
        got = self.choose(role="review", against="devin/gpt-6-2-sol:high")
        self.assertEqual(got["vendor"], "anthropic")
        rejected = {x["selector"]: x["reason"] for x in got["considered"] if not x["allowed"]}
        self.assertIn("same model vendor", rejected["openai-codex/gpt-6-astra:high"])

    def test_review_and_verify_require_actual_implementer_model(self):
        for role in ("review", "verify"):
            with self.subTest(role=role), self.assertRaisesRegex(
                    picker.NoChoiceError, "actual implementer model"):
                self.choose(role=role)

    def test_actual_implementer_model_must_be_one_recognized_selector(self):
        for against in ("devin", "devin/not-a-real-model:high",
                        "devin/gpt-6-2-sol:high,anthropic/claude-sonnet-5-5:high"):
            with self.subTest(against=against), self.assertRaisesRegex(
                    picker.NoChoiceError, "recognized actual implementer model"):
                self.choose(role="review", against=against)

    def test_blocked_and_exhausted_providers_are_skipped(self):
        got = self.choose(status={"blocked": [{"provider": "openai-codex", "expired": False}]},
                          quota=usage(("devin", 0, 1000), ("openai-codex", 1, 1000),
                                      ("anthropic", .2, 1000)))
        self.assertEqual(got["provider"], "anthropic")

    def test_total_capacity_is_exit_three_condition(self):
        with self.assertRaises(picker.CapacityError):
            self.choose(workers=[{"status": "running", "provider": "devin"}] * 4)

    def test_provider_capacity_uses_orca_plus_conductor_counts(self):
        with self.assertRaises(picker.CapacityError):
            self.choose(profile=dict(PROFILE, providers_allowed=["devin"]),
                        workers=[{"status": "running", "provider": "devin"}],
                        conductor_running=[{"provider": "devin"}])

    def test_minimax_is_only_eligible_for_chore(self):
        omp = clone(OMP_CONFIG)
        omp["modelRoles"]["implement"] = "minimax-code/MiniMax-M3.1-Flash:high"
        with self.assertRaises(picker.NoChoiceError):
            self.choose(omp=omp, profile=dict(PROFILE, providers_allowed=["minimax-code"]))

    def test_vendor_mapping_for_devin_openai_selector(self):
        self.assertEqual(picker.vendor_of("devin/gpt-6-2-sol:high"), "openai")


class ZeroLimitsTest(unittest.TestCase):
    """0 is the supported "no count cap" value; positive caps still refuse; anything malformed is refused, not coerced."""

    choose = PickTest.choose

    def with_limits(self, **limits):
        providers = clone(PROVIDERS)
        providers["limits"] = limits
        return providers

    def test_zero_caps_disable_both_count_comparisons(self):
        busy = [{"status": "running", "provider": "devin"}] * 9
        got = self.choose(providers=self.with_limits(max_workers_total=0, max_workers_per_provider=0), workers=busy,
                          conductor_running=[{"provider": "devin"}] * 3,
                          quota=usage(("devin", .9, 1000), ("openai-codex", .5, 3000), ("anthropic", .5, 2000)))
        self.assertEqual(got["selector"], "devin/claude-sonnet-5-5:high")  # 12 busy devin workers, still chosen

    def test_a_missing_cap_keeps_reading_as_unlimited(self):
        got = self.choose(providers=self.with_limits(), workers=[{"status": "running", "provider": "devin"}] * 9)
        self.assertTrue(got["allowed"])

    def test_a_positive_total_cap_still_refuses_when_reached(self):
        with self.assertRaises(picker.CapacityError):
            self.choose(providers=self.with_limits(max_workers_total=2, max_workers_per_provider=0),
                        workers=[{"status": "running", "provider": "devin"}] * 2)

    def test_a_positive_per_provider_cap_still_refuses_when_reached_for_every_candidate(self):
        with self.assertRaises(picker.CapacityError):
            self.choose(providers=self.with_limits(max_workers_total=0, max_workers_per_provider=1),
                        profile=dict(PROFILE, providers_allowed=["devin"]),
                        workers=[{"status": "running", "provider": "devin"}])

    def test_malformed_or_negative_caps_are_refused_not_coerced(self):
        for key in ("max_workers_total", "max_workers_per_provider"):
            for bad in (-1, True, False, 1.5, "2", None, [1]):
                with self.subTest(key=key, value=bad), self.assertRaisesRegex(picker.NoChoiceError, key):
                    other = {k: 0 for k in ("max_workers_total", "max_workers_per_provider")}
                    other[key] = bad
                    self.choose(providers=self.with_limits(**other))


if __name__ == "__main__":
    unittest.main()
