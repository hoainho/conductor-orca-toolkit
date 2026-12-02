"""Validated, provenance-stamped append-only Orca ledger writer."""
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys

from .common import ledger_path, load_json, load_omp_config, policy_dir
from .schema import stamp, validate


class LedgerError(Exception):
    pass


def _policy_commit(path):
    result = subprocess.run(["git", "-C", path, "rev-parse", "HEAD"], capture_output=True, text=True)
    if result.returncode or not re.fullmatch(r"[0-9a-fA-F]{40,64}", result.stdout.strip()):
        raise LedgerError("cannot resolve policy git commit: %s" % (result.stderr or result.stdout).strip()[:300])
    return result.stdout.strip()


def _playbook_version(path):
    try:
        with open(os.path.join(path, "playbook.md"), encoding="utf-8") as handle:
            first = handle.readline().strip()
    except OSError as exc:
        raise LedgerError("cannot read policy playbook: %s" % exc)
    match = re.search(r"\((v[0-9]+)(?:,|\))", first, re.I)
    if not match:
        raise LedgerError("playbook heading has no version: %r" % first)
    return match.group(1)


def _roles_hash(omp_config):
    roles = omp_config.get("modelRoles")
    if not isinstance(roles, dict):
        raise LedgerError("omp config has no modelRoles object")
    canonical = json.dumps(roles, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def append_record(record, path=None, policy_path=None, omp_config=None):
    path = path or ledger_path()
    policy_path = policy_path or policy_dir()
    value = stamp(record)
    value["policy_commit"] = _policy_commit(policy_path)
    value["playbook_version"] = _playbook_version(policy_path)
    value["model_roles_hash"] = _roles_hash(omp_config if omp_config is not None else load_omp_config())
    errors = validate(value, "ledger-line")
    if errors:
        raise LedgerError("invalid ledger record: " + "; ".join(errors))
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    line = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    with open(path, "a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())
        fcntl.flock(handle, fcntl.LOCK_UN)
    return value


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(prog="ledger-append", description="Validate, stamp and append one Orca ledger line.")
    parser.add_argument("record", nargs="?", default="-", help="JSON file; default stdin")
    args = parser.parse_args(argv)
    try:
        if args.record == "-":
            value = json.load(sys.stdin)
        else:
            value = load_json(args.record)
        result = append_record(value)
    except (OSError, ValueError, LedgerError) as exc:
        print("ledger-append: %s" % exc, file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
