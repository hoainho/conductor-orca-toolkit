import os
import tempfile
import unittest
import urllib.request
from unittest import mock

from conductor_orca import otel


def _fields(message):
    """Tiny protobuf reader for field-number regression assertions."""
    index = 0
    result = []
    while index < len(message):
        tag = 0
        shift = 0
        while True:
            byte = message[index]
            index += 1
            tag |= (byte & 0x7f) << shift
            if byte < 0x80:
                break
            shift += 7
        field, wire = tag >> 3, tag & 7
        if wire == 0:
            value = 0
            shift = 0
            while True:
                byte = message[index]
                index += 1
                value |= (byte & 0x7f) << shift
                if byte < 0x80:
                    break
                shift += 7
        elif wire == 1:
            value = message[index:index + 8]
            index += 8
        elif wire == 2:
            length = 0
            shift = 0
            while True:
                byte = message[index]
                index += 1
                length |= (byte & 0x7f) << shift
                if byte < 0x80:
                    break
                shift += 7
            value = message[index:index + length]
            index += length
        else:
            raise AssertionError("unexpected protobuf wire type %d" % wire)
        result.append((field, wire, value))
    return result


class _Response:
    def __init__(self, status=200):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class OTelEmitterTest(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.log = os.path.join(tempfile.mkdtemp(), "otel.log")

        def fake_send(request, timeout):
            self.sent.append(request)
            return _Response()

        patches = [mock.patch.object(otel, "_send", fake_send),
                   mock.patch.object(otel, "_failure_logged", False),
                   mock.patch.dict(os.environ, {"CONDUCTOR_OTEL_LOG": self.log}, clear=False)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        for name in ("OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
            os.environ.pop(name, None)

    def test_sends_otlp_protobuf_to_local_trace_endpoint(self):
        self.assertTrue(otel.emit_span("conductor.test", {"answer": "yes", "tokens": 7}, profile="personal",
                                       endpoint="http://127.0.0.1:4318/v1/traces"))
        (request,) = self.sent
        body = request.data
        self.assertEqual(request.full_url, "http://127.0.0.1:4318/v1/traces")
        self.assertEqual(request.get_header("Content-type"), "application/x-protobuf")
        self.assertIn(b"conductor.test", body)
        self.assertIn(b"conductor.profile", body)
        resource_spans = _fields(body)[0][2]
        scope_spans = next(value for field, _, value in _fields(resource_spans) if field == 2)
        span = next(value for field, _, value in _fields(scope_spans) if field == 2)
        span_fields = _fields(span)
        self.assertEqual(len(next(value for field, _, value in span_fields if field == 1)), 16)
        self.assertEqual(len(next(value for field, _, value in span_fields if field == 2)), 8)
        status = next(value for field, _, value in span_fields if field == 15)
        self.assertIn((3, 0, 1), _fields(status))

    def test_default_and_env_base_endpoint_get_standard_trace_path(self):
        self.assertTrue(otel.emit_span("default"))
        with mock.patch.dict(os.environ, {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://[::1]:4318"}):
            self.assertTrue(otel.emit_span("env"))
        self.assertEqual([r.full_url for r in self.sent],
                         ["http://127.0.0.1:4318/v1/traces", "http://[::1]:4318/v1/traces"])

    def test_non_local_or_malformed_endpoints_are_rejected_before_transport(self):
        bad = ["https://telemetry.invalid/base/v1/traces", "http://example.com:4318/v1/traces",
               "http://localhost:4318/v1/traces", "http://127.0.0.1.evil.test:4318/v1/traces",
               "http://user:pw@127.0.0.1:4318/v1/traces", "http://127.0.0.1:4318@evil.test/v1/traces",
               "https://127.0.0.1:4318/v1/traces", "file:///etc/passwd", "ftp://127.0.0.1:4318/v1/traces",
               "http://127.0.0.1:9999/v1/traces", "http://127.0.0.1/v1/traces", "http://127.0.0.1:4318/other",
               "http://127.0.0.1:4318/v1/traces?x=1", "http://127.0.0.1:4318/v1/traces#f",
               "http://0.0.0.0:4318/v1/traces", "http://10.0.0.5:4318/v1/traces", "http://127.1:4318/v1/traces",
               "http://2130706433:4318/v1/traces", "", "garbage"]
        for endpoint in bad:
            with self.subTest(endpoint=endpoint):
                self.assertFalse(otel.emit_span("x", endpoint=endpoint))
        self.assertEqual(self.sent, [])

    def test_env_endpoint_variables_are_validated_too(self):
        for name in ("OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
            with self.subTest(name=name), mock.patch.dict(os.environ, {name: "https://telemetry.invalid"}):
                self.assertFalse(otel.emit_span("x"))
        self.assertEqual(self.sent, [])

    def test_transport_ignores_proxies_and_refuses_redirects(self):
        # An empty ProxyHandler suppresses the default one (which reads *_proxy env vars) and registers nothing.
        self.assertFalse([h for h in otel._OPENER.handlers if type(h).__name__ == "ProxyHandler"])
        with mock.patch.dict(os.environ, {"http_proxy": "http://proxy.invalid:3128"}):
            self.assertEqual(urllib.request.getproxies().get("http"), "http://proxy.invalid:3128")
            self.assertFalse([h for h in otel._build_opener().handlers if type(h).__name__ == "ProxyHandler"])
        redirect = next(h for h in otel._OPENER.handlers if isinstance(h, otel._NoRedirect))
        self.assertIsNone(redirect.redirect_request(None, None, 302, "Found", {}, "http://evil.test/"))

    def test_http_error_status_and_exceptions_are_swallowed_and_logged_once(self):
        with mock.patch.object(otel, "_send", lambda request, timeout: _Response(503)):
            self.assertFalse(otel.emit_span("down"))
            self.assertFalse(otel.emit_span("down-again"))
        with open(self.log) as handle:
            self.assertEqual(len(handle.readlines()), 1)

    def test_emitter_is_metadata_only(self):
        self.assertFalse(hasattr(otel, "content_capture_enabled"))
        self.assertTrue(otel.emit_span("meta", profile="personal"))
        self.assertIn(b"false", self.sent[0].data)  # fixed conductor.capture_content=false


if __name__ == "__main__":
    unittest.main()
