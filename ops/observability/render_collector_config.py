#!/usr/bin/env python3
"""Render ops/observability/otel-collector.yaml from the field tables below.

The tables are the single source of truth for what the shared loopback ingress may retain.
`python3 ops/observability/render_collector_config.py`          rewrite the YAML
`python3 ops/observability/render_collector_config.py --check`  exit 1 if the YAML is stale

Every retained attribute has a type or value rule. Values that violate it are deleted (numbers,
booleans, status codes) or replaced by the fixed string "other" (strings). Length truncation is
never used as a filter. Regexes avoid backslashes so YAML and OTTL string escaping cannot differ.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "otel-collector.yaml")

# ---- span attribute policy -------------------------------------------------------------------
NUMBERS = [  # int or double only; anything else (for example a sentence) is deleted
    "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens", "gen_ai.usage.cache_read.input_tokens",
    "gen_ai.usage.cache_creation.input_tokens", "gen_ai.usage.cache_write.input_tokens",
    "gen_ai.response.time_to_first_chunk",
    "omp.gen_ai.usage.total_tokens", "omp.gen_ai.cost.estimated_usd", "omp.gen_ai.cost.input_usd",
    "omp.gen_ai.cost.output_usd",
    "omp.gen_ai.agent.chats.count", "omp.gen_ai.agent.chats.total_latency_ms", "omp.gen_ai.agent.cost.estimated_usd.total",
    "omp.gen_ai.agent.errors.count", "omp.gen_ai.agent.step.count", "omp.gen_ai.agent.step.number",
    "omp.gen_ai.agent.tools.count", "omp.gen_ai.agent.tools.ok.count", "omp.gen_ai.agent.tools.error.count",
    "omp.gen_ai.agent.tools.aborted.count", "omp.gen_ai.agent.tools.blocked.count",
    "omp.gen_ai.agent.tools.skipped.count", "omp.gen_ai.agent.tools.timeout.count",
    "omp.gen_ai.agent.tools.total_latency_ms",
    "omp.gen_ai.agent.usage.input_tokens.total", "omp.gen_ai.agent.usage.output_tokens.total",
    "omp.gen_ai.agent.usage.total_tokens.total", "omp.gen_ai.agent.usage.cache_read.input_tokens.total",
    "omp.gen_ai.agent.usage.cache_creation.input_tokens.total", "omp.gen_ai.agent.usage.reasoning.output_tokens.total",
    "input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens",
    "duration_ms", "first_content_ms", "ttft_ms", "interaction.duration_ms", "interaction.sequence", "attempt",
    "codex.turn.token_usage.input_tokens", "codex.turn.token_usage.output_tokens",
    "codex.turn.token_usage.total_tokens", "codex.turn.token_usage.cached_input_tokens",
    "codex.turn.token_usage.non_cached_input_tokens", "codex.turn.token_usage.cache_write_input_tokens",
    "codex.turn.token_usage.reasoning_output_tokens", "codex.usage.total_tokens", "codex.usage.reasoning_output_tokens",
    "conductor.answer_count", "conductor.latency_s", "conductor.confidence_min", "conductor.confidence_mean",
    "conductor.requests", "conductor.duration_s", "conductor.cost_api_equiv_usd", "conductor.exit_code",
]
BOOLEANS = ["success"]
STATUS_CODES = ["http.response.status_code", "http.status_code"]  # int, or a string of exactly 100-599

MODEL = "^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,63}$"        # one token, no whitespace
TOKEN = "^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$"            # ids, items, purposes: one token
PROVIDER = "^[a-z][a-z0-9_.-]{0,31}$"
LOWER = "^[a-z][a-z_-]{0,31}$"
STOP = "^(end_turn|stop|tool_use|toolUse|tool_calls|max_tokens|length|stop_sequence|content_filter|refusal|pause_turn|error|aborted|timeout|completed|cancelled)$"
STRINGS = {  # key -> full-match regex (known values or a single-token shape); mismatch -> "other"
    "gen_ai.request.model": MODEL, "gen_ai.response.model": MODEL, "model": MODEL,
    "gen_ai.provider.name": PROVIDER, "gen_ai.system": PROVIDER,
    "gen_ai.operation.name": "^(chat|invoke_agent|execute_tool|text_completion|embeddings|generate_content)$",
    "stop_reason": STOP, "conductor.stop_reason": STOP,
    "span.type": "^(interaction|llm_request|tool|tool_execution|hook|blocked_on_user)$",
    "speed": "^(normal|fast)$",
    "effort": "^(minimal|low|medium|high|xhigh|max|none)$",
    "omp.gen_ai.request.reasoning.effort": "^(minimal|low|medium|high|xhigh|max|none)$",
    "llm_request.context": LOWER, "query_source_safe": LOWER,
    "error.type": "^[A-Za-z][A-Za-z0-9_.]{0,63}$",
    "conductor.item": TOKEN, "conductor.purpose": TOKEN,
    "conductor.ledger.id": TOKEN, "conductor.ledger.role": LOWER, "conductor.ledger.status": LOWER,
}

# ---- span names (known values; everything else is "unclassified" and then dropped) ------------
SAFE_NAMES = ("chat|invoke_agent|execute_tool|conductor[.](jev|ledger)|"
              "claude_code[.](interaction|llm_request|tool|tool[.]blocked_on_user|tool[.]execution|hook)|"
              "session_task[.]turn|handle_responses|codex[.]exec")

# ---- resource policy -------------------------------------------------------------------------
RESOURCE_KEEP = ["conductor.profile", "conductor.capture_content", "openinference.project.name", "service.name",
                 "service.version", "telemetry.sdk.name", "telemetry.sdk.language", "telemetry.sdk.version",
                 "os.type", "host.arch", "process.runtime.name", "process.runtime.version"]
RESOURCE_SHAPE = ["service.name", "service.version", "telemetry.sdk.name", "telemetry.sdk.language",
                  "telemetry.sdk.version", "os.type", "host.arch", "process.runtime.name", "process.runtime.version"]
RESOURCE_TOKEN = "^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$"


def rx(keys):
    return "^(" + "|".join(k.replace(".", "[.]") for k in keys) + ")$"


def span_statements():
    sa = lambda k: 'span.attributes["%s"]' % k
    out = ['keep_matching_keys(span.attributes, "%s")' % rx(NUMBERS + BOOLEANS + STATUS_CODES + list(STRINGS))]
    for k in NUMBERS:
        out.append('delete_key(span.attributes, "%s") where %s != nil and not (IsInt(%s) or IsDouble(%s))' % (k, sa(k), sa(k), sa(k)))
    for k in BOOLEANS:
        out.append('delete_key(span.attributes, "%s") where %s != nil and not IsBool(%s)' % (k, sa(k), sa(k)))
    for k in STATUS_CODES:
        out.append('delete_key(span.attributes, "%s") where %s != nil and not (IsInt(%s) or (IsString(%s) and IsMatch(%s, "^[1-5][0-9][0-9]$")))'
                   % (k, sa(k), sa(k), sa(k), sa(k)))
    for k, pattern in STRINGS.items():
        out.append('set(%s, "other") where %s != nil and not (IsString(%s) and IsMatch(%s, "%s"))' % (sa(k), sa(k), sa(k), sa(k), pattern))
    out += [
        'set(span.name, "chat") where IsMatch(span.name, "^chat ")',
        'set(span.name, "invoke_agent") where IsMatch(span.name, "^invoke_agent ")',
        'set(span.name, "execute_tool") where IsMatch(span.name, "^execute_tool ")',
        'set(span.name, "unclassified") where not IsMatch(span.name, "^(%s)$")' % SAFE_NAMES,
        'set(span.status.message, "")',
        'set(span.trace_state, "")',
        # Strip every link (attributes, trace state, target ids) for every span; supported from Collector 0.165.0.
        'set(span.links, nil)',
    ]
    return out


def resource_statements():
    ra = lambda k: 'resource.attributes["%s"]' % k
    out = ['keep_matching_keys(resource.attributes, "%s")' % rx(RESOURCE_KEEP)]
    for k in RESOURCE_SHAPE:
        out.append('set(%s, "other") where %s != nil and not (IsString(%s) and IsMatch(%s, "%s"))' % (ra(k), ra(k), ra(k), ra(k), RESOURCE_TOKEN))
    return out


def q(statement):
    assert "'" not in statement and "\\" not in statement, statement
    return "          - '%s'" % statement


TEMPLATE = """# GENERATED by render_collector_config.py from its field tables. Edit the tables, not this file.
#
# Fail-closed, metadata-only shared ingress (every profile, including personal).
#   - The profile claimed by a sender (resource attr conductor.profile, string only) is accepted only if it
#     matches CONDUCTOR_KNOWN_PROFILES (pipe-separated, default "personal"). Anything else (missing,
#     non-string, unknown, spoofed) goes to the fixed project "conductor-quarantine".
#   - The Phoenix project and conductor.capture_content=false are derived by the Collector.
#   - Attributes are ALLOWLISTED in every context (resource, scope, span, event). Links are removed from every
#     span (set(span.links, nil), verified at Collector egress). Retained values must satisfy a type or
#     known-value/one-token rule or are deleted / replaced by "other". Truncation is not used as a filter.
#   - Span names are known values; unknown names become "unclassified" and those spans are dropped.
#   - Event/scope names, status text and trace_state are replaced by safe fixed values.
#   - The redaction processor remains as a last-line value scrub on what is retained.
# There is deliberately no content-enabled receiver or pipeline.
receivers:
  otlp:
    protocols:
      grpc: { endpoint: "${env:OTLP_GRPC_ENDPOINT}" }
      http: { endpoint: "${env:OTLP_HTTP_ENDPOINT}" }

processors:
  memory_limiter:
    check_interval: 1s
    limit_mib: 256

  # 1. Decide the profile before anything is dropped.
  transform/profile:
    error_mode: ignore
    trace_statements:
      - context: resource
        statements:
          - 'set(resource.attributes["conductor.profile.valid"], resource.attributes["conductor.profile"]) where IsString(resource.attributes["conductor.profile"]) and IsMatch(resource.attributes["conductor.profile"], "^(?:${env:CONDUCTOR_KNOWN_PROFILES})$") and IsMatch(resource.attributes["conductor.profile"], "^[a-z0-9][a-z0-9-]{0,31}$")'
          - 'set(resource.attributes["conductor.profile.valid"], "quarantine") where resource.attributes["conductor.profile.valid"] == nil'
          - 'set(resource.attributes["conductor.profile"], resource.attributes["conductor.profile.valid"])'
          - 'set(resource.attributes["openinference.project.name"], Concat(["conductor-", resource.attributes["conductor.profile"]], ""))'
          - 'set(resource.attributes["conductor.capture_content"], "false")'

  # 2. Allowlist, type/value-check and normalize every context.
  transform/sanitize:
    error_mode: ignore
    trace_statements:
      - context: resource
        statements:
@RESOURCE@
      - context: scope
        statements:
          - 'delete_matching_keys(scope.attributes, ".*")'
          - 'set(scope.name, "sanitized")'
          - 'set(scope.version, "")'
      - context: span
        statements:
@SPAN@
      - context: spanevent
        statements:
          - 'delete_matching_keys(spanevent.attributes, ".*")'
          - 'set(spanevent.name, "event")'

  # 3. Drop spans whose name is not a known value (they would be "unclassified"), and, as a fail-closed
  # backstop, any span that somehow still carries links after step 2.
  filter/drop:
    error_mode: propagate
    traces:
      span:
        - 'name == "unclassified"'
        - 'Len(links) > 0'

@REDACTION@  batch:
    timeout: 2s

exporters:
  otlp_http/phoenix:
    endpoint: "${env:PHOENIX_ENDPOINT}"
    tls: { insecure: true }
    retry_on_failure: { enabled: true, max_elapsed_time: 60s }

service:
  telemetry:
    metrics: { level: none }
  pipelines:
    traces:
      receivers: [otlp]
      processors: [memory_limiter, transform/profile, transform/sanitize, filter/drop, redaction, batch]
      exporters: [otlp_http/phoenix]
"""

REDACTION = """  # last-line value scrub on whatever survived the allowlist
  redaction:
    allow_all_keys: true
    blocked_values:
      - '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}'            # email
      - '(?i)bearer\\s+[A-Za-z0-9._~+/=-]{8,}'                       # bearer token
      - '\\bsk-[A-Za-z0-9_-]{16,}'                                   # sk-... API keys
      - '\\b(?:ghp|gho|ghs|github_pat)_[A-Za-z0-9_]{16,}'            # GitHub tokens
      - '\\bAKIA[0-9A-Z]{16}\\b'                                      # AWS access key id
      - '\\bAIza[0-9A-Za-z_-]{30,}'                                  # Google API key
      - '\\bxox[baprs]-[A-Za-z0-9-]{10,}'                            # Slack tokens
      - '\\beyJ[A-Za-z0-9_-]{8,}\\.[A-Za-z0-9_-]{8,}\\.[A-Za-z0-9_-]{8,}'  # JWT
    summary: silent
"""


def render():
    return (TEMPLATE.replace("@RESOURCE@", "\n".join(q(s) for s in resource_statements()))
            .replace("@SPAN@", "\n".join(q(s) for s in span_statements()))
            .replace("@REDACTION@", REDACTION))


DOCS = os.path.join(os.path.dirname(os.path.dirname(HERE)), "docs", "observability.md")
START, END = "<!-- fields:start (generated) -->", "<!-- fields:end -->"


def docs_fragment():
    code = lambda keys: ", ".join("`%s`" % k for k in keys)
    lines = [START, "",
             "**Numbers** (int or double; anything else is deleted): " + code(NUMBERS), "",
             "**Booleans** (anything else deleted): " + code(BOOLEANS), "",
             "**HTTP status codes** (int, or a string of exactly 100-599; else deleted): " + code(STATUS_CODES), "",
             "**Strings** (full match of the rule, otherwise replaced by `other`):", "",
             "| Attribute | Allowed value (regex) |", "| --- | --- |"]
    lines += ["| `%s` | `%s` |" % (k, v) for k, v in STRINGS.items()]
    lines += ["", "**Span names** (known values; anything else becomes `unclassified` and the span is dropped; a leading "
              "`chat `, `invoke_agent ` or `execute_tool ` suffix is collapsed to the bare kind): `%s`" % SAFE_NAMES, "",
              "**Resource attributes kept**: " + code(RESOURCE_KEEP) + "; string values of all except the three "
              "Collector-derived `conductor.*`/`openinference.*` ones must match `%s` or become `other`." % RESOURCE_TOKEN, "", END]
    return "\n".join(lines)


def render_docs(text):
    a, b = text.index(START), text.index(END) + len(END)
    return text[:a] + docs_fragment() + text[b:]


if __name__ == "__main__":
    text = render()
    docs = open(DOCS).read() if os.path.exists(DOCS) else None
    if "--check" in sys.argv:
        ok = open(OUT).read() == text and (docs is None or START not in docs or render_docs(docs) == docs)
        sys.exit(0 if ok else 1)
    open(OUT, "w").write(text)
    if docs is not None and START in docs:
        open(DOCS, "w").write(render_docs(docs))
    print("wrote", OUT)
