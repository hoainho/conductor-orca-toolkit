"""Deterministic identity check: one alias (email, ssh host alias, remote prefix) per company profile."""
import json
import os
import re
import shlex
import subprocess
import sys

from .common import default_policy_dir

ZERO = "0" * 40


class ConfigError(Exception):
    pass


def aliases_path():
    return os.environ.get("ALIASES_JSON") or os.path.join(default_policy_dir(), "aliases.json")


def git(args, cwd=None, check=False):
    """Run a read-only git command; returns (rc, stdout)."""
    r = subprocess.run(["git"] + args, cwd=cwd, capture_output=True, text=True)
    return r.returncode, r.stdout.strip()


def load_aliases(path=None):
    path = path or aliases_path()
    try:
        data = json.load(open(path))
    except (OSError, ValueError) as e:
        raise ConfigError("cannot read aliases.json (%s): %s" % (path, e))
    if not isinstance(data.get("profiles"), dict):
        raise ConfigError("aliases.json has no 'profiles' object")
    return data


def global_email():
    rc, out = git(["config", "--global", "user.email"])
    return out if rc == 0 and out else None


def resolved_emails(profile):
    """Concrete emails a profile may use ('global' resolved via the global gitconfig)."""
    emails = []
    for e in profile.get("git_emails") or []:
        if e == "global":
            g = global_email()
            if g:
                emails.append(g.lower())
        else:
            emails.append(e.lower())
    return emails


def is_empty(profile):
    return profile.get("git_emails") is None or profile.get("ssh_aliases") is None or profile.get("remote_prefixes") is None


def parse_ssh_host(url):
    """Host of an ssh remote (scp-like or ssh://), else None."""
    m = re.match(r"^ssh://(?:[^@/]+@)?([^/:]+)", url)
    if m:
        return m.group(1)
    m = re.match(r"^(?:[^@/\s]+@)?([^/:\s]+):(?!//)", url)
    if m and "://" not in url:
        return m.group(1)
    return None


def url_owner(url, name, profile):
    """Does `profile` own this remote URL? Returns True/False."""
    for pre in profile.get("remote_prefixes") or []:
        if url.startswith(pre):
            return True
    host = parse_ssh_host(url)
    return bool(host and host in (profile.get("ssh_aliases") or []))


def other_owner_of_url(url, me, data):
    for name, p in data["profiles"].items():
        if name != me and url_owner(url, name, p):
            return name
    return None


def other_owner_of_email(email, me, data):
    for name, p in data["profiles"].items():
        if name != me and email.lower() in resolved_emails(p):
            return name
    return None


def remotes(wt):
    rc, out = git(["remote"], wt)
    if rc != 0:
        raise ConfigError("not a git worktree: %s" % wt)
    urls = []
    for name in out.split():
        for flag in ([], ["--push"]):
            rc, u = git(["remote", "get-url", "--all"] + flag + [name], wt)
            for line in u.splitlines():
                if (name, line) not in urls:
                    urls.append((name, line))
    return urls


def default_branch_ref(wt):
    rc, out = git(["symbolic-ref", "--quiet", "refs/remotes/origin/HEAD"], wt)
    cands = [out] if rc == 0 and out else []
    cands += ["refs/remotes/origin/main", "refs/remotes/origin/master", "refs/heads/main", "refs/heads/master"]
    for c in cands:
        if git(["rev-parse", "--verify", "--quiet", c], wt)[0] == 0:
            return c
    return None


def branch_commit_emails(wt):
    ref = default_branch_ref(wt)
    if not ref:
        raise ConfigError("cannot determine default branch (no origin/HEAD, main or master)")
    rc, base = git(["merge-base", "HEAD", ref], wt)
    if rc != 0 or not base:
        raise ConfigError("no merge-base between HEAD and %s" % ref)
    rc, out = git(["log", "--format=%H %ae", "%s..HEAD" % base], wt)
    return [tuple(l.split(" ", 1)) for l in out.splitlines() if l.strip()], ref


def pushed_commit_emails(wt, stdin_text):
    """Author emails of commits a push would send (pre-push hook stdin: lref lsha rref rsha)."""
    found = []
    for line in stdin_text.splitlines():
        parts = line.split()
        if len(parts) < 4 or parts[1] == ZERO:
            continue
        lsha, rsha = parts[1], parts[3]
        rng = [lsha, "--not", "--remotes"] if rsha == ZERO else ["%s..%s" % (rsha, lsha)]
        rc, out = git(["log", "--format=%H %ae"] + rng, wt)
        found += [tuple(l.split(" ", 1)) for l in out.splitlines() if l.strip()]
    return found


def check(profile_name, wt, pre_push=False, push_args=(), stdin_text="", aliases=None):
    data = aliases if aliases is not None else load_aliases()
    if profile_name not in data["profiles"]:
        raise ConfigError("unknown profile %r (known: %s)" % (profile_name, ", ".join(data["profiles"])))
    wt = os.path.abspath(wt)
    if not os.path.isdir(wt) or git(["rev-parse", "--git-dir"], wt)[0] != 0:
        raise ConfigError("not a git worktree: %s" % wt)
    prof = data["profiles"][profile_name]
    violations = []
    result = {"profile": profile_name, "worktree": wt, "pre_push": pre_push, "checks": {}}

    def refuse(check_name, value, reason, owner=None):
        violations.append({"check": check_name, "value": value, "reason": reason, "owner": owner})

    if is_empty(prof):
        refuse("profile", profile_name, "profile %s has no identity configured (status %s); every alias is refused"
               % (profile_name, prof.get("status")))
        result.update(verdict="refused", violations=violations)
        return result

    allowed_emails = resolved_emails(prof)
    # (a) remotes
    urls = remotes(wt)
    if pre_push and len(push_args) >= 2 and (None, push_args[1]) not in urls:
        urls.append((push_args[0], push_args[1]))
    bad = 0
    for name, url in urls:
        if url_owner(url, profile_name, prof):
            continue
        bad += 1
        owner = other_owner_of_url(url, profile_name, data)
        host = parse_ssh_host(url)
        if owner:
            refuse("remote", url, "remote %s belongs to profile %s, not %s" % (name, owner, profile_name), owner)
        elif host in data.get("unassigned_ssh_aliases", []):
            refuse("remote", url, "ssh alias %s is unassigned (owned by no profile); not allowed for %s" % (host, profile_name))
        else:
            refuse("remote", url, "remote %s is not under any remote_prefixes or ssh_aliases of %s" % (name, profile_name))
    result["checks"]["remotes"] = {"ok": bad == 0, "count": len(urls)}

    # (b) effective author email
    rc, eff = git(["config", "user.email"], wt)
    eff = eff if rc == 0 else ""
    if not eff:
        refuse("author_email", None, "no effective user.email is configured")
    elif eff.lower() not in allowed_emails:
        owner = other_owner_of_email(eff, profile_name, data)
        refuse("author_email", eff, ("email belongs to profile %s, not %s" % (owner, profile_name)) if owner
               else "email is not one of %s's git_emails" % profile_name, owner)
    result["checks"]["author_email"] = {"ok": bool(eff) and eff.lower() in allowed_emails, "value": eff or None}

    # (c) commit authors
    if pre_push:
        commits = pushed_commit_emails(wt, stdin_text)
        base = "pushed commits"
    else:
        commits, base = branch_commit_emails(wt)
    seen = set()
    cbad = 0
    for sha, em in commits:
        if em.lower() in allowed_emails:
            continue
        cbad += 1
        if em.lower() in seen:
            continue
        seen.add(em.lower())
        owner = other_owner_of_email(em, profile_name, data)
        refuse("commit_author", em, ("commit %s authored with an email of profile %s, not %s" % (sha[:9], owner, profile_name)) if owner
               else "commit %s authored with %s, not one of %s's git_emails" % (sha[:9], em, profile_name), owner)
    result["checks"]["commit_authors"] = {"ok": cbad == 0, "commits": len(commits), "base": base}

    result["verdict"] = "refused" if violations else "pass"
    result["violations"] = violations
    return result


def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(prog="alias-guard", description="Check a worktree uses only its profile's identity. Exit 0 pass, 2 refused, 3 config error.")
    p.add_argument("profile")
    p.add_argument("worktree")
    p.add_argument("--pre-push", action="store_true", help="git pre-push mode: reads ref lines on stdin; extra args are remote name and URL")
    p.add_argument("push_args", nargs="*")
    a = p.parse_intermixed_args(argv)
    stdin_text = ""
    if a.pre_push and not sys.stdin.isatty():
        stdin_text = sys.stdin.read()
    try:
        res = check(a.profile, a.worktree, a.pre_push, a.push_args, stdin_text)
    except ConfigError as e:
        print(json.dumps({"verdict": "config_error", "error": str(e)}, indent=2))
        return 3
    print(json.dumps(res, indent=2))
    return 0 if res["verdict"] == "pass" else 2


HOOK = """#!/bin/sh
# installed by conductor-orca install-pre-push; do not edit
PROFILE_DEFAULT=%(profile)s
PROFILE="${CONDUCTOR_PROFILE:-$PROFILE_DEFAULT}"
if [ -z "$PROFILE" ]; then
  echo "pre-push: no CONDUCTOR_PROFILE set; refusing" >&2
  exit 3
fi
exec %(guard)s "$PROFILE" %(wt)s --pre-push "$@"
"""


def render_hook(profile, guard, worktree):
    """Hook text with each caller value quoted as one shell word. Profile, guard and worktree are data: quotes,
    spaces, `$(...)` or backticks in them must reach alias-guard unchanged and never run."""
    return HOOK % {"profile": shlex.quote(profile), "guard": shlex.quote(guard), "wt": shlex.quote(worktree)}


def install_main(argv=None):
    import argparse
    p = argparse.ArgumentParser(prog="install-pre-push", description="Write a pre-push hook that calls alias-guard.")
    p.add_argument("worktree")
    p.add_argument("--profile", default="", help="default profile baked into the hook (CONDUCTOR_PROFILE overrides)")
    p.add_argument("--force", action="store_true", help="overwrite an existing pre-push hook")
    a = p.parse_args(argv)
    wt = os.path.abspath(a.worktree)
    rc, path = git(["rev-parse", "--git-path", "hooks/pre-push"], wt)
    if rc != 0:
        print("install-pre-push: not a git worktree: %s" % wt, file=sys.stderr)
        return 3
    path = path if os.path.isabs(path) else os.path.join(wt, path)
    if os.path.exists(path) and not a.force:
        print("install-pre-push: %s exists; use --force to overwrite" % path, file=sys.stderr)
        return 2
    guard = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin", "alias-guard")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(render_hook(a.profile, guard, wt))
    os.chmod(path, 0o755)
    print(path)
    return 0
