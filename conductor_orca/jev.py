"""Thin wrapper around `conductor.py judge` (TypeSafe Jev) with an append-only call log."""
import json
import os
import subprocess
import sys
import time

from conductor_orca import common, otel
from .schema import SCHEMA_VERSION

DEFAULT_LOG = os.path.expanduser("~/.conductor/judge.log")


class JevError(Exception):
    pass


def conductor_path():
    return common.conductor_path()


def log_path():
    return os.environ.get("JEV_LOG") or DEFAULT_LOG


def _confidences(answers):
    out = {}
    for name, a in (answers.items() if isinstance(answers, dict) else ()):
        if isinstance(a, dict) and "confidence" in a:
            out[name] = a["confidence"]
    return out


def _append_log(entry):
    path = log_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def ask(questions, state=None, profile=None, item=None, purpose=None, model=None, timeout=None):
    """Run one Jev call, log it, return the parsed answer. Raises JevError (also logged)."""
    questions_json = questions if isinstance(questions, str) else json.dumps(questions)
    cmd = [sys.executable, conductor_path(), "judge", "--questions", questions_json]
    if state is not None:
        cmd += ["--state", state if isinstance(state, str) else json.dumps(state)]
    if model:
        cmd += ["--model", model]
    if timeout:
        cmd += ["--timeout", str(timeout)]
    t0 = time.time()
    entry = {"schema_version": SCHEMA_VERSION, "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
             "profile": profile, "item": item, "purpose": purpose,
             "questions": json.loads(questions_json) if questions_json.lstrip().startswith("{") else questions_json}
    error = None
    out = None
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=(timeout or 10) * 3 + 10)
        if r.returncode != 0:
            error = (r.stderr.strip() or r.stdout.strip() or "conductor judge failed")[:300]
        else:
            try:
                out = json.loads(r.stdout)
            except ValueError:
                error = "unparseable judge output (conductor.py truncates at 4000 chars; ask fewer questions)"
    except (OSError, subprocess.TimeoutExpired) as e:
        error = "judge call failed: %s" % e
    wall = round(time.time() - t0, 2)
    if error:
        entry.update(answers=None, confidence=None, latency_s=wall, tokens=None, error=error)
        _append_log(entry)
        _emit_span(profile, item, purpose, model, None, wall, error=error)
        raise JevError(error)
    usage = out.get("usage") if isinstance(out.get("usage"), dict) else {}
    entry.update(answers=out.get("answers"), confidence=_confidences(out.get("answers")),
                 latency_s=out.get("_latency_s", wall),
                 tokens={"input": usage.get("input_tokens"), "output": usage.get("output_tokens")})
    _append_log(entry)
    _emit_span(profile, item, purpose, model, out, entry["latency_s"], confidence=entry["confidence"])
    return out


def _emit_span(profile, item, purpose, model, out, latency, error=None, confidence=None):
    """Best-effort metadata-only span. Nothing here may change the judge result."""
    try:
        end_ns = time.time_ns()
        out = out if isinstance(out, dict) else {}
        usage = out.get("usage") if isinstance(out.get("usage"), dict) else {}
        answers = out.get("answers")
        latency = float(latency)
        if latency != latency or latency in (float("inf"), float("-inf")) or latency < 0:
            raise ValueError("latency out of range")
        attributes = {
            "conductor.item": item,
            "conductor.purpose": purpose,
            "conductor.answer_count": len(answers) if isinstance(answers, (dict, list)) else 0,
            "conductor.latency_s": latency,
            "gen_ai.usage.input_tokens": usage.get("input_tokens"),
            "gen_ai.usage.output_tokens": usage.get("output_tokens"),
            "gen_ai.request.model": out.get("model") or model,
        }
        numbers = [v for v in (confidence or {}).values() if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if numbers:  # numeric summary only; question names and answers are never exported
            attributes["conductor.confidence_min"] = min(numbers)
            attributes["conductor.confidence_mean"] = sum(numbers) / len(numbers)
        if error:
            attributes["error.type"] = "JevError"
        otel.emit_span("conductor.jev", attributes, profile=profile,
                       start_ns=end_ns - int(latency * 1_000_000_000), end_ns=end_ns,
                       status="error" if error else "ok")
    except Exception as exc:  # malformed metadata must never affect the judge result
        otel._log_failure("jev span skipped: %s" % exc)


def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(prog="jev-ask", description="Ask Jev (TypeSafe) a typed question; logs to ~/.conductor/judge.log")
    p.add_argument("--questions", required=True, help="JSON object or path to a JSON file (conductor.py judge schema)")
    p.add_argument("--state", help="JSON context for the decision")
    p.add_argument("--profile", help="company profile making the call (logged)")
    p.add_argument("--item", help="work item id (logged)")
    p.add_argument("--purpose", help="why the call is made, e.g. lane, context-score (logged)")
    p.add_argument("--model")
    p.add_argument("--timeout", type=float)
    a = p.parse_args(argv)
    q = a.questions
    if not q.lstrip().startswith("{"):
        try:
            q = open(q).read()
        except OSError as e:
            print("jev-ask: cannot read questions file: %s" % e, file=sys.stderr)
            return 2
    try:
        out = ask(q, a.state, a.profile, a.item, a.purpose, a.model, a.timeout)
    except JevError as e:
        print("jev-ask: %s" % e, file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2))
    return 0
