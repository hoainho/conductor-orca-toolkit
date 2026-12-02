"""Static regression checks for the generated Collector policy (no Docker needed)."""
import os
import re
import unittest

from ops.observability import collector_probe, render_collector_config as r

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = open(os.path.join(r.HERE, "otel-collector.yaml")).read()
COMPOSE = open(os.path.join(r.HERE, "docker-compose.yml")).read()
DOCS = open(os.path.join(ROOT, "docs", "observability.md")).read()


class CollectorConfigTest(unittest.TestCase):
    def test_generated_files_are_current(self):
        self.assertEqual(CONFIG, r.render())
        self.assertIn(r.docs_fragment(), DOCS)

    def test_every_retained_field_has_a_value_rule(self):
        for key in r.NUMBERS + r.BOOLEANS + r.STATUS_CODES + list(r.STRINGS):
            with self.subTest(key=key):
                self.assertIn('span.attributes["%s"]' % key, CONFIG)
        self.assertEqual(len(set(r.NUMBERS)), len(r.NUMBERS))

    def test_no_truncation_no_scope_exception_links_removed(self):
        self.assertNotIn("truncate_all", CONFIG)
        self.assertNotIn("claude_code.tracing", CONFIG)
        self.assertNotIn("instrumentation_scope", CONFIG)
        self.assertIn("set(span.links, nil)", CONFIG)
        self.assertIn("Len(links) > 0", CONFIG)  # fail-closed backstop

    def test_statements_avoid_escape_ambiguity(self):
        for statement in r.span_statements() + r.resource_statements():
            self.assertNotIn("\\", statement)
            self.assertNotIn("'", statement)

    def test_identity_and_content_keys_are_not_allowlisted(self):
        retained = set(r.NUMBERS + r.BOOLEANS + r.STATUS_CODES + list(r.STRINGS))
        for key in ("user.email", "user.id", "session.id", "organization.id", "gen_ai.conversation.id", "request_id",
                    "gen_ai.input.messages", "gen_ai.output.messages", "input.value", "output.value", "user_prompt",
                    "conductor.answers", "conductor.profile", "cwd", "server.address", "code.file.path"):
            self.assertNotIn(key, retained)

    def test_string_rules_reject_sentences_and_accept_known_values(self):
        sentence = "Please summarize the notes"
        for key, pattern in r.STRINGS.items():
            with self.subTest(key=key):
                self.assertIsNone(re.search(pattern, sentence), key)
        self.assertTrue(re.match(r.STRINGS["gen_ai.request.model"], "MiniMax-M3.1-Flash"))
        self.assertTrue(re.match(r.STRINGS["gen_ai.request.model"], "claude-haiku-5-5"))
        self.assertTrue(re.match(r.STRINGS["stop_reason"], "end_turn"))
        self.assertTrue(re.match("^(%s)$" % r.SAFE_NAMES, "claude_code.llm_request"))
        self.assertIsNone(re.match("^(%s)$" % r.SAFE_NAMES, "claude_code.tool.SYNTHPAYLOAD"))

    def test_collector_image_is_pinned_consistently_and_new_enough_for_link_stripping(self):
        match = re.search(r"image: (otel/opentelemetry-collector-contrib:(\d+)\.(\d+)\.(\d+)@sha256:[0-9a-f]{64})", COMPOSE)
        self.assertIsNotNone(match, "compose must pin the collector by version and digest")
        self.assertEqual(match.group(1), collector_probe.IMAGE)
        self.assertGreaterEqual((int(match.group(2)), int(match.group(3)), int(match.group(4))), (0, 165, 0))
        self.assertNotIn("0.120", COMPOSE + CONFIG + DOCS)


if __name__ == "__main__":
    unittest.main()
