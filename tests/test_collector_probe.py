"""Collector policy test: runs the shipped Collector image as a disposable local container.

Opt-in (needs Docker and the pinned image): O1_DOCKER_TESTS=1 python3 -I -m unittest discover -s tests -t .
"""
import os
import shutil
import unittest

from ops.observability import collector_probe

ENABLED = os.environ.get("O1_DOCKER_TESTS") == "1" and shutil.which("docker")


@unittest.skipUnless(ENABLED, "set O1_DOCKER_TESTS=1 (needs docker + otel-collector-contrib image)")
class CollectorPolicyTest(unittest.TestCase):
    def test_policy_holds_end_to_end(self):
        known = "personal|client-a"
        spans, cases, _ = collector_probe.run(os.path.join(collector_probe.HERE, "otel-collector.yaml"), collector_probe.IMAGE, known)
        failed = [r for r in collector_probe.check(spans, cases, known) if not r[2]]
        self.assertEqual(failed, [])


if __name__ == "__main__":
    unittest.main()
