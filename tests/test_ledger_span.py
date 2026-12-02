import json
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

from conductor_orca import ledger_span


class StateWriteBoundaryTest(unittest.TestCase):
    """The exporter state file is replaced atomically through a temporary file. A symlink planted at the old,
    predictable temporary name must not redirect the write. Disposable synthetic fixtures only."""

    def setUp(self):
        self.directory = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.directory, ignore_errors=True)
        self.outside = os.path.join(self.directory, "outside", "victim.txt")
        os.makedirs(os.path.dirname(self.outside))
        with open(self.outside, "w") as handle:
            handle.write("outside data\n")
        os.chmod(self.outside, 0o600)
        self.path = os.path.join(self.directory, "state", "sent.json")
        os.makedirs(os.path.dirname(self.path))

    def test_a_planted_link_at_the_old_temporary_name_does_not_redirect_the_write(self):
        os.symlink(self.outside, "%s.%d.tmp" % (self.path, os.getpid()))
        ledger_span._save_state(self.path, {"a", "b"})
        with open(self.outside) as handle:
            self.assertEqual(handle.read(), "outside data\n")
        self.assertEqual(os.stat(self.outside).st_mode & 0o777, 0o600)
        with open(self.path) as handle:
            self.assertEqual(json.load(handle)["sent"], ["a", "b"])

    def test_the_state_file_keeps_the_mode_a_plain_open_gave_it(self):
        old = os.umask(0o022)
        try:
            ledger_span._save_state(self.path, {"a"})
        finally:
            os.umask(old)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o644)

    def test_a_failed_replace_leaves_no_temporary_file(self):
        with mock.patch.object(ledger_span.os, "replace", side_effect=OSError("injected failure")):
            with self.assertRaises(OSError):
                ledger_span._save_state(self.path, {"a"})
        self.assertEqual(os.listdir(os.path.dirname(self.path)), [])


class LedgerSpanTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp()
        self.ledger = os.path.join(self.directory, "orca-ledger.jsonl")
        self.results = os.path.join(self.directory, "ledger", "*", "result.json")
        self.state = os.path.join(self.directory, "state.json")
        with open(self.ledger, "w") as handle:
            handle.write(json.dumps({"id": "orca-1", "profile": "personal", "status": "ok", "model": "small"}) + "\n")
            handle.write("not json\n")
        path = os.path.join(self.directory, "ledger", "run-1")
        os.makedirs(path)
        with open(os.path.join(path, "result.json"), "w") as handle:
            json.dump({"id": "run-1", "role": "implement", "status": "ok",
                       "resolved_models": ["openai-codex/test"], "provider_slot": "openai-codex",
                       "usage": {"input": 12, "output": 3}, "duration_s": 1.5,
                       "final_text": "must not be emitted"}, handle)
        self.calls = []

    def emitter(self, name, attributes, **kwargs):
        self.calls.append((name, attributes, kwargs))
        return True

    def test_exports_each_record_without_content_and_remembers_success(self):
        result = ledger_span.export(self.ledger, self.results, self.state, emitter=self.emitter)
        self.assertEqual(result["exported"], 2)
        self.assertEqual(len(self.calls), 2)
        attrs = self.calls[1][1]
        self.assertEqual(attrs["gen_ai.request.model"], "openai-codex/test")
        self.assertEqual(attrs["gen_ai.usage.input_tokens"], 12)
        self.assertNotIn("final_text", json.dumps(attrs))
        self.calls.clear()
        again = ledger_span.export(self.ledger, self.results, self.state, emitter=self.emitter)
        self.assertEqual((again["exported"], again["skipped"], again["failed"], again["error"]), (0, 2, 0, None))
        self.assertEqual(self.calls, [])

    def test_failed_send_is_not_marked_and_retries(self):
        failed = ledger_span.export(self.ledger, self.results, self.state, emitter=lambda *a, **k: False)
        self.assertEqual(failed["failed"], 2)
        self.assertEqual(json.load(open(self.state))["sent"], [])
        retry = ledger_span.export(self.ledger, self.results, self.state, emitter=self.emitter)
        self.assertEqual(retry["exported"], 2)

    def test_non_writable_checkpoint_is_detected_before_any_send(self):
        bad_state = os.path.join(self.directory, "state-as-dir")
        os.makedirs(bad_state)  # os.replace onto a directory fails
        result = ledger_span.export(self.ledger, self.results, bad_state, emitter=self.emitter)
        self.assertEqual(self.calls, [])
        self.assertEqual(result["exported"], 0)
        self.assertFalse(result["state_saved"])
        self.assertIn("not writable", result["error"])

    def test_save_failure_after_acceptance_reports_structured_partial_progress(self):
        real_save = ledger_span._save_state
        calls = {"n": 0}

        def flaky(path, sent):
            calls["n"] += 1
            if calls["n"] > 1:  # preflight succeeds, the post-send checkpoint fails
                raise OSError(28, "No space left on device")
            return real_save(path, sent)

        with mock.patch.object(ledger_span, "_save_state", flaky):
            result = ledger_span.export(self.ledger, self.results, self.state, emitter=self.emitter)
        self.assertEqual((result["exported"], result["unsaved"], result["state_saved"]), (2, 2, False))
        self.assertIn("after accepted spans", result["error"])
        # retryable: nothing was recorded, so the next run sends them again with the same span ids
        first_ids = [(c[2]["trace_id"], c[2]["span_id"]) for c in self.calls]
        self.calls.clear()
        retry = ledger_span.export(self.ledger, self.results, self.state, emitter=self.emitter)
        self.assertEqual(retry["exported"], 2)
        self.assertEqual(first_ids, [(c[2]["trace_id"], c[2]["span_id"]) for c in self.calls])

    def test_concurrent_exporters_are_serialized(self):
        active = []
        overlap = []
        gate = threading.Lock()

        def slow(name, attributes, **kwargs):
            with gate:
                active.append(1)
                overlap.append(len(active))
            time.sleep(0.05)
            with gate:
                active.pop()
            return True

        results = []
        threads = [threading.Thread(target=lambda: results.append(
            ledger_span.export(self.ledger, self.results, self.state, emitter=slow))) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(max(overlap), 1)
        self.assertEqual(sorted(r["exported"] for r in results), [0, 0, 2])

    def test_lock_timeout_is_reported_not_raised(self):
        with ledger_span._StateLock(self.state):
            result = ledger_span.export(self.ledger, self.results, self.state, emitter=self.emitter, lock_wait_s=0.1)
        self.assertEqual(self.calls, [])
        self.assertIn("lock", result["error"])

    def test_cli_exit_code_signals_partial_progress(self):
        bad_state = os.path.join(self.directory, "state-as-dir")
        os.makedirs(bad_state)
        with mock.patch("builtins.print"):
            self.assertEqual(ledger_span.main(["--ledger", self.ledger, "--results", self.results,
                                               "--state", bad_state, "--endpoint", "http://127.0.0.1:4318/v1/traces"]), 2)


if __name__ == "__main__":
    unittest.main()
