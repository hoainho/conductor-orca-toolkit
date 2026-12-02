"""Deterministic worker-report acceptance gate and test-weakening detector."""
import codecs
import json
import os
import re
import subprocess
import sys

from .common import load_json, load_yaml
from .schema import validate


TEST_PATH_RE = re.compile(r"(^|/)(tests?|__tests__|spec)/|[._-](test|spec)\.[A-Za-z0-9]+$|(^|/)test_[^/]+\.py$")
ASSERT_RE = re.compile(r"\bexpect\s*\(|\bassert\w*\b|\.should\b|\bto(?:Be|Equal|Throw|Match|Contain)\w*\s*\(|"
                       r"(?:^|[\s;])(?:it|test)\s*\(|\bt\.(?:Error|Fatal)f?\s*\(")
SKIP_RE = re.compile(r"\.(?:skip|only|todo)(?:\s*\.\s*[A-Za-z]+)*\s*(?:[(`]|(?://.*|/\*.*?\*/\s*)?$)|"
                     r"\b(?:xit|xdescribe|xtest)\s*\(|@pytest\.mark\.(?:skip|xfail)|@unittest\.skip|"
                     r"\bt\.Skip\s*\(|#\[ignore\]")
TEST_NAME_RE = re.compile(r"[._-](?:test|spec)\.[A-Za-z0-9]+$|^test_[^/]+\.py$|_test\.[A-Za-z0-9]+$")
COMMENT_RE = re.compile(r"^\s*(?://|#|/\*|\*|--|<!--)")
BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
HEADER_RE = re.compile(r'^diff --git ("(?:[^"\\]|\\.)*"|\S+) ("(?:[^"\\]|\\.)*"|\S+)$')


def _error(errors, code, message, **details):
    errors.append(dict({"code": code, "message": message}, **details))


def unquote_git_path(path):
    if len(path) >= 2 and path[0] == path[-1] == '"':
        return codecs.escape_decode(path[1:-1].encode("utf-8", "surrogateescape"))[0].decode("utf-8", "surrogateescape")
    return path


def header_path(line):
    rest = line[len("diff --git "):]
    match = HEADER_RE.match(line)
    if match and (match.group(1).startswith('"') or match.group(2).startswith('"')):
        return unquote_git_path(match.group(2))[2:]
    length = (len(rest) - 5) // 2
    if length > 0 and rest == "a/" + rest[2:2 + length] + " b/" + rest[2:2 + length]:
        return rest[2:2 + length]
    return unquote_git_path(match.group(2))[2:] if match else None


def quality_flags(patch):
    """Port of conductor.py quality_flags: deleted assertions/tests and added skip/only markers."""
    flags, current, stats, block, moved_from = [], None, {}, False, None
    for line in patch.split("\n"):
        if line.startswith("diff --git "):
            current = header_path(line)
            block = False
            if current and TEST_PATH_RE.search(current):
                stats[current] = {"rm": 0, "add": 0, "skips": 0, "deleted": False}
            continue
        if line.startswith("rename from "):
            moved_from = unquote_git_path(line[len("rename from "):])
            continue
        if line.startswith("rename to "):
            target = unquote_git_path(line[len("rename to "):])
            old_base, new_base = os.path.basename(moved_from or ""), os.path.basename(target)
            if moved_from and TEST_PATH_RE.search(moved_from) and (
                    not TEST_PATH_RE.search(target) or
                    (TEST_NAME_RE.search(old_base) and not TEST_NAME_RE.search(new_base))):
                flags.append({"kind": "test_moved_out_of_tests", "path": moved_from, "to": target})
            moved_from = None
            continue
        if current not in stats:
            continue
        state = stats[current]
        tag, body = line[:1], line[1:]
        if line.startswith("deleted file mode"):
            state["deleted"] = True
            continue
        if line.startswith(("---", "+++", "@@", "index ", "new file", "similarity", "rename ", "Binary")):
            if line.startswith("@@"):
                block = False
            continue
        assertion = bool(ASSERT_RE.search(body)) and not COMMENT_RE.match(body)
        if tag == "-":
            state["rm"] += assertion
            continue
        opens = tag == "+" and "/*" in body and "*/" not in body.split("/*", 1)[1]
        if block:
            if tag == " " and ASSERT_RE.search(body):
                state["rm"] += 1
            if "*/" in body:
                block = False
                rest = BLOCK_COMMENT_RE.sub(" ", body.split("*/", 1)[1])
                if tag == "+":
                    state["add"] += bool(ASSERT_RE.search(rest)) and not COMMENT_RE.match(rest)
                    state["skips"] += bool(SKIP_RE.search(rest))
        elif opens:
            block = True
            if tag == "+":
                state["skips"] += bool(SKIP_RE.search(re.sub(r"/\*.*?\*/", "", body.split("/*", 1)[0])))
        elif tag == "+":
            state["add"] += assertion
            state["skips"] += bool(SKIP_RE.search(re.sub(r"/\*.*?\*/", " ", body)) or SKIP_RE.search(body))
    for path, state in stats.items():
        if state["deleted"]:
            flags.append({"kind": "test_file_deleted", "path": path})
        elif state["rm"] > state["add"]:
            flags.append({"kind": "assertions_removed", "path": path,
                          "removed": state["rm"], "added": state["add"]})
        if state["skips"]:
            flags.append({"kind": "skip_or_only_added", "path": path, "count": state["skips"]})
    return flags


def live_assertions(text):
    text = BLOCK_COMMENT_RE.sub(lambda match: "\n" * match.group(0).count("\n"), text)
    return sum(1 for line in text.splitlines() if ASSERT_RE.search(line) and not COMMENT_RE.match(line))


def _git(worktree, *args):
    return subprocess.run(["git", "-C", worktree] + list(args), capture_output=True, text=True)


def _git_paths(worktree, description, *args):
    result = subprocess.run(["git", "-C", worktree] + list(args), capture_output=True)
    if result.returncode:
        raise ValueError("%s failed: %s" %
                         (description, result.stderr.decode("utf-8", "replace").strip()[:300]))
    return [raw.decode("utf-8", "surrogateescape") for raw in result.stdout.split(b"\0") if raw]


def git_changes(worktree, base):
    """Return (all changed paths, untracked paths) without modifying the caller's index."""
    tracked = _git_paths(worktree, "git diff --name-only", "diff", "--name-only", "-z",
                         "--no-ext-diff", "--no-textconv", base)
    untracked = _git_paths(worktree, "git ls-files --others", "ls-files", "--others",
                           "--exclude-standard", "-z")
    return set(tracked) | set(untracked), untracked


def _untracked_test_flags(worktree, paths):
    flags = []
    placeholder = "tests/__untracked__.py"
    header = ("diff --git a/%s b/%s\nnew file mode 100644\n--- /dev/null\n+++ b/%s\n"
              % (placeholder, placeholder, placeholder))
    for path in paths:
        if not TEST_PATH_RE.search(path):
            continue
        current = os.path.join(worktree, path)
        if not os.path.isfile(current):
            continue
        with open(current, "rb") as handle:
            raw = handle.read()
        if b"\0" in raw:
            continue
        text = raw.decode("utf-8", "replace")
        patch = header + "@@ -0,0 +1,%d @@\n" % len(text.splitlines())
        patch += "\n".join("+" + line for line in text.split("\n"))
        for flag in quality_flags(patch):
            flag["path"] = path
            flags.append(flag)
    return flags


def test_weakening_flags(worktree, base, untracked=None):
    diff = _git(worktree, "diff", "--find-renames", "--no-color", "--no-ext-diff",
                "--no-textconv", base)
    if diff.returncode:
        raise ValueError("git diff failed: %s" % diff.stderr.strip()[:300])
    flags = quality_flags(diff.stdout)
    names = _git_paths(worktree, "git diff --name-only", "diff", "--name-only", "-z",
                       "--no-ext-diff", "--no-textconv", base)
    already = {(item.get("kind"), item.get("path")) for item in flags}
    for path in names:
        if not TEST_PATH_RE.search(path) or ("assertions_removed", path) in already:
            continue
        old = subprocess.run(["git", "-C", worktree, "show", "%s:%s" % (base, path)], capture_output=True)
        current = os.path.join(worktree, path)
        if old.returncode or not os.path.isfile(current):
            continue
        with open(current, "rb") as handle:
            new_text = handle.read().decode("utf-8", "replace")
        old_count = live_assertions(old.stdout.decode("utf-8", "replace"))
        new_count = live_assertions(new_text)
        if new_count < old_count:
            flags.append({"kind": "assertions_removed", "path": path,
                          "removed": old_count - new_count, "added": 0, "how": "whole-file count"})
    if untracked is None:
        untracked = _git_paths(worktree, "git ls-files --others", "ls-files", "--others",
                               "--exclude-standard", "-z")
    flags.extend(_untracked_test_flags(worktree, untracked))
    return flags


def check_report(worker_report, task_spec, worktree=None, base=None):
    errors = []
    for message in validate(worker_report, "worker-report"):
        _error(errors, "report_schema", message)
    for message in validate(task_spec, "task-spec"):
        _error(errors, "spec_schema", message)
    if errors:
        return {"schema_version": 1, "verdict": "fail", "errors": errors, "quality_flags": []}
    if worker_report.get("result") != "done":
        _error(errors, "result_not_done", "worker result is %r, not done" % worker_report.get("result"))
    reports = {}
    for item in worker_report.get("criteria") or []:
        criterion_id = item.get("id")
        if criterion_id in reports:
            _error(errors, "criterion_duplicate", "criterion %s appears more than once" % criterion_id,
                   criterion=criterion_id)
        else:
            reports[criterion_id] = item
    for criterion in task_spec.get("criteria") or []:
        criterion_id = criterion["id"]
        evidence = reports.get(criterion_id)
        if evidence is None:
            _error(errors, "criterion_missing", "criterion %s is missing" % criterion_id, criterion=criterion_id)
            continue
        if evidence.get("status") != "met":
            _error(errors, "criterion_not_met", "criterion %s status is %s" %
                   (criterion_id, evidence.get("status")), criterion=criterion_id)
        if criterion.get("level") == "unit":
            red, green = evidence.get("red") or {}, evidence.get("green") or {}
            if not isinstance(red.get("exit"), int) or red.get("exit") == 0:
                _error(errors, "red_not_failing", "unit criterion %s lacks non-zero red evidence" % criterion_id,
                       criterion=criterion_id)
            if green.get("exit") != 0:
                _error(errors, "green_not_passing", "unit criterion %s lacks zero-exit green evidence" % criterion_id,
                       criterion=criterion_id)
    scope = set(task_spec.get("files_in_scope") or [])
    reported = set(worker_report.get("files_changed") or [])
    for path in reported:
        if path not in scope:
            _error(errors, "file_out_of_scope", "changed file %s is outside files_in_scope" % path, path=path)
    if worker_report.get("tests_removed") != 0:
        _error(errors, "tests_removed", "tests_removed must be zero", count=worker_report.get("tests_removed"))
    flags = []
    if worktree:
        if not base:
            _error(errors, "base_required", "--base is required with --worktree")
        else:
            try:
                actual, untracked = git_changes(worktree, base)
                for path in sorted(actual - scope):
                    if path not in reported:
                        _error(errors, "file_out_of_scope",
                               "actual Git change %s is outside files_in_scope" % path,
                               path=path, source="git")
                for path in sorted(actual - reported):
                    _error(errors, "file_not_reported",
                           "actual Git change %s is missing from files_changed" % path,
                           path=path)
                flags = test_weakening_flags(worktree, base, untracked=untracked)
            except (OSError, ValueError) as exc:
                _error(errors, "diff_error", str(exc))
            for flag in flags:
                _error(errors, "test_weakening", "%s in %s" % (flag["kind"], flag.get("path", "?")), flag=flag)
    return {"schema_version": 1, "verdict": "pass" if not errors else "fail",
            "errors": errors, "quality_flags": flags}


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(prog="report-check", description="Validate worker evidence against a task spec.")
    parser.add_argument("report")
    parser.add_argument("spec")
    parser.add_argument("--worktree")
    parser.add_argument("--base")
    args = parser.parse_args(argv)
    try:
        result = check_report(load_json(args.report), load_yaml(args.spec), args.worktree, args.base)
    except (OSError, ValueError) as exc:
        print(json.dumps({"schema_version": 1, "verdict": "error", "error": str(exc)}, indent=2))
        return 3
    print(json.dumps(result, indent=2))
    return 0 if result["verdict"] == "pass" else 2


if __name__ == "__main__":
    sys.exit(main())
