"""Safe profile proposal/apply helper. It never creates bots or edits identity/config surfaces."""
import json
import os
import re
import shlex
import sys
import tempfile

from .common import load_json, policy_dir
from .schema import SCHEMA_VERSION, validate


class ProfileError(Exception):
    pass


def _atomic_json(path, value):
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".new-profile-", dir=directory, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def new_profile(name, bot, root, policy_path=None, apply=False):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name):
        raise ProfileError("profile name must match [a-z0-9][a-z0-9_-]*")
    if not bot.strip():
        raise ProfileError("bot name must not be empty")
    policy_path = policy_path or policy_dir()
    root = os.path.abspath(os.path.expanduser(root))
    profile_path = os.path.join(policy_path, "profiles", name + ".json")
    aliases_path = os.path.join(policy_path, "aliases.json")
    if os.path.lexists(profile_path):
        raise ProfileError("profile already exists: %s" % profile_path)
    try:
        aliases = load_json(aliases_path)
    except (OSError, ValueError) as exc:
        raise ProfileError("cannot read aliases.json: %s" % exc)
    if name in (aliases.get("profiles") or {}):
        raise ProfileError("aliases.json already contains profile %s" % name)
    aliases = dict(aliases)
    aliases.setdefault("schema_version", SCHEMA_VERSION)
    aliases["profiles"] = dict(aliases.get("profiles") or {})
    aliases["profiles"][name] = {
        "bot": bot,
        "git_emails": None,
        "ssh_aliases": None,
        "remote_prefixes": None,
        "gh_account": None,
        "status": "needs_owner",
    }
    aliases.setdefault("unassigned_ssh_aliases", [])
    profile = {
        "schema_version": SCHEMA_VERSION,
        "company": name,
        "bot": bot,
        "repos": [],
        "providers_allowed": None,
        "roles_needed": [],
        "status": "needs_owner",
        "workspace_root": root,
        "nano_brain_tags": ["company:" + name],
        "nano_brain_workspace": name,
        "high_risk_extra": [],
        "_missing": "owner must set providers, identity, repositories, tests, tickets and chat before activation",
    }
    validation = validate(profile, "profile") + validate(aliases, "aliases")
    if validation:
        raise ProfileError("proposed policy is invalid: " + "; ".join(validation))
    quoted_root, quoted_bot = shlex.quote(root), shlex.quote(bot)
    commands = [
        "cd %s && nano-brain init" % quoted_root,
        "orca bot create --offer --name %s --purpose %s --worktree %s" % (
            quoted_bot, shlex.quote("Own the %s profile and start by reading its policy." % name),
            shlex.quote("path:" + root)),
    ]
    plan = {
        "schema_version": SCHEMA_VERSION,
        "mode": "apply" if apply else "dry-run",
        "profile_path": profile_path,
        "profile": profile,
        "aliases_path": aliases_path,
        "alias_entry": aliases["profiles"][name],
        "root": root,
        "commands": commands,
        "notes": ["No bot was created.", "Git and SSH configuration were not changed."],
    }
    if apply:
        # The profile file is exclusive; aliases is atomically replaced only after the exclusive create succeeds.
        os.makedirs(os.path.dirname(profile_path), exist_ok=True)
        if os.path.exists(root) and not os.path.isdir(root):
            raise ProfileError("workspace root exists and is not a directory: %s" % root)
        os.makedirs(root, exist_ok=True)
        created = False
        try:
            fd = os.open(profile_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
            created = True
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(profile, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            _atomic_json(aliases_path, aliases)
        except Exception:
            # Avoid leaving a partial new profile when aliases/root could not be written.
            if created and os.path.isfile(profile_path):
                os.unlink(profile_path)
            raise
    return plan


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(prog="new-profile", description="Propose a versioned profile and null identity; dry-run by default.")
    parser.add_argument("name")
    parser.add_argument("--bot", required=True)
    parser.add_argument("--root", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    try:
        plan = new_profile(args.name, args.bot, args.root, apply=args.apply)
    except (OSError, ValueError, ProfileError) as exc:
        print("new-profile: %s" % exc, file=sys.stderr)
        return 2
    print(json.dumps(plan, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
