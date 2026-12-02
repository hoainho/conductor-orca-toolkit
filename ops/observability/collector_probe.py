#!/usr/bin/env python3
"""Hermetic Collector policy probe: synthetic spans in, Collector file-exporter output checked.

Runs the pinned Collector image as a disposable container on 127.0.0.1:14318 with the repo
config plus an overlay that swaps the Phoenix exporter for a file exporter. It never touches the
real stack, shared containers, global config, or any database. Every "secret" is a synthetic
SYNTHPAYLOAD marker.

  python3 ops/observability/collector_probe.py [--config PATH] [--image IMAGE] [--known 'personal|client-a']

Exit 0 only if every policy assertion holds.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
IMAGE = "otel/opentelemetry-collector-contrib:0.165.0@sha256:e40d61f10c9a617cca1ffd1be4d7e2b3a4b0f0001798ff07e58cabe82e618cea"
PORT = 14318
MARK = "SYNTHPAYLOAD"

OVERLAY = """exporters:
  file/probe:
    path: /out/spans.jsonl
service:
  pipelines:
    traces:
      exporters: [file/probe]
"""


def _val(v):
    if isinstance(v, list):
        return {"arrayValue": {"values": [_val(x) for x in v]}}
    if isinstance(v, bool):
        return {"boolValue": v}
    if isinstance(v, int):
        return {"intValue": str(v)}
    if isinstance(v, float):
        return {"doubleValue": v}
    return {"stringValue": v}


def _attrs(d):
    return [{"key": k, "value": _val(v)} for k, v in d.items()]


def payload_span(n, name, attrs=None, links=False):
    ident = "%032x" % (0xA0000 + n)
    return {
        "traceId": ident, "spanId": "%016x" % (0xB0000 + n), "name": name, "kind": 1,
        "startTimeUnixNano": "1700000000000000000", "endTimeUnixNano": "1700000001500000000",
        "traceState": "k=%s-state" % MARK,
        "attributes": _attrs(dict({
            # metadata that must survive
            "gen_ai.request.model": "synthetic-model-1", "gen_ai.provider.name": "synthetic-provider",
            "gen_ai.usage.input_tokens": 11, "gen_ai.usage.output_tokens": 3,
            "http.response.status_code": 200, "duration_ms": 1500,
            # payload and identity that must not
            "gen_ai.input.messages": MARK + "-in", "gen_ai.output.messages": MARK + "-out",
            "input.value": MARK + "-input", "output.value": MARK + "-output",
            "llm.input_messages.0.message.content": MARK, "llm.output_messages.0.message.content": MARK,
            "tool.parameters": MARK, "tool.output": MARK, "gen_ai.tool.call.arguments": MARK,
            "conductor.answers": MARK, "user_prompt": MARK, "prompt": MARK, "error.message": MARK,
            "user.email": MARK + "@example.test", "user.id": MARK + "-uid", "user.account_uuid": MARK + "-acct",
            "organization.id": MARK + "-org", "session.id": MARK + "-sess", "conversation.id": MARK + "-conv",
            "gen_ai.conversation.id": MARK + "-conv2", "request_id": MARK + "-req", "gen_ai.response.id": MARK + "-rid",
        }, **(attrs or {}))),
        "events": [{"timeUnixNano": "1700000000500000000", "name": "event " + MARK,
                    "attributes": _attrs({"gen_ai.input.messages": MARK, "email": MARK + "@example.test"})}],
        "links": ([{"traceId": "%032x" % 0xC0000, "spanId": "%016x" % 0xC0001,
                    "attributes": _attrs({"link.type": "parent_of"})}] if links == "benign" else
                   [{"traceId": "%032x" % 0xC0000, "spanId": "%016x" % 0xC0001, "traceState": MARK,
                     "attributes": _attrs({"payload": MARK})}]) if links else [],
        "status": {"code": 2, "message": "failed with " + MARK},
    }


def request(resource, spans, scope_attrs=True, scope_name=None):
    scope = {"name": scope_name or "scope-" + MARK, "version": "v-" + MARK}
    if scope_attrs:
        scope["attributes"] = _attrs({"payload": MARK})
    return {"resourceSpans": [{"resource": {"attributes": _attrs(resource)},
                               "scopeSpans": [{"scope": scope, "spans": spans}]}]}


def post(body, port=PORT):
    req = urllib.request.Request("http://127.0.0.1:%d/v1/traces" % port, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.status


def _flat(attrs):
    out = {}
    for a in attrs or []:
        v = a["value"]
        out[a["key"]] = next(iter(v.values())) if v else None
    return out


def read_output(path):
    spans = []
    if not os.path.exists(path):
        return spans
    for line in open(path):
        line = line.strip()
        if not line:
            continue
        for rs in json.loads(line).get("resourceSpans", []):
            res = _flat(rs["resource"].get("attributes"))
            for ss in rs["scopeSpans"]:
                for sp in ss["spans"]:
                    spans.append({"resource": res, "scope": ss.get("scope", {}), "span": sp, "raw": json.dumps(sp) + json.dumps(rs["resource"]) + json.dumps(ss.get("scope", {}))})
    return spans


def start(config, image, known, port=PORT):
    """Start a disposable collector (repo config + file exporter overlay). Returns (container name, output dir)."""
    out = tempfile.mkdtemp(prefix="o1probe-")
    os.chmod(out, 0o777)
    overlay = os.path.join(out, "overlay.yaml")
    open(overlay, "w").write(OVERLAY)
    name = "o1-probe-%d-%d" % (os.getpid(), port)
    cmd = ["docker", "run", "-d", "--rm", "--name", name, "-p", "127.0.0.1:%d:4318" % port,
           "-e", "CONDUCTOR_KNOWN_PROFILES=" + known, "-e", "OTLP_GRPC_ENDPOINT=0.0.0.0:4317",
           "-e", "OTLP_HTTP_ENDPOINT=0.0.0.0:4318", "-e", "PHOENIX_ENDPOINT=http://127.0.0.1:1",
           "-e", "CONDUCTOR_PROFILE=personal",  # consumed only by legacy configs under test
           "-v", config + ":/etc/otelcol/config.yaml:ro", "-v", overlay + ":/etc/otelcol/overlay.yaml:ro",
           "-v", out + ":/out", image, "--config=/etc/otelcol/config.yaml", "--config=/etc/otelcol/overlay.yaml"]
    subprocess.run(cmd, check=True, capture_output=True)
    for _ in range(60):
        try:
            post(request({"service.name": "probe-warmup"}, []), port)
            return name, out
        except Exception:
            time.sleep(0.5)
    logs = subprocess.run(["docker", "logs", name], capture_output=True, text=True).stderr[-600:]
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    raise SystemExit("collector did not start: " + logs)


def stop(name):
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)


SENTENCE = "Please summarize the SYNTHPAYLOAD meeting notes"
# key -> (resource attrs, span name, extra span attrs, links, scope name, expectation)
CASES = {
    "known": ({"service.name": "omp", "conductor.profile": "personal", "conductor.capture_content": "true",
               "openinference.project.name": "conductor-evil", "user.email": MARK + "@example.test",
               "host.name": MARK + "-host"}, "chat " + MARK, {}, False, None, "kept"),
    "spoof-flag-nonpersonal": ({"service.name": "omp", "conductor.profile": "client-zzz", "conductor.capture_content": "true",
                                "openinference.project.name": "conductor-personal"}, "invoke_agent", {}, False, None, "kept"),
    "missing": ({"service.name": "omp"}, "execute_tool " + MARK, {}, False, None, "kept"),
    "int-profile": ({"service.name": "omp", "conductor.profile": 7}, "chat", {}, False, None, "kept"),
    "case-profile": ({"service.name": "omp", "conductor.profile": "Personal"}, "chat", {}, False, None, "kept"),
    "second-known": ({"service.name": "claude-code", "conductor.profile": "client-a"}, "claude_code.llm_request", {}, False, None, "kept"),
    "claude-scope-payload-link": ({"service.name": "claude-code", "conductor.profile": "personal"}, "claude_code.llm_request",
                                  {"stop_reason": "end_turn"}, "payload", "com.anthropic.claude_code.tracing", "kept"),
    "other-scope-payload-link": ({"service.name": "omp", "conductor.profile": "personal"}, "chat", {}, "payload", "not-claude", "kept"),
    "sentence-values": ({"service.name": "Sentence " + MARK, "conductor.profile": "personal"}, "chat", {
        "gen_ai.request.model": SENTENCE, "gen_ai.response.model": SENTENCE, "model": SENTENCE,
        "gen_ai.provider.name": SENTENCE, "gen_ai.operation.name": SENTENCE, "stop_reason": SENTENCE,
        "conductor.stop_reason": SENTENCE, "conductor.item": SENTENCE, "conductor.purpose": SENTENCE,
        "conductor.ledger.id": SENTENCE, "conductor.ledger.status": SENTENCE, "conductor.ledger.role": SENTENCE,
        "span.type": SENTENCE, "speed": SENTENCE, "effort": SENTENCE, "error.type": SENTENCE,
        "query_source_safe": SENTENCE, "llm_request.context": SENTENCE,
        "gen_ai.usage.input_tokens": SENTENCE, "gen_ai.usage.output_tokens": SENTENCE, "duration_ms": SENTENCE,
        "ttft_ms": SENTENCE, "http.response.status_code": SENTENCE, "http.status_code": SENTENCE,
        "success": SENTENCE, "conductor.latency_s": SENTENCE,
        "codex.turn.token_usage.input_tokens": SENTENCE, "gen_ai.response.finish_reasons": [SENTENCE],
    }, False, None, "sentences"),
    "dynamic-name-tool": ({"service.name": "omp", "conductor.profile": "personal"}, "claude_code.tool." + MARK, {}, False, None, "dropped"),
    "dynamic-name-free": ({"service.name": "omp", "conductor.profile": "personal"}, "weird " + MARK, {}, False, None, "dropped"),
    "codex-internal": ({"service.name": "codex_exec", "conductor.profile": "personal"}, "build_prompt", {}, False, None, "dropped"),
    "codex-turn": ({"service.name": "codex_exec", "conductor.profile": "personal"}, "session_task.turn",
                   {"codex.turn.token_usage.input_tokens": 7, "model": "synthetic-model-1"}, False, None, "kept"),
}
STRING_KEYS = list(CASES["sentence-values"][2])


def tid(i):
    return "%032x" % (0xA0000 + i)


def send_cases(port=PORT):
    for i, (key, (resource, name, extra, links, scope, expect)) in enumerate(CASES.items()):
        span = payload_span(i, name, dict(extra, **({"case": key} if key != "sentence-values" else {})), links=links)
        if key == "sentence-values":  # metadata keys carry sentences instead of the valid defaults
            span["attributes"] = [a for a in span["attributes"] if a["key"] not in extra] + _attrs(extra)
        post(request(resource, [span], scope_name=scope), port)


def run(config, image, known, keep=False):
    name, out = start(config, image, known)
    try:
        send_cases()
        path = os.path.join(out, "spans.jsonl")
        want = sum(1 for c in CASES.values() if c[5] != "dropped")
        for _ in range(40):
            got = [s for s in read_output(path) if s["span"]["name"] != "probe"]
            if len(got) >= want:
                break
            time.sleep(0.5)
        time.sleep(1.5)  # leave room for spans that must NOT arrive
        return read_output(path), CASES, out
    finally:
        if not keep:
            stop(name)


def check(spans, cases, known):
    """Return list of (case, assertion, ok)."""
    known_set = set(known.split("|"))
    results = []

    def add(case, what, ok):
        results.append((case, what, bool(ok)))

    by_trace = {s["span"]["traceId"]: s for s in spans}
    identity = ("user.id", "user.account_uuid", "organization.id", "session.id", "conversation.id", "gen_ai.conversation.id",
                "request_id", "gen_ai.response.id", "user.email")
    for i, (key, (resource, span_name, extra, links, scope, expect)) in enumerate(cases.items()):
        s = by_trace.get(tid(i))
        if expect == "dropped":
            add(key, "unknown span name is dropped (never reaches egress)", s is None)
            continue
        if s is None:
            add(key, "span arrived", False)
            continue
        res, sp = s["resource"], s["span"]
        attrs = _flat(sp.get("attributes"))
        claimed = resource.get("conductor.profile")
        expect_profile = claimed if isinstance(claimed, str) and claimed in known_set else "quarantine"
        add(key, "profile=%s" % expect_profile, res.get("conductor.profile") == expect_profile)
        add(key, "project=conductor-%s" % expect_profile, res.get("openinference.project.name") == "conductor-" + expect_profile)
        add(key, "capture_content=false (sender flag ignored)", res.get("conductor.capture_content") == "false")
        add(key, "no payload marker anywhere in exported span/resource/scope", MARK not in s["raw"])
        add(key, "status code kept, status text empty", sp["status"].get("code") in (2, "STATUS_CODE_ERROR") and not sp["status"].get("message"))
        add(key, "name safe", sp["name"] in ("chat", "invoke_agent", "execute_tool", "claude_code.llm_request", "session_task.turn"))
        add(key, "events carry no attributes, NO LINKS at egress",
            all(not e.get("attributes") for e in sp.get("events", [])) and not sp.get("links"))
        add(key, "no identity fields", not any(k in attrs for k in identity))
        add(key, "no span-level conductor.profile", "conductor.profile" not in attrs)
        if expect == "sentences":
            add(key, "string metadata fields are 'other' or removed; numeric/bool/status fields removed",
                all(attrs.get(k) in (None, "other") for k in STRING_KEYS) and not any(
                    k in attrs for k in ("gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens", "duration_ms", "ttft_ms",
                                         "http.response.status_code", "http.status_code", "success", "conductor.latency_s",
                                         "codex.turn.token_usage.input_tokens", "gen_ai.response.finish_reasons")))
            add(key, "resource service.name sentence normalized", res.get("service.name") == "other")
        elif key == "codex-turn":
            add(key, "codex turn token metadata kept", attrs.get("codex.turn.token_usage.input_tokens") in ("7", 7) and attrs.get("model") == "synthetic-model-1")
        else:
            add(key, "model/tokens/status/duration kept",
                attrs.get("gen_ai.request.model") == "synthetic-model-1" and attrs.get("gen_ai.usage.input_tokens") in ("11", 11)
                and attrs.get("http.response.status_code") in ("200", 200) and attrs.get("duration_ms") in ("1500", 1500)
                and attrs.get("gen_ai.provider.name") == "synthetic-provider")
    return results


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--config", default=os.path.join(HERE, "otel-collector.yaml"))
    p.add_argument("--image", default=IMAGE)
    p.add_argument("--known", default="personal|client-a")
    p.add_argument("--keep-output", action="store_true")
    a = p.parse_args(argv)
    spans, cases, out = run(os.path.abspath(a.config), a.image, a.known, keep=False)
    results = check(spans, cases, a.known)
    failed = [r for r in results if not r[2]]
    for case, what, ok in results:
        print("%-5s %-24s %s" % ("PASS" if ok else "FAIL", case, what))
    print("spans at collector egress: %d (%d sent, %d expected dropped); assertions: %d passed, %d failed" % (len(spans), len(cases), sum(1 for c in cases.values() if c[5] == "dropped"), len(results) - len(failed), len(failed)))
    if a.keep_output:
        print("output kept in", out)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
