"""Convert conductor ledgers into OTLP spans, at-least-once with a local checkpoint.

Delivery semantics (not exactly-once): a record is marked sent only after the
loopback Collector accepted it, and the checkpoint is written after that.  A
crash or checkpoint-write failure between the two can re-send a record later.
Each span carries trace/span IDs derived from the record fingerprint, so a
re-send reuses the same IDs; the backend may collapse or duplicate it, and that
behavior is not guaranteed by this tool.
"""
import fcntl
import glob
import hashlib
import json
import os
import time

from conductor_orca.common import exclusive_temp
from conductor_orca.otel import emit_span


DEFAULT_LEDGER = os.path.expanduser("~/.conductor/orca-ledger.jsonl")
DEFAULT_RESULTS = os.path.expanduser("~/.conductor/ledger/*/result.json")
DEFAULT_STATE = os.path.expanduser("~/.conductor/ledger-span-state.json")


def _canonical(record):
    return json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _fingerprint(source, record):
    return hashlib.sha256((source + "\0" + _canonical(record)).encode("utf-8")).hexdigest()


def _load_state(path):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return set(data.get("sent", []))
    except (OSError, ValueError, TypeError):
        return set()


def _save_state(path, sent):
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    temporary = None
    try:
        # exclusive create under an unpredictable name: a link planted at a guessable name cannot redirect the write.
        # 0o666 keeps the mode a plain open(..., "w") gave the file (the umask applies).
        fd, temporary = exclusive_temp(directory, os.path.basename(path) + ".", 0o666)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"version": 1, "sent": sorted(sent)}, handle, indent=2)
            handle.write("\n")
        os.replace(temporary, path)
    except BaseException:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass
        raise


class _StateLock:
    """Exclusive advisory lock so concurrent exporters cannot interleave load/send/save."""

    def __init__(self, state_path, wait_s=30.0):
        self.path = state_path + ".lock"
        self.wait_s = wait_s
        self.handle = None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        self.handle = open(self.path, "a+")
        deadline = time.monotonic() + self.wait_s
        while True:
            try:
                fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError:
                if time.monotonic() >= deadline:
                    self.handle.close()
                    raise TimeoutError("another ledger-span exporter holds %s" % self.path)
                time.sleep(0.05)

    def __exit__(self, *args):
        try:
            fcntl.flock(self.handle, fcntl.LOCK_UN)
        finally:
            self.handle.close()


def _records(ledger_path, results_pattern):
    if os.path.isfile(ledger_path):
        with open(ledger_path, encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, 1):
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict):
                    yield "%s:%d" % (ledger_path, line_number), record
    for path in sorted(glob.glob(results_pattern)):
        try:
            with open(path, encoding="utf-8") as handle:
                record = json.load(handle)
        except (OSError, ValueError):
            continue
        if isinstance(record, dict):
            yield path, record


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _attributes(source, record):
    usage = record.get("usage") if isinstance(record.get("usage"), dict) else {}
    models = record.get("resolved_models") or record.get("models")
    return {
        "conductor.ledger.id": record.get("id") or record.get("task_id") or record.get("run_id"),
        "conductor.ledger.role": record.get("role"),
        "conductor.ledger.status": record.get("status") or record.get("outcome"),
        "gen_ai.request.model": models[0] if isinstance(models, list) and models else record.get("model"),
        "gen_ai.provider.name": record.get("provider_slot") or record.get("provider"),
        "gen_ai.usage.input_tokens": _number(usage.get("input") or usage.get("input_tokens")),
        "gen_ai.usage.output_tokens": _number(usage.get("output") or usage.get("output_tokens")),
        "conductor.requests": _number(record.get("requests")),
        "conductor.duration_s": _number(record.get("duration_s") or record.get("latency_s")),
        "conductor.cost_api_equiv_usd": _number(record.get("cost_api_equiv_usd")),
        "conductor.exit_code": _number(record.get("exit")),
        "conductor.stop_reason": record.get("stopReason") or record.get("stop_reason"),
    }


def _ids(fingerprint):
    digest = bytes.fromhex(fingerprint)
    return digest[:16], hashlib.sha256(b"span" + digest).digest()[:8]


def _result(state_path, **fields):
    result = {"exported": 0, "skipped": 0, "failed": 0, "state": state_path,
              "state_saved": True, "unsaved": 0, "error": None}
    result.update(fields)
    return result


def export(ledger_path=DEFAULT_LEDGER, results_pattern=DEFAULT_RESULTS,
           state_path=DEFAULT_STATE, profile=None, endpoint=None, emitter=emit_span,
           checkpoint_every=20, lock_wait_s=30.0):
    """Send unsent records. Returns structured progress; never raises on I/O trouble."""
    try:
        lock = _StateLock(state_path, lock_wait_s)
        lock.__enter__()
    except (OSError, TimeoutError) as error:
        return _result(state_path, state_saved=False, error="lock: %s" % error)
    try:
        sent = _load_state(state_path)
        try:  # fail before sending anything if the checkpoint cannot be written
            _save_state(state_path, sent)
        except OSError as error:
            return _result(state_path, state_saved=False, error="checkpoint not writable: %s" % error)
        exported = skipped = failed = unsaved = 0
        for source, record in _records(ledger_path, results_pattern):
            fingerprint = _fingerprint(source, record)
            if fingerprint in sent:
                skipped += 1
                continue
            duration = _number(record.get("duration_s") or record.get("latency_s")) or 0
            end_ns = time.time_ns()
            trace_id, span_id = _ids(fingerprint)
            ok = emitter(
                "conductor.ledger", _attributes(source, record),
                profile=profile or record.get("profile"),
                start_ns=end_ns - int(max(0, duration) * 1_000_000_000), end_ns=end_ns,
                status="error" if (record.get("error") or record.get("status") in ("error", "failed")) else "ok",
                endpoint=endpoint, trace_id=trace_id, span_id=span_id,
            )
            if not ok:
                failed += 1
                continue
            sent.add(fingerprint)
            exported += 1
            unsaved += 1
            if unsaved >= checkpoint_every:
                try:
                    _save_state(state_path, sent)
                    unsaved = 0
                except OSError as error:
                    return _result(state_path, exported=exported, skipped=skipped, failed=failed,
                                   state_saved=False, unsaved=unsaved,
                                   error="checkpoint write failed after accepted spans: %s" % error)
        if unsaved:
            try:
                _save_state(state_path, sent)
                unsaved = 0
            except OSError as error:
                return _result(state_path, exported=exported, skipped=skipped, failed=failed,
                               state_saved=False, unsaved=unsaved,
                               error="checkpoint write failed after accepted spans: %s" % error)
        return _result(state_path, exported=exported, skipped=skipped, failed=failed)
    finally:
        lock.__exit__()


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(prog="ledger-span", description="Export conductor ledger records as idempotent OTLP spans")
    parser.add_argument("--ledger", default=DEFAULT_LEDGER)
    parser.add_argument("--results", default=DEFAULT_RESULTS, help="glob for result.json records")
    parser.add_argument("--state", default=DEFAULT_STATE)
    parser.add_argument("--profile")
    parser.add_argument("--endpoint")
    args = parser.parse_args(argv)
    result = export(args.ledger, args.results, args.state, args.profile, args.endpoint)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["error"] is None else 2
