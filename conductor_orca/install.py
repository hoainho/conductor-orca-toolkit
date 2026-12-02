"""Project-local installer and readiness detector (stdlib only).

Writes only inside one git work-tree root chosen by the caller: `<target>/.conductor-orca/` (wrappers + manifest)
and, with --with-omp-rules, symlinks under `<target>/.omp/rules/`. It never touches HOME, policy, omp config, git
config/hooks, accounts, PATH or telemetry settings. Every path it owns is recorded in the manifest
(schemas/install-manifest.schema.json); uninstall removes only entries that still match what was written.

Trust model: the project directory and its manifest are data, never code. Installed wrappers are fixed text with no
embedded input; their inputs live in config.json and are read as data by conductor_orca/launch.py. `verify` and
`detect` execute an installed wrapper only after proving it is byte-identical to the canonical text this toolkit
generates and that `.conductor-orca/toolkit` resolves to this toolkit. The manifest is a record, not an authority:
uninstall removes a file or link only when it is recorded there *and* is exactly what this toolkit would write today
(canonical wrappers, config.json equal to what the recorded inputs generate, shipped rule links to their exact target). Directories under
`.conductor-orca/` go only when empty; `.omp/` and `.omp/rules/` are shared with other tools and never removed.

Exit codes: 0 ok, 1 verification/--require failed, 2 refused (unsafe target, conflict or invalid manifest; nothing
written), 3 missing prerequisite or unreadable input, 4 partial uninstall (modified entries kept), 5 install
interrupted (manifest stays pending; rerun install to finish or uninstall to roll back), 64 usage error.
"""
import argparse
import hashlib
import json
import os
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

from . import launch
from .common import conductor_path, exclusive_symlink, exclusive_temp, load_omp_config, omp_config_path, policy_dir
from .policy import check_policy
from .schema import SCHEMA_VERSION, validate

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
MARK = ".conductor-orca"
MANIFEST = MARK + "/manifest.json"
TOOLS = launch.TOOLS
CONFIG = MARK + "/" + launch.CONFIG
RULE_RE = re.compile(r"^\.omp/rules/[A-Za-z0-9][A-Za-z0-9._-]*\.md$")
TOOLKIT_LINK = MARK + "/toolkit"
SHARED_DIRS = (".omp", ".omp/rules")
PROTECTED_HOME_DIRS = (".ssh", ".gnupg", ".aws", ".omp", ".orca", ".claude", ".codex", ".conductor",
                       ".nano-brain", ".config", ".local", ".cache", "Library")
PROTECTED_ABS = ("/System", "/usr", "/bin", "/sbin", "/etc", "/private/etc", "/Library", "/Applications", "/opt")
LEVELS = ("available", "configured", "usable", "proven")
PHOENIX = "http://127.0.0.1:6006"


class Refused(Exception):
    exit_code = 2


class Missing(Exception):
    exit_code = 3


class Usage(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        sys.stderr.write("%s: error: %s\n" % (self.prog, message))
        sys.exit(64)


# ---------------------------------------------------------------- helpers

def _run(cmd, cwd=None, env=None, timeout=20):
    try:
        r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, str(exc)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def _json(text):
    try:
        return json.loads(text)
    except ValueError:
        return None


def _within(path, base):
    return path == base or path.startswith(base.rstrip(os.sep) + os.sep)


def _within_ci(path, base):
    """Containment ignoring case: the default macOS and Windows filesystems are case-insensitive, and realpath does
    not canonicalise the case of a path that exists under another spelling. Over-refusing on a case-sensitive
    filesystem is the safe error."""
    return _within(path.casefold(), base.casefold())


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _homes():
    homes = {os.path.realpath(os.path.expanduser("~"))}
    try:
        homes.add(os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir))
    except KeyError:
        pass
    return homes


def _toolkit():
    rc, head = _run(["git", "-C", ROOT, "rev-parse", "HEAD"])
    if rc != 0:
        raise Missing("toolkit at %s is not a git checkout; cannot record its commit" % ROOT)
    rc, status = _run(["git", "--no-optional-locks", "-C", ROOT, "status", "--porcelain"])
    return {"root": ROOT, "commit": head.strip(), "dirty": bool(status.strip())}


def _inputs(args):
    return {"policy_dir": os.path.abspath(args.policy_dir or policy_dir()),
            "omp_config": os.path.abspath(args.omp_config or omp_config_path())}


# ---------------------------------------------------------------- prerequisites and target safety

def check_prerequisites(inputs):
    """Raise Missing naming every unmet prerequisite; read-only."""
    problems = []
    if sys.version_info < (3, 8):
        problems.append("python >= 3.8 required (tested on 3.12), found %s" % sys.version.split()[0])
    try:
        import yaml  # noqa: F401
        have_yaml = True
    except ImportError:
        have_yaml = False
        problems.append("PyYAML is not importable (pip install pyyaml, in a venv you own)")
    if shutil.which("git") is None:
        problems.append("git is not on PATH")
    for name in ("providers.json", "aliases.json"):
        path = os.path.join(inputs["policy_dir"], name)
        if not os.path.isfile(path):
            problems.append("policy input missing: %s (set --policy-dir or POLICY_DIR)" % path)
    if not os.path.isfile(inputs["omp_config"]):
        problems.append("omp config missing: %s (set --omp-config or OMP_CONFIG)" % inputs["omp_config"])
    elif have_yaml:
        try:
            if not isinstance(load_omp_config(inputs["omp_config"]).get("modelRoles"), dict):
                problems.append("omp config has no modelRoles object: %s" % inputs["omp_config"])
        except Exception as exc:  # unreadable YAML
            problems.append("omp config unreadable: %s" % exc)
    if problems:
        raise Missing("; ".join(problems))


def resolve_target(path, inputs):
    """Real path of a safe target (existing git work-tree root), else Refused. Never creates anything."""
    if not path or not os.path.isdir(path):
        raise Refused("target must be an existing directory: %r" % path)
    real = os.path.realpath(path)
    homes = _homes()
    if real == os.sep:
        raise Refused("target is the filesystem root")
    for home in homes:
        if real.casefold() == home.casefold() or _within_ci(home, real):
            raise Refused("target is HOME or one of its ancestors: %s" % real)
        for d in PROTECTED_HOME_DIRS:
            if _within_ci(real, os.path.join(home, d)):
                raise Refused("target is inside protected user directory ~/%s" % d)
    for base in PROTECTED_ABS:
        if _within_ci(real, base):
            raise Refused("target is inside system directory %s" % base)
    if _within_ci(real, ROOT) or _within_ci(ROOT, real):
        raise Refused("target overlaps the toolkit checkout %s" % ROOT)
    for key in ("policy_dir", "omp_config"):
        owned = os.path.realpath(inputs[key])
        if _within_ci(owned, real) or _within_ci(real, owned):
            raise Refused("target overlaps input %s (%s); installs never write into inputs" % (key, owned))
    rc, top = _run(["git", "-C", real, "rev-parse", "--show-toplevel"])
    if rc != 0 or os.path.realpath(top.strip()) != real:
        raise Refused("target must be the top level of a git work tree (git init first): %s" % real)
    return real


def _safe_join(target, rel):
    """Absolute path for a manifest-relative path; Refused if it escapes target or crosses a symlink."""
    if os.path.isabs(rel) or ".." in rel.split("/"):
        raise Refused("unsafe manifest path: %r" % rel)
    cur = target
    parts = rel.split("/")
    for i, part in enumerate(parts):
        cur = os.path.join(cur, part)
        if i < len(parts) - 1 and os.path.islink(cur):
            raise Refused("path crosses a symlink: %s" % os.path.relpath(cur, target))
    return os.path.join(target, *parts)


# ---------------------------------------------------------------- desired state

WRAPPER = """#!/bin/sh
# conductor-orca project-local wrapper, generated by bin/conductor-install from fixed text. Do not edit.
# It carries no paths. Inputs are read as data from ../config.json by the toolkit launcher.
case $0 in */*) D=${0%/*} ;; *) D=. ;; esac
exec python3 -B "$D/../toolkit/conductor_orca/launch.py" "$D/.." @TOOL@ "$@"
"""
DIRS = (MARK, MARK + "/bin", ".omp", ".omp/rules")
WRAPPER_PATHS = tuple("%s/bin/%s" % (MARK, t) for t in TOOLS)


def _wrapper(tool):
    return WRAPPER.replace("@TOOL@", tool).encode()


def _config(inputs):
    value = {"schema_version": launch.CONFIG_VERSION, "policy_dir": inputs["policy_dir"], "omp_config": inputs["omp_config"]}
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def desired_entries(inputs, with_omp_rules):
    """Complete desired state in write order: directories, wrappers, links, then config.json last. A gate therefore
    keeps running on the previous inputs until the final rename."""
    ents = [{"path": MARK, "kind": "dir"}, {"path": MARK + "/bin", "kind": "dir"}]
    for tool in TOOLS:
        data = _wrapper(tool)
        ents.append({"path": "%s/bin/%s" % (MARK, tool), "kind": "file", "sha256": _sha(data), "data": data})
    ents.append({"path": MARK + "/toolkit", "kind": "symlink", "target": ROOT})
    if with_omp_rules:
        ents += [{"path": ".omp", "kind": "dir"}, {"path": ".omp/rules", "kind": "dir"}]
        rules = os.path.join(ROOT, "rules", "ttsr")
        for name in sorted(os.listdir(rules)):
            if name.endswith(".md"):
                ents.append({"path": ".omp/rules/" + name, "kind": "symlink", "target": os.path.join(rules, name)})
    data = _config(inputs)
    ents.append({"path": CONFIG, "kind": "file", "sha256": _sha(data), "data": data})
    return ents


def toolkit_rules():
    """{rule file name: absolute path} of the rules this toolkit ships. Ground truth for what `.omp/rules` links may
    be: a name the toolkit does not ship, or a target other than its exact path, is never ours."""
    rules = os.path.join(ROOT, "rules", "ttsr")
    return {n: os.path.join(rules, n) for n in sorted(os.listdir(rules)) if n.endswith(".md")}


def _namespace_ok(ent, need_source=True):
    """The fixed set of paths the installer may ever own, derived from this toolkit rather than from the manifest.
    `need_source` additionally requires a rule's toolkit file to exist; removal passes False so a toolkit update that
    dropped a rule cannot strand an installed link."""
    path, kind = ent["path"], ent["kind"]
    if kind == "dir":
        return path in DIRS
    if kind == "file":
        return path in WRAPPER_PATHS or path == CONFIG
    if path == MARK + "/toolkit":
        return True
    if not RULE_RE.match(path):
        return False
    name = os.path.basename(path)
    expected = os.path.join(ROOT, "rules", "ttsr", name)
    return ent["target"] == expected and (not need_source or os.path.isfile(expected))


CONFIG_KEPT = ("config.json is not what the installer wrote for its recorded inputs (edited, or the inputs cannot be "
               "established); delete it by hand to finish removing the install")


def _authentic_configs(manifest):
    """Hashes of the config.json bytes this installer wrote: regenerated from the inputs it recorded in the manifest
    (the previous inputs and, while an update is pending, the new ones), never from the file on disk. Inputs that the
    launcher would reject (not absolute path strings) yield nothing, so such a config is never treated as ours. The
    manifest is still project data: whoever edits both config.json and the recorded inputs consistently is
    indistinguishable from the installer (documented limit)."""
    out = set()
    if manifest:
        for inputs in (manifest["inputs"], (manifest.get("next") or {}).get("inputs")):
            try:
                launch.validate_config({"schema_version": launch.CONFIG_VERSION, "policy_dir": inputs["policy_dir"],
                                        "omp_config": inputs["omp_config"]}, CONFIG)
            except (launch.ConfigError, KeyError, TypeError):
                continue
            out.add(_sha(_config(inputs)))
    return out


def _ours(rel, have, configs):
    """True when what is on disk at `rel` is exactly something this toolkit writes today. Judged from toolkit code,
    the inputs recorded for config.json and the file itself, never from a manifest's own descriptors: a manifest can
    only add a path to the candidates, not make it ours."""
    if have is None:
        return False
    if rel in WRAPPER_PATHS:
        return have["kind"] == "file" and have["sha256"] == _sha(_wrapper(os.path.basename(rel)))
    if rel == CONFIG:
        return have["kind"] == "file" and have["sha256"] in configs
    if rel == TOOLKIT_LINK:
        return have["kind"] == "symlink" and have["target"] == ROOT
    return have["kind"] == "symlink" and RULE_RE.match(rel) is not None and \
        toolkit_rules().get(os.path.basename(rel)) == have["target"]


def _all_entries(manifest):
    return list(manifest["entries"]) + list((manifest.get("next") or {}).get("entries", []))


def _read_manifest(target, for_removal=False):
    path = os.path.join(target, MANIFEST)
    if os.path.islink(path):
        raise Refused("manifest path is a symlink")
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            value = json.load(f)
    except (OSError, ValueError) as exc:
        raise Refused("manifest unreadable (%s); inspect %s by hand" % (exc, path))
    errors = validate(value, "install-manifest")
    if errors:
        raise Refused("manifest invalid: %s" % "; ".join(errors[:3]))
    if os.path.realpath(value["target"]) != target:
        raise Refused("manifest belongs to %s, not %s" % (value["target"], target))
    if value["status"] == "complete" and "next" in value:
        raise Refused("manifest is complete but carries a pending state")
    # status pending without `next` is the format an earlier toolkit left when interrupted: its `entries` are the
    # target state, and ownership is recognised by those hashes exactly as for `next`.
    for ent in _all_entries(value):
        if not _namespace_ok(ent, need_source=not for_removal):
            raise Refused("manifest lists a path or link target outside what this toolkit owns: %r" % ent["path"])
        _safe_join(target, ent["path"])
    return value


def _write_manifest(target, manifest):
    path = os.path.join(target, MANIFEST)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".manifest-", dir=os.path.dirname(path), text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _state(path):
    """Descriptor of what is on disk at `path` (never follows a final symlink), or None."""
    if not os.path.lexists(path):
        return None
    if os.path.islink(path):
        return {"kind": "symlink", "target": os.readlink(path)}
    if os.path.isdir(path):
        return {"kind": "dir"}
    if not os.path.isfile(path):
        return {"kind": "other"}
    with open(path, "rb") as f:
        return {"kind": "file", "sha256": _sha(f.read())}


def _same(have, ent):
    return have is not None and have["kind"] == ent["kind"] and \
        all(have.get(k) == ent.get(k) for k in ("sha256", "target") if k in ent)


def _owned_map(manifest):
    """{path: [descriptor, ...]}: every state this installer has recorded for a path, old and pending."""
    out = {}
    for ent in _all_entries(manifest) if manifest else []:
        known = out.setdefault(ent["path"], [])
        if ent not in known:
            known.append(ent)
    return out


def plan_actions(target, desired, owned, configs):
    """[(entry, action)] with action in create|ok|update; raises Refused listing every conflict. An existing file or
    link is replaced only if this installer recorded the path and the content is what this toolkit writes (canonical
    wrapper, config.json for recorded inputs, shipped rule link); the `toolkit` link may point at a moved checkout."""
    actions, conflicts = [], []
    for ent in desired:
        have = _state(_safe_join(target, ent["path"]))
        recorded = owned.get(ent["path"], [])
        if have is None:
            actions.append((ent, "create"))
        elif ent["kind"] == "dir":
            if have["kind"] != "dir":
                conflicts.append("%s exists and is not a directory" % ent["path"])
            else:
                actions.append((ent, "ok"))
        elif not recorded:
            conflicts.append("%s exists and was not written by conductor-install" % ent["path"])
        elif not (_ours(ent["path"], have, configs) or
                  (ent["path"] == TOOLKIT_LINK and have["kind"] == "symlink" and any(_same(have, r) for r in recorded))):
            conflicts.append("%s is not what conductor-install wrote (modified); not overwriting it, delete it by hand to let install replace it" % ent["path"])
        else:
            actions.append((ent, "ok" if _same(have, ent) else "update"))
    if conflicts:
        raise Refused("; ".join(conflicts))
    return actions


def _public(ent, created):
    out = {k: v for k, v in ent.items() if k != "data"}
    out["created"] = bool(created)
    return out


def _materialize(target, ent):
    path = _safe_join(target, ent["path"])
    if ent["kind"] == "dir":
        os.makedirs(path, exist_ok=True)
        return
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    # The temporary entry is created exclusively under an unpredictable name, so nothing planted in the directory can
    # redirect the write or the mode change; the mode is set on the open descriptor, never on a path.
    tmp = None
    try:
        if ent["kind"] == "symlink":
            tmp = exclusive_symlink(parent, ".tmp-", ent["target"])
        else:
            fd, tmp = exclusive_temp(parent, ".tmp-", 0o700)
            with os.fdopen(fd, "wb") as f:
                os.fchmod(f.fileno(), 0o755)
                f.write(ent["data"])
        os.replace(tmp, path)
    except BaseException:
        if tmp is not None and os.path.lexists(tmp):
            os.unlink(tmp)  # the entry this call created; unlink never follows a link
        raise


# ---------------------------------------------------------------- commands

def _merge(*lists):
    """Entries with identical (path, kind, sha256, target) collapsed; `created` is sticky."""
    out = []
    for ents in lists:
        for ent in ents:
            twin = next((o for o in out if all(o.get(k) == ent.get(k) for k in ("path", "kind", "sha256", "target"))), None)
            if twin is None:
                out.append(dict(ent))
            elif ent.get("created"):
                twin["created"] = True
    return out


def cmd_install(args, dry_run):
    inputs = _inputs(args)
    check_prerequisites(inputs)
    target = resolve_target(args.target, inputs)
    toolkit = _toolkit()
    old = _read_manifest(target)
    previous = [old, old.get("next")] if old else []
    with_rules = args.with_omp_rules or any(m and m["options"]["with_omp_rules"] for m in previous)
    desired = desired_entries(inputs, with_rules)
    owned = _owned_map(old)
    actions = plan_actions(target, desired, owned, _authentic_configs(old))
    created_before = {p: any(r.get("created") for r in recs) for p, recs in owned.items()}
    wanted = {e["path"] for e, _ in actions}
    new_entries = [_public(e, a == "create" or created_before.get(e["path"], False)) for e, a in actions]
    carried = [e for e in (_all_entries(old) if old else []) if e["path"] not in wanted]  # options are additive
    state = {"toolkit": toolkit, "inputs": inputs, "options": {"with_omp_rules": with_rules},
             "entries": _merge(new_entries, carried)}
    complete = dict(state, schema_version=SCHEMA_VERSION, status="complete", target=target)
    changed = any(a != "ok" for _, a in actions) or old is None or old["status"] != "complete" or \
        any(old[k] != complete[k] for k in ("toolkit", "inputs", "options", "entries"))
    report = {"schema_version": 1, "command": "plan" if dry_run else "install", "target": target,
              "actions": [{"path": e["path"], "kind": e["kind"], "action": a} for e, a in actions],
              "manifest": os.path.join(target, MANIFEST), "manifest_write": MANIFEST if changed else None}
    if dry_run or not changed:
        report["verdict"] = "planned" if changed else "unchanged"
        return report, 0
    # Pending manifest first: `entries` keeps the old descriptors and `next` records the new ones, so a crash at any
    # point leaves every file this installer may have written recognisable as its own and the old install running.
    # Top-level inputs stay the previous ones while pending: config.json on disk is still the old one until the last
    # step, and uninstall regenerates both candidates (this and `next`) from the manifest, not from the file.
    pending = dict(complete, status="pending", entries=_merge(_all_entries(old) if old else []), next=state,
                   inputs=old["inputs"] if old else inputs)
    mark_dir = os.path.join(target, MARK)
    had_mark = os.path.lexists(mark_dir)
    wrote_pending = False
    try:
        _write_manifest(target, pending)
        wrote_pending = True
        todo = [(e, a) for e, a in actions if a != "ok"]
        for ent, action in todo:
            if ent["kind"] == "dir":
                _materialize(target, ent)
        for ent, action in todo:
            if ent["kind"] != "dir":
                _materialize(target, ent)
        _write_manifest(target, complete)
    except Exception as exc:
        if wrote_pending:
            recovery = "manifest is pending; rerun install to finish, or uninstall to roll back"
        else:
            recovery = "nothing was installed; fix the cause and rerun install"
            if not had_mark:
                try:
                    os.rmdir(mark_dir)  # only the empty directory a failed first manifest write may have created
                except OSError:
                    pass
        report.update(verdict="interrupted", error="%s: %s" % (type(exc).__name__, exc), recovery=recovery)
        return report, 5
    report["verdict"] = "installed"
    return report, 0


def cmd_uninstall(args):
    inputs = _inputs(args)
    target = resolve_target(args.target, inputs)
    manifest = _read_manifest(target, for_removal=True)
    report = {"schema_version": 1, "command": "uninstall", "target": target, "removed": [], "kept": []}
    if manifest is None:
        report["verdict"] = "not_installed"
        return report, 0
    recorded = _owned_map(manifest)
    configs = _authentic_configs(manifest)
    left = []  # recorded descriptors that stay on disk
    for rel, recs in reversed(list(recorded.items())):
        if recs[0]["kind"] == "dir":
            continue
        path = _safe_join(target, rel)
        have = _state(path)
        if have is None:
            report["removed"].append(rel + " (already absent)")
        elif _ours(rel, have, configs):
            os.unlink(path)
            report["removed"].append(rel)
        else:
            left += recs
            report["kept"].append({"path": rel, "reason": CONFIG_KEPT if rel == CONFIG else
                                   "not what this toolkit writes (modified or not ours); left in place"})
    partial = bool(left)
    if not partial:
        os.unlink(os.path.join(target, MANIFEST))
    for rel in sorted((p for p, recs in recorded.items() if recs[0]["kind"] == "dir"), key=lambda p: -p.count("/")):
        path = _safe_join(target, rel)
        if not os.path.isdir(path) or os.path.islink(path):
            continue
        if rel in SHARED_DIRS:
            left += recorded[rel]
            report["kept"].append({"path": rel + "/", "reason": "shared with other tools; never removed automatically (rmdir it if empty)"})
            continue
        try:
            os.rmdir(path)  # non-recursive: only an empty directory goes
            report["removed"].append(rel + "/")
        except OSError:
            left += recorded[rel]
            report["kept"].append({"path": rel + "/", "reason": "not empty (user or state files)"})
    if partial:
        rest = {k: manifest[k] for k in ("schema_version", "toolkit", "target", "inputs", "options")}
        _write_manifest(target, dict(rest, status="complete", entries=_merge(left)))
        report["verdict"] = "partial"
        return report, 4
    report["verdict"] = "uninstalled"
    return report, 0


def integrity(target):
    """(manifest, [(name, ok, detail)], trusted). Read-only: nothing installed is executed.

    `trusted` is the only gate for running an installed wrapper. It requires a complete manifest, every recorded
    entry intact on disk, every wrapper recorded with the hash of the text this toolkit generates (the recorded hash
    is attacker-writable data, so intactness alone is not enough), valid config.json, and `.conductor-orca/toolkit`
    resolving to this toolkit."""
    manifest = _read_manifest(target)
    if manifest is None:
        return None, [("manifest", False, "no %s" % MANIFEST)], False
    complete = manifest["status"] == "complete"
    out = [("manifest", complete, "status=%s" % manifest["status"])]
    bad = []
    for ent in manifest["entries"]:
        path = _safe_join(target, ent["path"])
        if not _same(_state(path), ent):
            bad.append(ent["path"])
        elif ent["kind"] == "symlink" and not os.path.exists(path):
            bad.append(ent["path"] + " (dangling)")
    entries_ok = not bad
    out.append(("entries", entries_ok, "%d recorded, %s" % (len(manifest["entries"]), "all intact" if entries_ok else "bad: " + ", ".join(bad))))
    problems = []
    by_path = {e["path"]: e for e in manifest["entries"]}
    for tool in TOOLS:
        ent = by_path.get("%s/bin/%s" % (MARK, tool))
        if ent is None or ent.get("sha256") != _sha(_wrapper(tool)):
            problems.append("wrapper %s is not the canonical text" % tool)
    link = os.path.join(target, MARK, "toolkit")
    if not os.path.islink(link) or os.path.realpath(link) != ROOT:
        problems.append("toolkit link does not resolve to this toolkit")
    try:
        launch.load_config(os.path.join(target, MARK))
    except launch.ConfigError as exc:
        problems.append(str(exc))
    out.append(("entries_canonical", not problems, "; ".join(problems) or "wrappers canonical, toolkit link and config.json valid"))
    cur = _toolkit()
    out.append(("toolkit_commit", cur["commit"] == manifest["toolkit"]["commit"],
                "installed %s, checkout %s%s" % (manifest["toolkit"]["commit"][:12], cur["commit"][:12], " (dirty)" if cur["dirty"] else "")))
    return manifest, out, complete and entries_ok and not problems


def smoke(bin_dir):
    """Run the gates in `bin_dir` on bundled synthetic fixtures. This validates gate code with fixture stand-ins for
    conductor, Orca and omp; it says nothing about those real dependencies. Callers establish trust in `bin_dir`."""
    fx = os.path.join(ROOT, "tests", "fixtures")
    tmp = tempfile.mkdtemp(prefix="conductor-orca-smoke-")
    pol = os.path.join(fx, "policy")
    env = dict(os.environ, POLICY_DIR=pol, ALIASES_JSON=os.path.join(pol, "aliases.json"),
               OMP_CONFIG=os.path.join(fx, "omp.yml"), CONDUCTOR=os.path.join(fx, "bin", "fake-conductor"),
               ORCA=os.path.join(fx, "bin", "fake-orca"), OMP=os.path.join(fx, "bin", "fake-omp"),
               ORCA_LEDGER=os.path.join(tmp, "ledger.jsonl"), JEV_LOG=os.path.join(tmp, "judge.log"),
               CONDUCTOR_OTEL_LOG=os.path.join(tmp, "otel.log"), PYTHONDONTWRITEBYTECODE="1")
    cases = [
        ("policy-check", ["--json"], 0, lambda j: j.get("verdict") == "pass", "fixture policy validates"),
        ("pick", ["personal", "implement", "--json"], 0,
         lambda j: j.get("selector") == "anthropic/claude-sonnet-5-5:high", "selects the best-quota allowed selector"),
        ("pick", ["personal", "review", "--json"], 2, None, "fails closed without --against"),
        ("report-check", [os.path.join(fx, "worker-report.json"), os.path.join(fx, "task-spec.yaml")], 0,
         lambda j: j.get("verdict") == "pass", "fixture report passes the evidence gate"),
        ("ledger-append", [os.path.join(fx, "ledger-record.json")], 0, None, "stamps and appends to a temp ledger"),
    ]
    out = []
    try:
        for tool, argv, want, check, what in cases:
            rc, text = _run([os.path.join(bin_dir, tool)] + argv, env=env)
            ok = rc == want and (check is None or bool(check(_json(text) or {})))
            out.append(("fixture:%s" % tool, ok, "%s (exit %s, want %s)" % (what, rc, want)))
        ledger = os.path.join(tmp, "ledger.jsonl")
        n = len(open(ledger).read().splitlines()) if os.path.exists(ledger) else 0
        out.append(("fixture:ledger-line", n == 1, "temp ledger has %d line(s)" % n))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out


FIXTURES = os.path.join(ROOT, "tests", "fixtures")


def resolve_dependency(name):
    """Provenance of one routing dependency, resolved the way `pick` resolves it (picker.live_inputs): `CONDUCTOR`,
    `ORCA`, `OMP` override, otherwise the default location or PATH. `fixture` is true for anything inside this
    toolkit's tests/fixtures; `overridden` is true whenever the environment variable decided the path."""
    if name == "conductor.py":
        var, value = "CONDUCTOR", os.environ.get("CONDUCTOR")
        overridden, path = bool(value), conductor_path()
        found = os.path.isfile(path)
    else:
        var = "ORCA" if name == "orca" else "OMP"
        overridden = var in os.environ
        path = shutil.which(os.environ.get(var, name))
        found = path is not None
    real = os.path.realpath(path) if found else None
    return {"name": name, "env": var, "path": real, "found": found, "overridden": overridden,
            "fixture": bool(real) and _is_fixture(real)}


def _is_fixture(real):
    """True for anything bundled in tests/fixtures however it is spelled: ignoring case (the default macOS filesystem is
    case-insensitive and realpath keeps the spelling it was given) and by file identity (hard links, other names)."""
    base = os.path.realpath(FIXTURES)
    if _within_ci(real, base):
        return True
    try:
        have = os.stat(real)
    except OSError:
        return False
    for dirpath, _, names in os.walk(base):
        for name in names:
            try:
                if os.path.samestat(have, os.stat(os.path.join(dirpath, name))):
                    return True
            except OSError:
                continue
    return False


def routing_mode(deps, trusted_overrides=False):
    """`real`: nothing overridden. `attested-override`: overrides the caller vouched for with --trust-override (never
    a toolkit fixture). `rehearsal`: any fixture, or any override nobody vouched for. Only the first two may be ready."""
    if any(d["fixture"] for d in deps):
        return "rehearsal"
    if any(d["overridden"] for d in deps):
        return "attested-override" if trusted_overrides else "rehearsal"
    return "real"


def _dep_detail(d):
    where = d["path"] if d["found"] else "not found"
    note = " [fixture stand-in]" if d["fixture"] else (" [override via %s]" % d["env"] if d["overridden"] else "")
    return "%s resolved to %s%s" % (d["name"], where, note)


def routing_dependencies(deps=None):
    """[(check name, ok, detail, provenance)] for the three things `pick` needs at run time."""
    deps = deps or [resolve_dependency(n) for n in ("conductor.py", "orca", "omp")]
    return [("routing:%s" % d["name"], d["found"], _dep_detail(d),
             {"path": d["path"], "override": d["overridden"], "fixture": d["fixture"]}) for d in deps]


def routing_task(bin_dir, profile):
    """One benign task through the installed toolkit: select an implement route for `profile`. Read-only: `pick`
    calls conductor.py status, `orca orchestration worker-list` and `omp usage`."""
    rc, text = _run([os.path.join(bin_dir, "pick"), profile, "implement", "--json"])
    result = _json(text) or {}
    ok = rc == 0 and result.get("verdict") == "selected" and result.get("allowed") is True
    return ("routing:installed-pick", ok, "installed pick %s implement: exit %s, verdict %s" % (profile, rc, result.get("verdict")))


def cmd_verify(args):
    inputs = _inputs(args)
    target = resolve_target(args.target, inputs)
    manifest, checks, trusted = integrity(target)
    bin_dir = os.path.join(target, MARK, "bin")
    resolved = [resolve_dependency(n) for n in ("conductor.py", "orca", "omp")]
    mode = routing_mode(resolved, args.trust_override)
    routing = {"ready": False, "mode": mode, "task": "not requested", "rehearsal_passed": False,
               "dependencies": {d["name"]: {k: d[k] for k in ("path", "found", "overridden", "fixture")} for d in resolved}}
    if not trusted:
        checks.append(("fixture:smoke", False, "not run: no complete install, or its files failed integrity; nothing was executed"))
    else:
        checks += smoke(bin_dir)
        if args.live:
            rc, _ = _run([os.path.join(bin_dir, "policy-check"), "--json"])
            checks.append(("live:policy-check", rc == 0, "exit %s on %s" % (rc, inputs["policy_dir"])))
            if args.profile:
                rc, _ = _run([os.path.join(bin_dir, "alias-guard"), args.profile, target])
                checks.append(("live:alias-guard", rc == 0, "exit %s for %s" % (rc, target)))
        if args.require_routing:
            checks += [(n, ok, d) for n, ok, d, _ in routing_dependencies(resolved)]
            if not all(d["found"] for d in resolved):
                routing["task"] = "skipped: dependencies missing"
            else:
                if mode == "rehearsal":
                    checks.append(("routing:real-dependencies", args.rehearsal,
                                   "a dependency is a toolkit fixture or an unvouched override (see routing.dependencies); "
                                   "pass --rehearsal to run it as a labelled rehearsal that never reports ready"))
                if mode == "rehearsal" and not args.rehearsal:
                    routing["task"] = "skipped: rehearsal not requested"
                elif not args.profile:
                    checks.append(("routing:installed-pick", False, "needs --profile to run the benign routing task"))
                    routing["task"] = "needs --profile"
                else:
                    row = routing_task(bin_dir, args.profile)
                    checks.append(row)
                    routing["task"] = "ran"
                    routing["rehearsal_passed"] = bool(row[1]) and mode == "rehearsal"
                    routing["ready"] = bool(row[1]) and mode != "rehearsal"
        if manifest["options"]["with_omp_rules"] and args.omp:
            omp_dep = resolve_dependency("omp")
            if not omp_dep["found"]:
                checks.append(("omp:rules", False, "not run: " + _dep_detail(omp_dep)))
            elif routing_mode([omp_dep], args.trust_override) == "rehearsal":
                checks.append(("omp:rules", False, "not run: omp is a toolkit fixture or an unvouched override (%s); "
                               "--trust-override vouches for one outside tests/fixtures" % _dep_detail(omp_dep)))
            else:
                rc, text = _run([omp_dep["path"], "ttsr", "list", "--json"], cwd=target)
                names = {r.get("name"): r.get("path") for r in (_json(text) or []) if isinstance(r, dict)}
                want = [e["path"] for e in manifest["entries"] if e["path"].startswith(".omp/rules/")]
                got = [p for p in want if names.get(os.path.basename(p)[:-3]) and
                       os.path.realpath(names[os.path.basename(p)[:-3]]) == os.path.realpath(os.path.join(ROOT, "rules", "ttsr", os.path.basename(p)))]
                checks.append(("omp:rules", rc == 0 and len(got) == len(want) > 0, "%d/%d project rules discovered by omp" % (len(got), len(want))))
    ok = all(c[1] for c in checks)
    report = {"schema_version": 1, "command": "verify", "target": target, "verdict": "pass" if ok else "fail",
              "routing": routing, "checks": [{"name": n, "ok": o, "detail": d} for n, o, d in checks]}
    return report, 0 if ok else 1


# ---------------------------------------------------------------- detect

def _get(url):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=2) as r:
            return r.status, r.read(2_000_000).decode("utf-8", "replace")
    except Exception as exc:
        return None, str(exc)


def _port_open(port):
    import socket
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def _row(check, ok, detail, info=False, prov=None):
    row = {"check": check, "ok": ok, "detail": detail, "info": info}
    if prov:
        row.update(prov)
    return row


def _dispatch(dispatch, orca_bin="orca"):
    if not dispatch:
        return None
    rc, text = _run([orca_bin, "orchestration", "worker-show", "--dispatch", dispatch, "--json", "--full"])
    return _json(text) if rc == 0 else None


def _bound(ds, target):
    """(worker, [reasons it is NOT bound]) for a worker-show result. It must be this target's worktree and have
    succeeded: a dispatch for another worktree, or one that failed, says nothing about this install."""
    worker = ((ds or {}).get("result") or {}).get("worker") or {}
    problems = []
    if not (ds or {}).get("ok") or not worker:
        problems.append("worker-show returned no worker")
    if str(worker.get("worktreeId") or "").partition("::")[2] != target:
        problems.append("dispatch belongs to a different worktree")
    if worker.get("state") != "succeeded":
        problems.append("dispatch state is %r, not succeeded" % worker.get("state"))
    return worker, problems


def detect(args):
    inputs = _inputs(args)
    probe = args.probe
    target = os.path.realpath(args.target) if args.target else None
    skip = "skipped: needs --probe"
    comps = {}

    def comp(name, steps):
        """steps: {level: [row]}. A level is reached only when every non-informational row at it and below is ok.
        Informational rows are reported but never raise or block a level."""
        reached, blocked, rows = "absent", False, []
        for level in LEVELS:
            counted = [r for r in steps.get(level, []) if not r["info"]]
            rows += [dict(r, level=level) for r in steps.get(level, [])]
            blocked = blocked or any(r["ok"] is not True for r in counted)
            if counted and not blocked:
                reached = level
        comps[name] = {"level": reached, "checks": rows}

    # toolkit: what is installed, and whether the installed files may be executed at all
    if target:
        manifest, integ, trusted = integrity(target)
    else:
        manifest, integ, trusted = None, [("manifest", False, "no --target")], False
    bindir = os.path.join(target, MARK, "bin") if target else None
    try:
        tk = _toolkit()
        tk_av = [_row("checkout", True, "%s%s" % (tk["commit"][:12], " (dirty)" if tk["dirty"] else ""))]
    except Missing as exc:
        tk_av = [_row("checkout", False, str(exc))]
    try:
        check_prerequisites(inputs)
        tk_av.append(_row("prerequisites", True, "python, PyYAML, git, policy and omp config inputs present"))
    except Missing as exc:
        tk_av.append(_row("prerequisites", False, str(exc)))
    if trusted and all(r["ok"] for r in tk_av):
        tk_use = [_row(n, o, d) for n, o, d in smoke(bindir)]
    else:
        tk_use = [_row("fixture:smoke", None, "skipped: no complete install, failed integrity, or prerequisites unmet; nothing executed")]
    comp("toolkit", {"available": tk_av, "configured": [_row(n, o, d) for n, o, d in integ], "usable": tk_use})

    # policy (source of truth; read in-process)
    pol_files = [os.path.isfile(os.path.join(inputs["policy_dir"], n)) for n in ("providers.json", "aliases.json")]
    pol = {"available": [_row("files", all(pol_files), inputs["policy_dir"])]}
    if all(pol_files) and os.path.isfile(inputs["omp_config"]):
        try:
            res = check_policy(inputs["policy_dir"], load_omp_config(inputs["omp_config"]))
            pol["configured"] = [_row("policy-check", res["verdict"] == "pass", "; ".join(e["message"] for e in res["errors"][:3]) or "pass")]
        except Exception as exc:
            pol["configured"] = [_row("policy-check", False, str(exc))]
    if probe and trusted:
        rc, _ = _run([os.path.join(bindir, "policy-check"), "--json"])
        pol["usable"] = [_row("installed-policy-check", rc == 0, "installed wrapper, exit %s on %s" % (rc, inputs["policy_dir"]))]
        if args.profile:
            rc, _ = _run([os.path.join(bindir, "alias-guard"), args.profile, target])
            pol["usable"].append(_row("alias-guard", rc == 0, "exit %s for profile %s" % (rc, args.profile)))
    else:
        pol["usable"] = [_row("installed-policy-check", None, skip if not probe else "skipped: install not trusted")]
    comp("policy", pol)

    # routing: what `pick` needs beyond the toolkit. Fixtures in verify never stand in for these, and a dependency
    # that is a toolkit fixture or an unvouched override caps the component at `available` (rehearsal).
    resolved = {n: resolve_dependency(n) for n in ("conductor.py", "orca", "omp")}
    mode = routing_mode(list(resolved.values()), args.trust_override)
    rt = {"available": [_row(n, ok, d, prov=pv) for n, ok, d, pv in routing_dependencies(list(resolved.values()))]}
    rt["available"].append(_row("routing:mode", mode != "rehearsal", "mode=%s%s" % (
        mode, "; rehearsal dependencies never reach usable. Use `verify --require-routing --rehearsal` to rehearse" if mode == "rehearsal" else "")))
    if probe and trusted and args.profile and all(d["found"] for d in resolved.values()) and mode != "rehearsal":
        n, ok, d = routing_task(bindir, args.profile)
        rt["usable"] = [_row(n, ok, d)]
    else:
        rt["usable"] = [_row("routing:installed-pick", None, "skipped: needs --probe, a trusted install, --profile, all dependencies and a non-rehearsal mode")]
    comp("routing", rt)

    # orca: resolved exactly like the routing dependency (ORCA override included). A fixture or unvouched override is
    # reported but never configured or above.
    orca_dep = resolved["orca"]
    orca_trust = routing_mode([orca_dep], args.trust_override) != "rehearsal"
    orca_bin = orca_dep["path"]
    rc, ver = _run([orca_bin, "--version"]) if orca_bin else (None, "orca not on PATH")
    inside = bool(os.environ.get("ORCA_TERMINAL_HANDLE") or os.environ.get("ORCA_AGENT_SESSION_ID"))
    orca = {"available": [_row("cli", rc == 0, "%s%s" % (ver.strip()[:80], "" if orca_trust or not orca_bin else " [rehearsal binary: " + _dep_detail(orca_dep) + "]"),
                               prov={"path": orca_dep["path"], "override": orca_dep["overridden"], "fixture": orca_dep["fixture"]}),
                          _row("inside_orca_env", inside, "yes" if inside else "no", info=True)]}
    ds = None
    if probe and rc == 0 and orca_trust:
        c, t = _run([orca_bin, "status", "--json"])
        status = _json(t) if c == 0 else None
        reach = bool(status and status.get("ok") and ((status.get("result") or {}).get("runtime") or {}).get("reachable"))
        orca["configured"] = [_row("runtime_reachable", reach, "orca status")]
        if reach and target:
            c, t = _run([orca_bin, "worktree", "current", "--json"], cwd=target)
            wt = _json(t) or {}
            path = ((wt.get("result") or {}).get("worktree") or {}).get("path")
            c2, t2 = _run([orca_bin, "orchestration", "worker-list", "--limit", "1", "--json"])
            wl = _json(t2) or {}
            orca["usable"] = [_row("worktree_registered", bool(wt.get("ok")) and path == target, "orca worktree current returns this target (%s)" % ("a worktree" if path else "no worktree")),
                              _row("worker_api", bool(wl.get("ok")), "orchestration worker-list (read-only)")]
        if reach:
            ds = _dispatch(args.dispatch, orca_bin)
            if args.dispatch:
                worker, problems = _bound(ds, target)
                orca["proven"] = [_row("dispatch_bound_to_target", not problems, "worker-show %s: %s" % (
                    args.dispatch, "bound to this worktree and succeeded" if not problems else "; ".join(problems)))]
            else:
                orca["proven"] = [_row("dispatch_bound_to_target", None, "skipped: needs --dispatch")]
    else:
        orca["configured"] = [_row("runtime_reachable", None, skip)]
    comp("orca", orca)

    # omp adapter. Rules are discoverable and Orca may have launched omp, but nothing here shows omp consulted the
    # installed rules while doing work, so this component is capped at `usable`.
    omp_dep = resolved["omp"]
    omp_trust = routing_mode([omp_dep], args.trust_override) != "rehearsal"
    omp_bin = omp_dep["path"]
    rc, ver = _run([omp_bin, "--version"]) if omp_bin else (None, "omp not on PATH")
    roles = {}
    if os.path.isfile(inputs["omp_config"]):
        try:
            roles = load_omp_config(inputs["omp_config"]).get("modelRoles") or {}
        except Exception:
            roles = {}
    omp = {"available": [_row("cli", rc == 0, ver.strip()[:80],
                              prov={"path": omp_dep["path"], "override": omp_dep["overridden"], "fixture": omp_dep["fixture"]})],
           "configured": [_row("modelRoles", isinstance(roles, dict) and "implement" in roles, "implement role %s" % ("set" if "implement" in roles else "missing"))]}
    if probe and rc == 0 and omp_trust:
        c, t = _run([omp_bin, "ttsr", "list", "--json"], cwd=target if trusted else ROOT)
        omp["usable"] = [_row("ttsr_list", c == 0, "omp loads its rule set")]
        if trusted and manifest["options"]["with_omp_rules"]:
            names = {r.get("name") for r in (_json(t) or []) if isinstance(r, dict)}
            have = [e["path"] for e in manifest["entries"] if e["path"].startswith(".omp/rules/")]
            omp["usable"].append(_row("project_rules", all(os.path.basename(p)[:-3] in names for p in have) and bool(have), "%d installed rules discovered" % len(have)))
        if args.dispatch and ds:
            worker, problems = _bound(ds, target)
            eff = ((worker.get("startOptions") or {}).get("launch") or {}).get("effective") or {}
            omp["usable"].append(_row("dispatch_agent", (eff.get("agent") == "omp") if not problems else None,
                                      "Orca records effective.agent=%r for the bound dispatch; that does not show omp loaded the installed rules" % eff.get("agent"), info=True))
    else:
        omp["usable"] = [_row("ttsr_list", None, skip if not (probe and rc == 0) else "skipped: omp is a rehearsal binary")]
    comp("omp_adapter", omp)

    # phoenix (optional). Project names are listed for information only and never raise a level.
    compose = os.path.join(ROOT, "ops", "observability", "docker-compose.yml")
    dk = shutil.which("docker")
    phx = {"available": [_row("docker", bool(dk), dk or "docker not on PATH"), _row("compose_file", os.path.isfile(compose), compose)]}
    if probe and dk:
        c, t = _run(["docker", "compose", "-f", compose, "ps", "-q"])
        phx["configured"] = [_row("containers_running", c == 0 and len(t.split()) >= 2, "docker compose ps (read-only)")]
        st, _ = _get(PHOENIX + "/healthz")
        phx["usable"] = [_row("phoenix_healthz", st == 200, PHOENIX + "/healthz"), _row("collector_4318", _port_open(4318), "127.0.0.1:4318")]
        st, body = _get(PHOENIX + "/v1/projects")
        names = {p.get("name") for p in ((_json(body) or {}).get("data") or [])} if st == 200 else set()
        want = "conductor-" + (args.profile or "personal")
        phx["usable"].append(_row("project_listed", want in names,
                                  "Phoenix lists a project named %s. A name is not evidence of who sent spans, that any exist, or how recent they are." % want, info=True))
    else:
        phx["configured"] = [_row("containers_running", None, skip)]
    comp("phoenix", phx)

    return {"schema_version": 1, "command": "detect", "target": target, "probe": probe, "components": comps}


def _unmet(report, requires):
    out = []
    for item in requires:
        name, _, level = item.partition(":")
        have = report["components"].get(name, {}).get("level", "absent")
        order = ("absent",) + LEVELS
        if level not in LEVELS or name not in report["components"]:
            out.append("%s: unknown requirement" % item)
        elif order.index(have) < order.index(level):
            out.append("%s: have %s" % (item, have))
    return out


# ---------------------------------------------------------------- CLI

def main(argv=None):
    p = Usage(prog="conductor-install", description="Project-local conductor-orca installer. See docs/install.md.")
    sub = p.add_subparsers(dest="cmd", required=True, parser_class=Usage)

    def common(sp, target_required=True):
        sp.add_argument("--target", required=target_required, help="git work-tree root to install into")
        sp.add_argument("--policy-dir", help="policy directory (default: $POLICY_DIR, else the toolkit default, see docs/install.md)")
        sp.add_argument("--omp-config", help="omp config.yml (default: $OMP_CONFIG, else ~/.omp/agent/config.yml)")

    for name, help_ in (("plan", "dry run: list every write, change nothing"), ("install", "apply; idempotent")):
        sp = sub.add_parser(name, help=help_)
        common(sp)
        sp.add_argument("--with-omp-rules", action="store_true", help="symlink rules/ttsr/*.md into <target>/.omp/rules")
    common(sub.add_parser("uninstall", help="remove only unmodified entries listed in the manifest"))
    sp = sub.add_parser("verify", help="manifest integrity + synthetic gate smoke test")
    common(sp)
    sp.add_argument("--live", action="store_true", help="also run the installed policy-check (and alias-guard with --profile) on live inputs")
    sp.add_argument("--profile")
    sp.add_argument("--require-routing", action="store_true",
                    help="also require conductor.py, orca and omp, and run one benign installed `pick <profile> implement` (needs --profile)")
    sp.add_argument("--rehearsal", action="store_true",
                    help="allow --require-routing to run with fixture or overridden dependencies; the result is labelled rehearsal and never ready")
    sp.add_argument("--trust-override", action="store_true",
                    help="vouch that a CONDUCTOR/ORCA/OMP override outside tests/fixtures is the real dependency (mode attested-override)")
    sp.add_argument("--omp", action="store_true", help="also run `omp ttsr list` in the target (omp may populate its own cache under HOME and reads project config)")
    sp = sub.add_parser("detect", help="available/configured/usable/proven per component")
    common(sp, target_required=False)
    sp.add_argument("--probe", action="store_true", help="run read-only probes (installed gates after an integrity check, omp ttsr list, orca status/worktree/worker-list/worker-show, docker ps, loopback GETs)")
    sp.add_argument("--profile", help="profile for alias-guard and Phoenix project name (default personal)")
    sp.add_argument("--trust-override", action="store_true",
                    help="vouch that a CONDUCTOR/ORCA/OMP override outside tests/fixtures is the real dependency")
    sp.add_argument("--dispatch", help="Orca dispatch id; counts as proof only if it is this target's worktree and succeeded")
    sp.add_argument("--require", action="append", default=[], metavar="COMPONENT:LEVEL")
    args = p.parse_args(argv)
    try:
        if args.cmd in ("plan", "install"):
            report, code = cmd_install(args, args.cmd == "plan")
        elif args.cmd == "uninstall":
            report, code = cmd_uninstall(args)
        elif args.cmd == "verify":
            report, code = cmd_verify(args)
        else:
            report = detect(args)
            unmet = _unmet(report, args.require)
            report["requirements_unmet"] = unmet
            code = 1 if unmet else 0
    except (Refused, Missing) as exc:
        report, code = {"schema_version": 1, "command": args.cmd, "verdict": "refused" if isinstance(exc, Refused) else "missing_prerequisite",
                        "error": str(exc)}, exc.exit_code
    print(json.dumps(report, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
