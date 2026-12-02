# Local conductor observability

Agent traces stay on your machine: OpenTelemetry Collector Contrib `0.165.0` (pinned by digest)
receives OTLP on loopback, enforces a **fail-closed, metadata-only policy**, and
exports to Arize Phoenix `15.10.0`.

Nothing in this document is needed by the gates, the offline quickstart or the installer: the stack is optional, local and metadata-only. The README has a [short summary](../README.md#observability-optional).

**Storage.** Phoenix uses its own SQLite file `/data/phoenix.db` on the
Docker named volume `conductor-observability_phoenix-data`. It does not connect
to any shared database.

## Run it

**Prerequisites:** Docker with Compose v2 (`docker compose version`; tested with v2.6.0, not with the old `docker-compose` v1), network access once to pull two pinned images, and free local ports 4317, 4318 and 6006. Run every command from the repository root.

1. **Check whether a stack is already running.** The Compose project is named `conductor-observability` (set by `name:` in `ops/observability/docker-compose.yml`; do not override it with `-p`, which would create a second project with its own empty data volume).

   ```sh
   docker compose -f ops/observability/docker-compose.yml ps --status running --services
   ```

   If it prints `otel-collector` and `phoenix`, a stack is already up: skip step 2 and use it. If another project already holds those ports, do not start a second stack; use the existing one.

2. **Start it** (first run pulls the images):

   ```sh
   docker compose -f ops/observability/docker-compose.yml up -d
   docker compose -f ops/observability/docker-compose.yml ps
   ```

   Expected: two services, `otel-collector` and `phoenix`, both `running`, with only `127.0.0.1` ports published.

3. **Check that Phoenix answers** (plain Python 3, no extra tools; use `python` if `python3` is not on your path):

   ```sh
   python3 -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:6006/healthz').read().decode())"
   ```

   Expected: `OK`. A connection error means Phoenix is still starting (retry after about 15 seconds) or not running.

4. **Open the UI** at `http://127.0.0.1:6006` in any browser (paste it, or use your system's open-a-URL command). No sign-in was requested in the setup used to check this guide. The ports are loopback only, so the page is not reachable from another machine.

| Address | Purpose | Used by this toolkit |
| --- | --- | --- |
| `127.0.0.1:6006` | Phoenix UI, REST API, OTLP target of the Collector | you, in the browser |
| `127.0.0.1:4318` | Collector OTLP/HTTP (`/v1/traces`) | yes: `ledger-span`, `jev-ask` and other senders |
| `127.0.0.1:4317` | Collector OTLP/gRPC | no |

Only loopback ports are published. On the arm64 host this stack was developed on,
Phoenix needed `OPENSSL_armcap=0` (SIGILL in OpenSSL's CPU probe); it is set in
the compose file.

An empty UI is normal at this point. Spans arrive only when something sends them.

### Stop without deleting data

```sh
docker compose -f ops/observability/docker-compose.yml stop     # keeps containers and the data volume
docker compose -f ops/observability/docker-compose.yml start    # resume later
```

Only stop a stack you started. If `ps` showed it already running when you arrived, it may be shared: leave it alone. Do **not** use `down -v` (or `--volumes`): it permanently deletes the trace database, and Phoenix has no automatic expiry, so the volume grows until you remove it on purpose. Plain `down` removes the containers but keeps the volume.

## What gets ingested (and what does not)

| Source | Path | Notes |
| --- | --- | --- |
| omp | omp's own OTLP exporter | needs `OTEL_EXPORTER_OTLP_ENDPOINT` (see below); sends nothing without it |
| Jev | **push**: `bin/jev-ask` emits one `conductor.jev` span per call | metadata only (profile, item, purpose, answer count, confidence numbers, latency, tokens) |
| ledger | **explicit ingestion**: run `bin/ledger-span` | reads `~/.conductor/orca-ledger.jsonl` and `~/.conductor/ledger/*/result.json`; nothing runs it automatically |
| Claude Code workers | OTLP via env (below) | spans only; not active until you apply the env |
| Codex | `[otel]` config plus `OTEL_RESOURCE_ATTRIBUTES` (below) | one isolated turn verified into Phoenix; **not activated** for Orca workers |
| `~/.conductor/judge.log` | not read | Jev spans are pushed at call time instead |
| `~/.conductor/events.log` | **not ingested at all** | no path exists yet |

Known gaps, stated plainly: the Collector does not tail `ledger`, `judge.log` or
`events.log`; storage is SQLite, not Postgres; Codex is not live; nothing
schedules `bin/ledger-span`. Codex emits ~1,280 internal
spans per turn; only `session_task.turn`, `handle_responses` and `codex.exec` survive.

## Collector policy (fail closed, all profiles)

The loopback receiver accepts payloads from any local process, so every
sender-controlled field is untrusted. Policy is derived **by the Collector**
and generated from field tables (`ops/observability/render_collector_config.py`;
`--check` fails if `otel-collector.yaml` or the field list below is stale).

* **Profiles.** `conductor.profile` on the *resource* must be a string that
  matches `CONDUCTOR_KNOWN_PROFILES` (pipe-separated, default `personal`, set in
  `docker-compose.yml`) and `^[a-z0-9][a-z0-9-]{0,31}$`. Missing, non-string,
  unknown, differently-cased or spoofed values go to the fixed project
  `conductor-quarantine`. The Phoenix project is always
  `conductor-<validated profile>`; a sender's `openinference.project.name` and a
  span-level `conductor.profile` are ignored/dropped.
* **Metadata only for every profile, including `personal`.** One shared ingress;
  `conductor.capture_content` is forced to `false`.
* **Allowlists, not blocklists**, in every context (resource, scope, span, span
  event). Attributes not listed below are deleted. This removes prompts,
  responses, tool arguments/results, OpenInference `input.*`/`output.*`/
  `llm.*_messages`, event and scope attributes, paths, hostnames, URLs and every
  stable identity field (`user.*`, `organization.id`, `session.id`, conversation,
  request and response IDs, emails).
* **Value rules, not truncation.** Every retained attribute must satisfy a type
  or known-value rule; a violation deletes the attribute (numbers, booleans,
  status codes) or replaces it with `other` (strings). A sentence in `model`,
  `stop_reason`, `conductor.purpose`, a token count and so on therefore never
  reaches Phoenix. Residual risk, stated plainly: a string field that is a
  single token (a model, item, purpose, ledger id or provider name) is still
  sender-chosen, so a hostile local sender can smuggle a 64-character
  no-whitespace string through it. The redaction processor (email, bearer, API
  key, JWT patterns) is the last scrub on those.
* **Names and status.** Span names must be known values; `chat <model>`-style
  names collapse to the bare kind, everything else becomes `unclassified` and
  the span is **dropped** (this also removes ~1,270 internal Codex spans per
  turn). Event and scope names become fixed strings; status text and
  `trace_state` are cleared.
* **Links are removed from every span.** Collector `0.165.0` supports
  `set(span.links, nil)`, which clears all link attributes, trace state and
  target IDs regardless of the (sender-controlled) instrumentation scope. There
  is no Claude Code exception. A `filter/drop` backstop drops any span that still
  has links after sanitizing, so a regression fails closed (the image pin and
  the probe guard against that). The probe verified, at Collector egress, a
  linked span that claims the Claude Code scope: it arrives with its metadata
  and zero links. Clients whose spans only differ by links are kept, not
  dropped, so there is no model-span loss from this rule.

Exact retained fields (generated):

<!-- fields:start (generated) -->

**Numbers** (int or double; anything else is deleted): `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`, `gen_ai.usage.cache_creation.input_tokens`, `gen_ai.usage.cache_write.input_tokens`, `gen_ai.response.time_to_first_chunk`, `omp.gen_ai.usage.total_tokens`, `omp.gen_ai.cost.estimated_usd`, `omp.gen_ai.cost.input_usd`, `omp.gen_ai.cost.output_usd`, `omp.gen_ai.agent.chats.count`, `omp.gen_ai.agent.chats.total_latency_ms`, `omp.gen_ai.agent.cost.estimated_usd.total`, `omp.gen_ai.agent.errors.count`, `omp.gen_ai.agent.step.count`, `omp.gen_ai.agent.step.number`, `omp.gen_ai.agent.tools.count`, `omp.gen_ai.agent.tools.ok.count`, `omp.gen_ai.agent.tools.error.count`, `omp.gen_ai.agent.tools.aborted.count`, `omp.gen_ai.agent.tools.blocked.count`, `omp.gen_ai.agent.tools.skipped.count`, `omp.gen_ai.agent.tools.timeout.count`, `omp.gen_ai.agent.tools.total_latency_ms`, `omp.gen_ai.agent.usage.input_tokens.total`, `omp.gen_ai.agent.usage.output_tokens.total`, `omp.gen_ai.agent.usage.total_tokens.total`, `omp.gen_ai.agent.usage.cache_read.input_tokens.total`, `omp.gen_ai.agent.usage.cache_creation.input_tokens.total`, `omp.gen_ai.agent.usage.reasoning.output_tokens.total`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_creation_tokens`, `duration_ms`, `first_content_ms`, `ttft_ms`, `interaction.duration_ms`, `interaction.sequence`, `attempt`, `codex.turn.token_usage.input_tokens`, `codex.turn.token_usage.output_tokens`, `codex.turn.token_usage.total_tokens`, `codex.turn.token_usage.cached_input_tokens`, `codex.turn.token_usage.non_cached_input_tokens`, `codex.turn.token_usage.cache_write_input_tokens`, `codex.turn.token_usage.reasoning_output_tokens`, `codex.usage.total_tokens`, `codex.usage.reasoning_output_tokens`, `conductor.answer_count`, `conductor.latency_s`, `conductor.confidence_min`, `conductor.confidence_mean`, `conductor.requests`, `conductor.duration_s`, `conductor.cost_api_equiv_usd`, `conductor.exit_code`

**Booleans** (anything else deleted): `success`

**HTTP status codes** (int, or a string of exactly 100-599; else deleted): `http.response.status_code`, `http.status_code`

**Strings** (full match of the rule, otherwise replaced by `other`):

| Attribute | Allowed value (regex) |
| --- | --- |
| `gen_ai.request.model` | `^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,63}$` |
| `gen_ai.response.model` | `^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,63}$` |
| `model` | `^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,63}$` |
| `gen_ai.provider.name` | `^[a-z][a-z0-9_.-]{0,31}$` |
| `gen_ai.system` | `^[a-z][a-z0-9_.-]{0,31}$` |
| `gen_ai.operation.name` | `^(chat|invoke_agent|execute_tool|text_completion|embeddings|generate_content)$` |
| `stop_reason` | `^(end_turn|stop|tool_use|toolUse|tool_calls|max_tokens|length|stop_sequence|content_filter|refusal|pause_turn|error|aborted|timeout|completed|cancelled)$` |
| `conductor.stop_reason` | `^(end_turn|stop|tool_use|toolUse|tool_calls|max_tokens|length|stop_sequence|content_filter|refusal|pause_turn|error|aborted|timeout|completed|cancelled)$` |
| `span.type` | `^(interaction|llm_request|tool|tool_execution|hook|blocked_on_user)$` |
| `speed` | `^(normal|fast)$` |
| `effort` | `^(minimal|low|medium|high|xhigh|max|none)$` |
| `omp.gen_ai.request.reasoning.effort` | `^(minimal|low|medium|high|xhigh|max|none)$` |
| `llm_request.context` | `^[a-z][a-z_-]{0,31}$` |
| `query_source_safe` | `^[a-z][a-z_-]{0,31}$` |
| `error.type` | `^[A-Za-z][A-Za-z0-9_.]{0,63}$` |
| `conductor.item` | `^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$` |
| `conductor.purpose` | `^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$` |
| `conductor.ledger.id` | `^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$` |
| `conductor.ledger.role` | `^[a-z][a-z_-]{0,31}$` |
| `conductor.ledger.status` | `^[a-z][a-z_-]{0,31}$` |

**Span names** (known values; anything else becomes `unclassified` and the span is dropped; a leading `chat `, `invoke_agent ` or `execute_tool ` suffix is collapsed to the bare kind): `chat|invoke_agent|execute_tool|conductor[.](jev|ledger)|claude_code[.](interaction|llm_request|tool|tool[.]blocked_on_user|tool[.]execution|hook)|session_task[.]turn|handle_responses|codex[.]exec`

**Resource attributes kept**: `conductor.profile`, `conductor.capture_content`, `openinference.project.name`, `service.name`, `service.version`, `telemetry.sdk.name`, `telemetry.sdk.language`, `telemetry.sdk.version`, `os.type`, `host.arch`, `process.runtime.name`, `process.runtime.version`; string values of all except the three Collector-derived `conductor.*`/`openinference.*` ones must match `^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$` or become `other`.

<!-- fields:end -->

Validate and probe the policy with the pinned image (disposable container on
`127.0.0.1:14318`, synthetic data, file exporter standing in for Phoenix so the
Collector's egress is observed directly; touches nothing else):

```sh
python3 ops/observability/render_collector_config.py --check   # config + this field list are current
docker run --rm --network none -e CONDUCTOR_KNOWN_PROFILES=personal \
  -e OTLP_GRPC_ENDPOINT=127.0.0.1:4317 -e OTLP_HTTP_ENDPOINT=127.0.0.1:4318 \
  -e PHOENIX_ENDPOINT=http://127.0.0.1:6006 \
  -v "$PWD/ops/observability/otel-collector.yaml:/etc/otelcol/config.yaml:ro" \
  otel/opentelemetry-collector-contrib:0.165.0@sha256:e40d61f10c9a617cca1ffd1be4d7e2b3a4b0f0001798ff07e58cabe82e618cea \
  validate --config=/etc/otelcol/config.yaml
python3 ops/observability/collector_probe.py            # exit 0 iff all assertions hold
O1_DOCKER_TESTS=1 python3 -I -m unittest discover -s tests -t .   # same probe inside the suite
```

### New profile

1. Add it to `CONDUCTOR_KNOWN_PROFILES` (for example
   `CONDUCTOR_KNOWN_PROFILES='personal|client-a' docker compose -f ops/observability/docker-compose.yml up -d --no-deps --force-recreate otel-collector`).
2. Give its senders `conductor.profile=client-a` (resource attribute). Its
   Phoenix project `conductor-client-a` appears on first span. Nothing else
   to set; there is no per-profile content switch.

### Content capture

Off for every profile; there is no switch. Enabling it would need a separate,
explicitly approved content-enabled receiver and pipeline, which this change
deliberately does not add. Prompt/response bodies stay in the local agent
transcripts, not in Phoenix.

## omp

`omp 19.1.0` has `telemetry.otlpExportEnabled=true`, which is only a gate. With
no `OTEL_EXPORTER_OTLP_ENDPOINT` (or trace-specific endpoint) it exports
nothing; there is no default endpoint. To send:

```sh
export OTEL_TRACES_EXPORTER=otlp OTEL_LOGS_EXPORTER=none OTEL_METRICS_EXPORTER=none
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318
export OTEL_RESOURCE_ATTRIBUTES='conductor.profile=personal'
omp -p --model @chore 'Reply exactly: observability-ok'
```

`ops/observability/omp-telemetry-off.yml` disables the exporter for comparisons.
Measured overhead: indistinguishable from run-to-run model latency
(on 1.7-3.7 s, off 1.9-2.6 s, 3 runs each).

## Toolkit emitter (`conductor_orca/otel.py`)

* Loopback only. The endpoint (explicit argument, `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`
  or `OTEL_EXPORTER_OTLP_ENDPOINT`) must be `http://127.0.0.1:4318/v1/traces` or
  `http://[::1]:4318/v1/traces`: scheme `http`, literal address (not
  `localhost`, no hostnames or numeric aliases), port 4318, exact path, no
  credentials, query or fragment. Anything else is rejected before any socket is
  opened. The transport ignores `*_proxy` variables and refuses redirects.
* Best effort: a rejected endpoint, down Collector or HTTP error never fails the
  tool; one line per process is appended to `~/.conductor/otel.log`.
* `bin/jev-ask` builds its span inside a guard, so malformed judge metadata
  (bad latency, non-dict usage, non-dict answers) cannot change the judge
  result. Answers are never exported; error text is not exported either.

## Ledger export (`bin/ledger-span`)

```sh
CONDUCTOR_PROFILE=personal bin/ledger-span
```

Delivery semantics are **at-least-once with a local checkpoint, not
exactly-once**:

* A record is marked sent (in `~/.conductor/ledger-span-state.json`) only after
  the Collector accepted its span. Failed sends stay unsent and retry next run.
* Exporters are serialized with an exclusive lock on the state file's `.lock`.
* The checkpoint is test-written before anything is sent; if it is not writable
  nothing is sent and the result reports `state_saved:false` with an error.
* If saving fails after spans were accepted, the run stops and reports
  structured partial progress (`exported`, `unsaved`, `state_saved:false`,
  `error`) and exits 2. Those records stay unmarked and will be re-sent.
* Each span's trace/span ID is derived from the record fingerprint, so a re-send
  reuses the same IDs. Whether the backend collapses such a duplicate is a
  property of Phoenix, not a guarantee of this tool. Observed once on Phoenix 15.10:
  two synthetic records exported twice with the same IDs appeared once each.

Output is one JSON object; exit 0 means no error, 2 means lock/checkpoint
trouble.

### What `ledger-span` sends

- **It sends your real ledger.** Defaults: `~/.conductor/orca-ledger.jsonl` plus every `~/.conductor/ledger/*/result.json`. Run it for real only when you mean to send those records' metadata to your local Phoenix: `CONDUCTOR_PROFILE=<profile> bin/ledger-span`. To send something else, pass `--ledger`, `--results` (a glob; point it at a path that matches nothing to skip the default result files), `--state` and `--profile`. A ledger appended through an [installed wrapper](install.md#owned-writes-and-side-effects-complete-list) lives at `<project>/.conductor-orca/state/orca-ledger.jsonl`, not under `~/.conductor/`, and `ledger-span` has no wrapper: pass that path with `--ledger`.
- **Output** is one JSON object: `exported`, `skipped`, `failed`, `state_saved`, `error`. **Exit 0 does not mean delivered.** A down Collector gives exit 0 with `failed` above 0; read `exported`.
- **Checkpoint.** A re-run reports records already marked sent under `skipped`; the delivery semantics are above.
- **Profile decides the Phoenix project.** The project is `conductor-<profile>`. The profile comes from `--profile`, else a `profile` field in the record, else `CONDUCTOR_PROFILE`, else `personal`. A line written by `bin/ledger-append` has a `company` field, which is **not** used for routing. The Collector accepts only profiles listed in `CONDUCTOR_KNOWN_PROFILES` (default `personal`); anything else lands in `conductor-quarantine`.
- **A span cannot be moved to another project afterwards.** Its trace and span IDs are derived from the ledger source path and the record content, not from the profile or the checkpoint file, and Phoenix keeps the first span it saw for an ID. Measured on a throwaway Phoenix 15.10.0 with one synthetic record that first went to `conductor-personal`:
  - Exporting the **same file** again with a different `--profile` and a fresh `--state` made the sender print `exported: 1`, but neither project changed: still one row in `conductor-personal`, none in `conductor-quarantine`. The sender's count only says the Collector accepted the request. To know what happened, query the intended project and match the record's `id`.
  - Exporting a **copy at a new path** with a fresh `--state` created a distinct second observation: one row in each project, and the first row stayed where it was.
  - For real data, do not rewrite, copy or re-point the production ledger to "move" rows, and do not delete quarantine rows: they are evidence of what was sent. Fix the profile upstream (the sender's `--profile` / `CONDUCTOR_PROFILE`, the record's `profile` field, or add the profile to `CONDUCTOR_KNOWN_PROFILES`) so that future records route correctly.
- **Only some record fields become attributes.** Where a field has alternatives, the exporter takes the **first truthy value** in the order shown. Missing, `null`, `""`, `[]`, `0` and `false` are all falsy and let the next alternative be tried; any other value is taken as it is. These rules only choose which field is read. They do not check that a value is a good identifier or model name: the Collector applies its own value rules afterwards (for example it stores a model name that fails them as `other`; see [Collector policy](#collector-policy-fail-closed-all-profiles)).

  | Phoenix attribute | Taken from |
  |---|---|
  | `conductor.ledger.id` | `id`, then `task_id`, then `run_id` |
  | `conductor.ledger.role` | `role` |
  | `conductor.ledger.status` | `status`, then `outcome` |
  | `gen_ai.request.model` | see **Model** below |
  | `gen_ai.provider.name` | `provider_slot`, then `provider` |
  | `gen_ai.usage.input_tokens` | `usage.input`, then `usage.input_tokens` (see **Numbers**) |
  | `gen_ai.usage.output_tokens` | `usage.output`, then `usage.output_tokens` (see **Numbers**) |
  | `conductor.duration_s` | `duration_s`, then `latency_s` (see **Numbers**) |
  | `conductor.cost_api_equiv_usd` | `cost_api_equiv_usd` only (see **Numbers**) |
  | `conductor.requests`, `conductor.exit_code`, `conductor.stop_reason` | `requests`; `exit`; `stopReason`, then `stop_reason` (a stop reason outside the Collector's known list is stored as `other`) |

  **Model.** First the exporter picks a collection: `resolved_models` if it is truthy, otherwise `models`. If that pick is a non-empty list, the span takes **its first entry, whatever it is**. There is no fallback from that entry to a later one, to the other list, or to `model`: an empty-string first entry is stored as `other`, and a `null` first entry leaves the attribute absent. If the pick is not a non-empty list (neither field is set, or it is a string instead of a list), the span takes the plain `model` field. A truthy non-list `resolved_models` also wins the pick, so it hides a valid `models`. Checked in Phoenix: `resolved_models: []` with `models: ["a"]` gave `a`; `resolved_models: ["x"]` gave `x` even with `models` and `model` set; `resolved_models: "s"` with `models: ["a"]` and `model: "m"` gave `m`; `resolved_models: [""]` gave `other`; `resolved_models: [null, "second"]` gave no model; `models: []` with `model: "m"` gave `m`.

  **Numbers** (tokens, duration, cost, `requests`, `exit`). Only these fields must be real numbers, and the check happens after the alternative is chosen. A string such as `"5"` or a boolean is dropped, and when that value was the truthy first choice the other alternative is **not** tried. A zero behaves in three different ways, depending on whether the field has an alternative:

  | Record | Phoenix shows |
  |---|---|
  | `usage.input: 0`, `usage.input_tokens: 111` | `111`: the primary zero is falsy, so the fallback is used |
  | `usage.input: 0`, `usage.input_tokens: 0` | `0`: the fallback zero is kept |
  | `usage.input_tokens: 0` only | `0` |
  | `usage.input: 0` only | absent: the lone primary zero is dropped and there is no fallback |
  | `usage.input: "5"`, `usage.input_tokens: 111` | absent: the truthy string wins, is rejected, and the fallback is not tried |
  | `duration_s: 0`, `latency_s: 8` | `8`; `duration_s: 0` alone, or `duration_s: "9"` with `latency_s: 8`, is absent |
  | `cost_api_equiv_usd: 0` | `0`: cost has no alternative, so a zero is kept; the string `"0.05"` is absent |
  | `requests: 0`; `exit: 0` | `0` for each: neither field has an alternative, so a zero is kept and an `exit` of `0` (success) stays visible; the strings `"3"` and `"0"` are absent |

  Output tokens follow the same rules as input tokens. So for tokens and duration, **absent means one of: missing, a lone primary zero, or a non-number**. For cost, `requests` and `exit`, which have no alternative, **absent means missing or a non-number**, and a recorded `0` is shown as `0`. Open the ledger record to tell which; do not read absent as "no tokens used", "free" or "exit succeeded".

  The fixture record `tests/fixtures/ledger-record.json` has no `id`, `model`, `usage` or `duration_s`, so it exports only role, status and provider. **To be able to find a task in Phoenix, give its record an `id`** (letters, digits and `. _ : -`, at most 64 characters, for example a task slug). `item` and `dispatch` are not exported.
- **Time is export time.** The span ends when `ledger-span` ran and starts `duration_s` earlier. The time window in Phoenix therefore selects when you exported, not when the task ran.

Other senders (omp, Claude Code, Jev) use different span names and have no `conductor.ledger.*` attributes; they are not tied to a task id, so do not count them as tasks.

## Evaluating a task in Phoenix

This part assumes records were appended with `ledger-append` and sent with `ledger-span`. `BASE_SHA` and `HEAD_SHA` below are the pre-change and final commits of the README's [worked example](../README.md#worked-example-from-request-to-accepted-change).

1. **Pick the project.** Open **Projects** and choose `conductor-<profile>` (for example `conductor-personal`). `conductor-quarantine` holds spans whose profile was missing or unknown. Phoenix may also show a `default` project of its own.
2. **Set the time window** at the top right (the default is the last 7 days). Make it cover the moment you ran `ledger-span`.
3. **Find the task.** On the **Spans** tab, type a filter such as the one below. In the version checked (Phoenix 15.10.0) the nested form matches and the flat form `attributes['conductor.ledger.id']` returns nothing.

   ```text
   attributes['conductor']['ledger']['id'] == 'my-task-slug'
   ```

   Ledger spans are root spans; each is its own trace.
4. **Read the span.** Status, duration, and under attributes: `conductor.ledger.status`, role, model, provider, token counts, `conductor.duration_s`, `conductor.cost_api_equiv_usd`.
5. **Separate three things:** what was recorded (the attributes), what is absent (no attribute, or no span at all), and what was never checked here (code quality). Use the rubric below.

**Rubric.** Read it top to bottom; stop at the first row that applies.

| Observed signal | Interpretation | Next action |
|---|---|---|
| No `conductor-*` project, or the project has zero spans | Telemetry is not arriving, or nothing was exported. This says nothing about the task | Check `ps` and the health URL; re-run `ledger-span` and read `exported`; if sends failed, see `~/.conductor/otel.log`. Only senders on loopback `127.0.0.1:4318` work |
| Spans only in `conductor-quarantine`, or an empty `conductor-<profile>` while quarantine has data | The profile was missing, wrongly cased or not in `CONDUCTOR_KNOWN_PROFILES` | Keep the quarantine rows as evidence. Fix the profile upstream for **future** records (see [A span cannot be moved](#what-ledger-span-sends)). Do not copy or rewrite the production ledger to move rows, and do not trust `exported: 1` from a retry: the same source and record keeps its first row, so check both projects for the record's `id` |
| The filter finds nothing but the project has ledger spans | The record has no `id`, or the filter used the flat key, or the window misses the export time | Check the record fields, use the nested filter, widen the window |
| `conductor.ledger.status` = `accepted` / `send_back` / `failed` | The recorded outcome, as the conductor wrote it. It is not proof that the change is good | For quality, look at `report-check` output for the exact `HEAD_SHA` and the independent reviewer's verdict on that same SHA |
| Green check on a span whose recorded outcome is `failed` or `send_back` | The span turns red only when the record has an `error` field or its `status` is `error` or `failed`. A record that uses `outcome` (as `bin/ledger-append` lines do) or a status such as `send_back` stays green | Trust `conductor.ledger.status`, not the span colour. Absence of red is not absence of failures |
| An attribute such as model, tokens, duration or cost is absent | The record did not carry a usable value: it was missing, a lone primary zero, or not a number (see [What `ledger-span` sends](#what-ledger-span-sends)). Absent is not zero | Open the ledger record and fix the field at the source before drawing conclusions |
| Latency | Phoenix latency equals `conductor.duration_s` for these spans (the span is built from it). It is the recorded task duration, not queue time or review time | Compare only tasks with the same role, model and comparable scope |
| Token counts and cost | Tokens are as recorded. `conductor.cost_api_equiv_usd` is an API-price estimate, not a bill. Phoenix's own **Total Cost** is computed from its model price table and can read `$0` for these spans | Use tokens for relative size; take real spend from your provider's own usage view |
| Span count versus task count | One span is one ledger record, not one task: send-back rounds, retries and at-least-once re-sends add spans, and other senders add unrelated spans | Count distinct `conductor.ledger.id` values over like-for-like records, not rows |

### A synthetic worked example

All values here are invented. Run it only against a stack you own and that holds no real data: the two spans stay in the Phoenix volume until that volume is deleted. `--results` points at a path that matches nothing, so no real result files are read; the ledger and checkpoint live in a temporary directory.

Two checks matter, and they are different. `/healthz` answers **Phoenix is up**. It says nothing about whether the Collector is up, whether a sender can reach it, or whether a span was kept. The proof that **ingestion works** is that the two synthetic records show up, with the expected status, in the intended project. The block therefore sends with an explicit `--endpoint http://127.0.0.1:4318/v1/traces` on every export, so a stray `OTEL_EXPORTER_OTLP_*` variable in your shell cannot redirect it, and then queries Phoenix for the two ids. Each run builds its ids from a random UUID (not from the clock), so two runs do not share ids and earlier rows cannot satisfy the check. Freshness comes from `uuid4`; the block's own test is only a **format check** that the generator printed exactly 32 lowercase hex characters (a failing, short, overlong, uppercase or non-hex generator stops the block before anything is sent). With the stack from [Run it](#run-it) running, from the repository root:

```sh
(
set -eu
D="$(mktemp -d)"
trap 'rm -rf "$D"' EXIT
EP=http://127.0.0.1:4318/v1/traces
U="$(python3 -c 'import uuid; print(uuid.uuid4().hex)')" || U=
case "$U" in *[!0-9a-f]*) U= ;; esac
[ "${#U}" -eq 32 ] || { echo "FAIL: could not generate a 32-character lowercase hex tag" >&2; exit 1; }
TAG="demo-$U"
echo "tag: $TAG"
cat > "$D/ledger.jsonl" <<EOF
{"id":"$TAG-1","role":"implement","status":"accepted","model":"demo/model-a","provider":"demo","duration_s":42,"usage":{"input":1200,"output":300},"cost_api_equiv_usd":0.05}
{"id":"$TAG-2","role":"implement","status":"send_back","model":"demo/model-a","provider":"demo","duration_s":95,"usage":{"input":2600,"output":900},"cost_api_equiv_usd":0.12}
EOF
out="$(bin/ledger-span --endpoint "$EP" --ledger "$D/ledger.jsonl" --results "$D/none/*.json" --state "$D/state.json" --profile personal)"
echo "$out"
case "$out" in
  *'"exported": 2'*) echo "ok   Collector accepted 2 spans" ;;
  *) echo "FAIL: Collector did not accept both spans; is the stack up on 127.0.0.1:4318?" >&2; exit 1 ;;
esac
python3 - "$TAG" <<'PY'
import json, sys, time, urllib.error, urllib.request
tag = sys.argv[1]
url = "http://127.0.0.1:6006/v1/projects/conductor-personal/spans?limit=100"
want = {tag + "-1": "accepted", tag + "-2": "send_back"}
for _ in range(30):
    try:
        rows = json.load(urllib.request.urlopen(url))["data"]
    except (urllib.error.URLError, ValueError):
        rows = []  # on a fresh stack the project does not exist until the first span is processed
    got = {r["attributes"].get("conductor.ledger.id"): r["attributes"].get("conductor.ledger.status") for r in rows}
    if all(got.get(k) == v for k, v in want.items()):
        print("PASS: both synthetic records are in project conductor-personal with the expected status")
        sys.exit(0)
    time.sleep(1)
print("FAIL: records not found in conductor-personal; checked ids %s" % sorted(want), file=sys.stderr)
sys.exit(1)
PY
)
```

Expected: `tag: demo-<32 hex characters>`, the sender's JSON with `"exported": 2` and `"failed": 0`, then `ok   Collector accepted 2 spans`, then `PASS: both synthetic records are in project conductor-personal with the expected status`, exit 0. If Phoenix is up but the Collector is not, the block stops at the first `FAIL` with exit 1, because `/healthz` would still say `OK`. If the Collector accepts spans but they land elsewhere (for example a profile that is not in `CONDUCTOR_KNOWN_PROFILES`), the second check fails with exit 1 after waiting up to 30 seconds. On a brand-new stack the project only appears once Phoenix has processed the first span, so the check keeps polling instead of failing at once. A failed send can also append a line to `~/.conductor/otel.log`.

In the UI: project `conductor-personal`, a wide time window, **Spans** tab. The block prints its tag first (`demo-` plus 32 hex characters); use it in the filters. What you should see, and how to read it:

| What you see | Reading |
|---|---|
| Two new rows named `conductor.ledger` (on a fresh stack, **Total Traces** 2) | Two ledger records. Total Traces counts every trace in the project, including earlier runs, so on a used stack read the rows whose id carries your tag |
| Filter `attributes['conductor']['ledger']['id'] == '<tag>-2'` shows one row: `send_back`, 95 s, 2600 in / 900 out, estimate 0.12 | The conductor recorded a send-back. That is an outcome, not a verdict on the code. Next: read the reviewer's findings and re-run `report-check` with the same `BASE_SHA` at the fixed `HEAD_SHA` |
| `<tag>-1`: `accepted`, 42 s, 1200 in / 300 out, estimate 0.05 | Recorded as accepted. Quality still rests on exact-SHA tests and independent review, which are not in Phoenix |
| Stats show **Total Cost** `$0` although the attributes carry 0.05 and 0.12 | Phoenix prices tokens with its own table, which does not know `demo/model-a`. The `conductor.cost_api_equiv_usd` attribute is the estimate to read |
| Task 2 took longer and used more tokens than task 1 | Two points, possibly different scope: not a like-for-like comparison and not a trend. Compare same role, same model, similar size, over more records |

Running the block again creates two more spans with a new tag, so the project then holds four rows for four distinct ids. Count distinct ids, not rows.

The checks behind this example were run on a throwaway, isolated pair of containers with synthetic data and on non-default host ports, not on a shared stack.

## Orca-launched workers (optional; nothing here is applied for you)

Orca workers inherit the Orca app's environment. These stage trace-only,
metadata-first settings for apps launched later in this login session; they do
not affect the running Orca process, and Orca must be fully quit and reopened to
pick them up:

```sh
launchctl setenv OTEL_TRACES_EXPORTER otlp
launchctl setenv OTEL_LOGS_EXPORTER none
launchctl setenv OTEL_METRICS_EXPORTER none
launchctl setenv OTEL_EXPORTER_OTLP_PROTOCOL http/protobuf
launchctl setenv OTEL_EXPORTER_OTLP_ENDPOINT http://127.0.0.1:4318
launchctl setenv OTEL_RESOURCE_ATTRIBUTES 'conductor.profile=personal'
launchctl setenv CONDUCTOR_PROFILE personal
launchctl setenv CLAUDE_CODE_ENABLE_TELEMETRY 1
launchctl setenv CLAUDE_CODE_ENHANCED_TELEMETRY_BETA 1
launchctl setenv OTEL_LOG_USER_PROMPTS 0
launchctl setenv OTEL_LOG_TOOL_DETAILS 0
launchctl setenv OTEL_LOG_TOOL_CONTENT 0
launchctl setenv OTEL_LOG_ASSISTANT_RESPONSES 0
```

Or set the same key/values in Orca's agent environment settings. Undo with
`launchctl unsetenv <NAME>` for each name.

**Claude Code** (2.1.330) emits trace spans only when **both**
`CLAUDE_CODE_ENABLE_TELEMETRY=1` and `CLAUDE_CODE_ENHANCED_TELEMETRY_BETA=1` are
set, with `OTEL_TRACES_EXPORTER=otlp`. Keep the four `OTEL_LOG_*` flags at `0`
(explicitly off). The Collector would drop content anyway; the flags keep it from
leaving the process at all. Verified cheap-turn recipe that touches no global
config:

```sh
cd "$(mktemp -d)" && CLAUDE_CODE_ENABLE_TELEMETRY=1 CLAUDE_CODE_ENHANCED_TELEMETRY_BETA=1 \
  OTEL_TRACES_EXPORTER=otlp OTEL_LOGS_EXPORTER=none OTEL_METRICS_EXPORTER=none \
  OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318 \
  OTEL_LOG_USER_PROMPTS=0 OTEL_LOG_TOOL_DETAILS=0 OTEL_LOG_TOOL_CONTENT=0 OTEL_LOG_ASSISTANT_RESPONSES=0 \
  OTEL_RESOURCE_ATTRIBUTES='conductor.profile=personal' \
  claude -p --model haiku --no-session-persistence --setting-sources "" \
    --strict-mcp-config --mcp-config '{"mcpServers":{}}' --tools "" -- 'Reply exactly: ok'
```

**Codex** (`codex-cli 0.171.0`) reads telemetry from its user-level `[otel]`
configuration, and its `span_attributes` are span-level only, so the profile must
also arrive as a *resource* attribute: set `OTEL_RESOURCE_ATTRIBUTES` in the
worker environment (without it the spans go to `conductor-quarantine`; Codex's
own `env` resource attribute is not used for routing). You may merge this
into `~/.codex/config.toml` (nothing in this repository touches it):

```toml
[otel]
environment = "personal"
exporter = "none"
metrics_exporter = "none"
log_user_prompt = false
log_agent_responses = false
trace_exporter = { otlp-http = { endpoint = "http://127.0.0.1:4318/v1/traces", protocol = "binary", headers = {} } }
```

Verified isolated, per-invocation recipe (nothing written to `~/.codex/config.toml`;
`--ephemeral` skips session persistence):

```sh
cd "$(mktemp -d)" && OTEL_RESOURCE_ATTRIBUTES='conductor.profile=personal' codex exec --ephemeral \
  --skip-git-repo-check -s read-only -C "$PWD" -c 'otel.environment="personal"' -c 'otel.exporter="none"' \
  -c 'otel.metrics_exporter="none"' -c 'otel.log_user_prompt=false' -c 'otel.log_agent_responses=false' \
  -c 'otel.trace_exporter={otlp-http={endpoint="http://127.0.0.1:4318/v1/traces",protocol="binary",headers={}}}' \
  'Reply exactly: ok'
```

For another profile change `OTEL_RESOURCE_ATTRIBUTES` and add the profile to
`CONDUCTOR_KNOWN_PROFILES`. Runtime limits: the user's global Codex hooks still
run during `codex exec` (they are outside this change); the turn used the
account's normal model.

## Privacy summary

Loopback ports only; metadata-only allowlists with value rules on every resource/scope/span/event; links removed;
unknown profiles quarantined; identity fields never stored; redaction on what
remains; Phoenix data lives in one named volume with no TTL. Spans exported
before this policy existed (for example earlier omp spans that carried
session/user identifiers) stay in the Phoenix volume until it is pruned.

## Known limitations / rollout items

* `events.log` is not ingested; `judge.log` is not tailed; `bin/ledger-span` is
  manual; Codex is not activated; this repository applies no worker env.
* Single-token string fields remain sender-chosen (see Value rules).
* Ledger delivery is at-least-once, not exactly-once.
* SQLite, not Postgres, backs Phoenix.
