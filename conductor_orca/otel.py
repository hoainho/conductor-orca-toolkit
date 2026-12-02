"""Small, dependency-free OTLP/HTTP trace emitter for conductor tools.

The module deliberately implements only the protobuf fields needed by this
repository.  Emission is best effort: callers never receive exporter errors.

Local-only: the destination must be the loopback Collector (http, literal
127.0.0.1 or [::1], port 4318, path /v1/traces, no credentials).  Proxies and
redirects are never followed.  The emitter is metadata-only: it has no
content-capture switch, and the Collector re-derives the policy anyway.
"""
import json
import os
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


DEFAULT_ENDPOINT = "http://127.0.0.1:4318/v1/traces"
DEFAULT_LOG = os.path.expanduser("~/.conductor/otel.log")
_failure_logged = False


def _varint(value):
    value = int(value)
    if value < 0:
        value += 1 << 64
    out = bytearray()
    while value > 0x7f:
        out.append((value & 0x7f) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _key(field, wire):
    return _varint((field << 3) | wire)


def _bytes(field, value):
    return _key(field, 2) + _varint(len(value)) + value


def _string(field, value):
    return _bytes(field, str(value).encode("utf-8"))


def _fixed64(field, value):
    return _key(field, 1) + struct.pack("<Q", int(value))


def _any_value(value):
    if isinstance(value, bool):
        return _key(2, 0) + _varint(value)
    if isinstance(value, int):
        return _key(3, 0) + _varint(value)
    if isinstance(value, float):
        return _key(4, 1) + struct.pack("<d", value)
    if value is None:
        value = ""
    if isinstance(value, (dict, list, tuple)):
        value = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return _string(1, value)


def _attributes(values, field=1):
    encoded = []
    for name, value in values.items():
        if value is None:
            continue
        key_value = _string(1, str(name)) + _bytes(2, _any_value(value))
        encoded.append(_bytes(field, key_value))
    return b"".join(encoded)


LOOPBACK_HOSTS = ("127.0.0.1", "::1")
LOCAL_PORT = 4318
LOCAL_PATH = "/v1/traces"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a loopback Collector never needs to redirect; refuse all


def _build_opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


_OPENER = _build_opener()


def _send(request, timeout):
    return _OPENER.open(request, timeout=timeout)


def _endpoint(explicit=None):
    if explicit is not None:
        return explicit
    trace_endpoint = os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
    if trace_endpoint:
        return trace_endpoint
    base = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
    if not base:
        return DEFAULT_ENDPOINT
    return base.rstrip("/") + LOCAL_PATH


def validate_endpoint(url):
    """Return url if it is the local loopback OTLP traces endpoint, else raise ValueError."""
    if not isinstance(url, str) or url != url.strip() or not url:
        raise ValueError("endpoint is empty or malformed")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "http":
        raise ValueError("endpoint scheme must be http (loopback only)")
    if "@" in parsed.netloc or parsed.username is not None or parsed.password is not None:
        raise ValueError("endpoint must not carry credentials")
    if parsed.hostname not in LOOPBACK_HOSTS:
        raise ValueError("endpoint host must be a literal loopback address")
    if parsed.port != LOCAL_PORT:
        raise ValueError("endpoint port must be %d" % LOCAL_PORT)
    if parsed.path != LOCAL_PATH or parsed.query or parsed.fragment:
        raise ValueError("endpoint path must be exactly %s" % LOCAL_PATH)
    return url


def _payload(name, attributes, profile, start_ns, end_ns, status, trace_id, span_id):
    resource = _attributes({
        "service.name": "conductor-orca",
        "conductor.profile": profile,
        "conductor.capture_content": "false",
    })
    scope = _string(1, "conductor-orca.stdlib-otlp") + _string(2, "1")
    span = b"".join((
        _bytes(1, trace_id),
        _bytes(2, span_id),
        _string(5, name),
        _key(6, 0) + _varint(3),  # SpanKind.CLIENT
        _fixed64(7, start_ns),
        _fixed64(8, end_ns),
        _attributes(attributes, field=9),
        _bytes(15, _key(3, 0) + _varint(2 if status == "error" else 1)),
    ))
    scope_spans = _bytes(1, scope) + _bytes(2, span)
    resource_spans = _bytes(1, resource) + _bytes(2, scope_spans)
    return _bytes(1, resource_spans)


def _log_failure(error):
    global _failure_logged
    if _failure_logged:
        return
    _failure_logged = True
    path = os.environ.get("CONDUCTOR_OTEL_LOG") or DEFAULT_LOG
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("%s OTLP span dropped: %s\n" %
                         (time.strftime("%Y-%m-%dT%H:%M:%S%z"), str(error).replace("\n", " ")[:240]))
    except OSError:
        pass


def emit_span(name, attributes=None, profile=None, start_ns=None, end_ns=None,
              status="ok", endpoint=None, timeout=0.75, trace_id=None, span_id=None):
    """Send one OTLP/HTTP protobuf span and return success without ever raising."""
    try:
        profile = profile or os.environ.get("CONDUCTOR_PROFILE") or "personal"
        end_ns = int(end_ns or time.time_ns())
        start_ns = int(start_ns or end_ns)
        trace_id = trace_id or os.urandom(16)
        span_id = span_id or os.urandom(8)
        body = _payload(name, attributes or {}, profile, start_ns, end_ns, status, trace_id, span_id)
        url = validate_endpoint(_endpoint(endpoint))
        request = urllib.request.Request(
            url, data=body, method="POST",
            headers={"Content-Type": "application/x-protobuf", "User-Agent": "conductor-orca/otel"},
        )
        with _send(request, timeout) as response:
            if response.status < 200 or response.status >= 300:
                raise OSError("collector returned HTTP %s" % response.status)
        return True
    except Exception as error:  # telemetry must never fail the wrapped tool
        _log_failure(error)
        return False
