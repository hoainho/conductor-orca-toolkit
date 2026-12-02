"""Launcher behind the installed wrappers (stdlib only).

The wrappers in `<project>/.conductor-orca/bin/` are fixed text with no embedded paths. They run this file through
the `<project>/.conductor-orca/toolkit` link. Input locations are read here, as data, from
`<project>/.conductor-orca/config.json`; a caller's environment variable always wins over the stored default.
Nothing in the config is ever interpreted by a shell.
"""
import json
import os
import runpy
import stat
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
CONFIG = "config.json"
CONFIG_VERSION = 1
# Gates and logs only. install-pre-push (writes hooks), new-profile (writes policy) and ledger-span (telemetry
# ingestion) stay explicit, separately approved actions and get no wrapper.
TOOLS = ("policy-check", "pick", "alias-guard", "report-check", "context-pack", "jev-ask", "ledger-append")
# Which default state files each gate can append to (context-pack calls Jev). Only these gates are checked, and only
# for files the caller did not point elsewhere; `state/` itself appears when one of them really writes.
WRITERS = {"ledger-append": ("ORCA_LEDGER",), "jev-ask": ("JEV_LOG", "CONDUCTOR_OTEL_LOG"),
           "context-pack": ("JEV_LOG", "CONDUCTOR_OTEL_LOG")}
STATE_FILES = {"ORCA_LEDGER": "orca-ledger.jsonl", "JEV_LOG": "judge.log", "CONDUCTOR_OTEL_LOG": "otel.log"}


class ConfigError(Exception):
    pass


def load_config(here):
    """Validated {'policy_dir', 'omp_config'} from <here>/config.json, else ConfigError."""
    path = os.path.join(here, CONFIG)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        raise ConfigError("cannot read %s: %s" % (path, exc))
    return validate_config(data, path)


def validate_config(data, path):
    """`data` itself if it is a version-1 config whose inputs are absolute path strings, else ConfigError. The one
    definition of a valid config: the launcher reads with it and the installer judges what it may write or remove."""
    if not isinstance(data, dict) or data.get("schema_version") != CONFIG_VERSION:
        raise ConfigError("%s is not a version %d config" % (path, CONFIG_VERSION))
    for key in ("policy_dir", "omp_config"):
        value = data.get(key)
        if not isinstance(value, str) or not os.path.isabs(value) or "\0" in value:
            raise ConfigError("%s: %s must be an absolute path" % (path, key))
    return data


def _check_state_file(path):
    """A default state file must be absent or a plain file with one name: a symlink, FIFO or device there would send a
    gate's appends somewhere else (or block it), and a second hard link would grow a file outside the install."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    if not stat.S_ISREG(info.st_mode):
        raise ConfigError("%s is a symlink or not a regular file; gate writes would leave the install" % path)
    if info.st_nlink != 1:
        raise ConfigError("%s has %d hard links; gate writes would also change the other name" % (path, info.st_nlink))


def check_state(here, keys):
    """Validate, without creating anything, `<here>/state` and the default state files in `keys` before a gate that
    may append to them runs. The gate itself creates `state/` on its first real write, so help, rejected input and
    gates that write nothing leave no trace. A symlink or non-directory at `state`, or a default state file that is a
    symlink, not a regular file or multiply linked, is refused. Residual race: the check and the gate's own open are
    separate steps, so a path swapped in between them is not defended against."""
    state = os.path.join(here, "state")
    if os.path.islink(state) or (os.path.lexists(state) and not os.path.isdir(state)):
        raise ConfigError("%s is a symlink or not a directory; gate writes would leave the install" % state)
    for key in keys:
        _check_state_file(os.path.join(state, STATE_FILES[key]))


def defaults(here, config):
    policy = os.environ.get("POLICY_DIR") or config["policy_dir"]
    state = os.path.join(here, "state")
    out = {"POLICY_DIR": config["policy_dir"], "ALIASES_JSON": os.path.join(policy, "aliases.json"),
           "OMP_CONFIG": config["omp_config"], "PYTHONDONTWRITEBYTECODE": "1"}
    out.update({key: os.path.join(state, name) for key, name in STATE_FILES.items()})
    return out


def main(argv=None):
    argv = sys.argv if argv is None else argv
    if len(argv) < 3 or argv[2] not in TOOLS:
        sys.stderr.write("usage: launch.py <install-dir> <%s> [args...]\n" % "|".join(TOOLS))
        return 64
    here, tool, rest = argv[1], argv[2], argv[3:]
    try:
        config = load_config(here)
    except ConfigError as exc:
        sys.stderr.write("conductor-orca: %s\nconductor-orca: the install is incomplete; run conductor-install verify\n" % exc)
        return 3
    wanted = defaults(here, config)
    keys = [k for k in WRITERS.get(tool, ()) if not os.environ.get(k)]
    if keys:
        try:
            check_state(here, keys)
        except (ConfigError, OSError) as exc:
            sys.stderr.write("conductor-orca: state directory refused: %s\n" % exc)
            return 3
        os.umask(0o077)  # a state directory or file the gate creates is private to the user
    for key, value in wanted.items():
        if not os.environ.get(key):
            os.environ[key] = value
    sys.dont_write_bytecode = True
    script = os.path.join(ROOT, "bin", tool)
    sys.argv = [script] + rest
    runpy.run_path(script, run_name="__main__")  # the gate's own sys.exit() carries its exit code
    return 0


if __name__ == "__main__":
    sys.exit(main())
