import json
import os
import tempfile
import unittest
from unittest import mock

from conductor_orca import jev
from tests.fakes import make_fake_conductor

Q = {"x": {"type": "choice", "criteria": {"yes": "y", "no": "n"}}, "s": {"type": "score", "criteria": ["a", "b"]}}


class JevAskTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.log = os.path.join(self.d, "sub", "judge.log")
        self.env = mock.patch.dict(os.environ, {"CONDUCTOR": make_fake_conductor(self.d), "JEV_LOG": self.log})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.telemetry = mock.patch("conductor_orca.jev.otel.emit_span")
        self.telemetry.start()
        self.addCleanup(self.telemetry.stop)

    def lines(self):
        return [json.loads(l) for l in open(self.log)]

    def test_logs_one_line_with_all_fields(self):
        with mock.patch("conductor_orca.jev.otel.emit_span") as emit:
            out = jev.ask(Q, {"t": 1}, profile="alpha", item="7", purpose="lane")
        self.assertEqual(out["answers"]["x"]["choice"], "yes")
        (e,) = self.lines()
        self.assertEqual({"schema_version", "ts", "profile", "item", "purpose", "questions", "answers", "confidence", "latency_s", "tokens"}, set(e) - {"error"})
        self.assertEqual(e["schema_version"], 1)
        self.assertEqual((e["profile"], e["item"], e["purpose"]), ("alpha", "7", "lane"))
        self.assertEqual(e["confidence"], {"x": 0.8, "s": 0.9})
        self.assertEqual(e["latency_s"], 0.25)
        self.assertEqual(e["tokens"], {"input": 10, "output": 2})
        self.assertEqual(e["questions"], Q)
        emit.assert_called_once()
        self.assertEqual(emit.call_args.args[0], "conductor.jev")
        self.assertEqual(emit.call_args.kwargs["profile"], "alpha")

    def test_span_is_metadata_only_for_every_profile(self):
        for profile in ("personal", "client-a"):
            with mock.patch("conductor_orca.jev.otel.emit_span") as emit:
                jev.ask(Q, profile=profile)
            attrs = emit.call_args.args[1]
            self.assertNotIn("conductor.answers", attrs)
            self.assertEqual(attrs["conductor.answer_count"], 2)
            self.assertEqual(attrs["conductor.confidence_min"], 0.8)
            self.assertAlmostEqual(attrs["conductor.confidence_mean"], 0.85)
            self.assertNotIn("conductor.confidence", attrs)
            self.assertNotIn("conductor.profile", attrs)  # profile travels as a resource attribute only

    def test_malformed_judge_metadata_cannot_affect_result(self):
        with mock.patch("conductor_orca.jev.otel.emit_span") as emit:
            out = jev.ask({"BADMETA": {"type": "noul", "instructions": "i"}}, profile="alpha")
        self.assertEqual(out["model"], 7)
        emit.assert_not_called()  # span preparation failed and was swallowed
        (e,) = self.lines()
        self.assertEqual(e["latency_s"], "not-a-number")

    def test_emitter_exception_cannot_affect_result(self):
        with mock.patch("conductor_orca.jev.otel.emit_span", side_effect=RuntimeError("boom")):
            self.assertEqual(jev.ask(Q, profile="alpha")["model"], "jev-test")

    def test_error_span_carries_no_error_text(self):
        with mock.patch("conductor_orca.jev.otel.emit_span") as emit:
            with self.assertRaises(jev.JevError):
                jev.ask({"FAIL": {"type": "noul", "instructions": "i"}}, profile="alpha")
        self.assertEqual(emit.call_args.kwargs["status"], "error")
        self.assertNotIn("error.message", emit.call_args.args[1])
        self.assertNotIn("SECRET", repr(emit.call_args))

    def test_appends_every_call(self):
        jev.ask(Q, profile="a")
        jev.ask(Q, profile="b")
        self.assertEqual([e["profile"] for e in self.lines()], ["a", "b"])

    def test_error_raises_logs_and_never_leaks_key(self):
        with mock.patch.dict(os.environ, {"TYPESAFE_API_KEY": "sk-SECRET"}):
            with self.assertRaises(jev.JevError):
                jev.ask({"FAIL": {"type": "noul", "instructions": "i"}}, profile="alpha")
        (e,) = self.lines()
        self.assertIsNone(e["answers"])
        self.assertIn("error", e)
        # the fake leaks nothing from the env; the wrapper itself never reads or writes the key
        self.assertNotIn("TYPESAFE_API_KEY", json.dumps(e))

    def test_unparseable_output_is_an_error(self):
        with self.assertRaises(jev.JevError):
            jev.ask({"GARBAGE": {"type": "noul", "instructions": "i"}})

    def test_cli_exit_codes(self):
        import io
        from contextlib import redirect_stdout, redirect_stderr
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = jev.main(["--questions", json.dumps(Q), "--profile", "alpha"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())["model"], "jev-test")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = jev.main(["--questions", json.dumps({"FAIL": {"type": "noul", "instructions": "i"}})])
        self.assertEqual(rc, 1)
        self.assertIn("jev-ask:", err.getvalue())

    def test_questions_file(self):
        import io
        from contextlib import redirect_stdout
        p = os.path.join(self.d, "q.json")
        json.dump(Q, open(p, "w"))
        with redirect_stdout(io.StringIO()):
            self.assertEqual(jev.main(["--questions", p]), 0)
        self.assertEqual(self.lines()[-1]["questions"], Q)


if __name__ == "__main__":
    unittest.main()
