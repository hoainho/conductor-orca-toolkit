"""Read-only validation for the versioned policy repository."""
import json
import os
import sys

from .common import load_omp_config, load_policy, policy_dir, provider_of, selectors_of
from .schema import validate


class PolicyError(Exception):
    pass


def _error(errors, code, message, **details):
    errors.append(dict({"code": code, "message": message}, **details))


def _schema_errors(name, value, errors, source):
    for message in validate(value, name):
        _error(errors, "schema", "%s: %s" % (source, message), source=source)


def _alias_owners(aliases, errors):
    owners = {}
    fields = ("git_emails", "ssh_aliases", "remote_prefixes", "gh_account")
    for profile, identity in (aliases.get("profiles") or {}).items():
        for field in fields:
            values = identity.get(field)
            if values is None:
                continue
            if not isinstance(values, list):
                values = [values]
            for raw in values:
                if not isinstance(raw, str) or not raw:
                    continue
                key = (field, raw.casefold())
                owners.setdefault(key, []).append(profile)
    for (field, value), profiles in sorted(owners.items()):
        unique = sorted(set(profiles))
        if len(unique) > 1:
            _error(errors, "alias_multiple_owners",
                   "%s alias %r is owned by profiles %s" % (field, value, ", ".join(unique)),
                   alias_type=field, alias=value, owners=unique)
    for raw in aliases.get("unassigned_ssh_aliases") or []:
        profiles = sorted(set(owners.get(("ssh_aliases", str(raw).casefold()), [])))
        if profiles:
            _error(errors, "alias_assigned_and_unassigned",
                   "ssh alias %r is both assigned and unassigned" % raw,
                   alias=raw, owners=profiles)


def _role_routes(profile_name, profile, providers, omp_config, errors):
    if profile.get("status") != "active":
        return
    allowed = set(profile.get("providers_allowed") or [])
    needed = profile.get("roles_needed") or list((providers.get("roles") or {}).keys())
    roles = omp_config.get("modelRoles") or {}
    capabilities = providers.get("providers") or {}
    for role in needed:
        route = roles.get(role)
        if not route:
            _error(errors, "role_unmapped", "profile %s needs role %s but omp modelRoles has no selector" %
                   (profile_name, role), profile=profile_name, role=role)
            continue
        selector = selectors_of(route)[0]
        access_provider = provider_of(selector)
        if access_provider not in allowed:
            _error(errors, "provider_not_allowed",
                   "profile %s needs role %s but its selector %s uses provider %s outside providers_allowed" %
                   (profile_name, role, selector, access_provider), profile=profile_name, role=role,
                   provider=access_provider, selector=selector)
            continue
        capability = capabilities.get(access_provider)
        if capability is None:
            _error(errors, "unknown_provider", "profile %s allows unknown provider %s" %
                   (profile_name, access_provider), profile=profile_name, provider=access_provider)
        elif role not in (capability.get("allowed_roles") or []):
            _error(errors, "provider_role_forbidden",
                   "provider %s is routed to role %s for profile %s but allowed_roles excludes it" %
                   (access_provider, role, profile_name), profile=profile_name, role=role,
                   provider=access_provider, selector=selector)
        if access_provider == "minimax-code" and role != "chore":
            _error(errors, "minimax_non_chore", "MiniMax may serve only chore, not %s" % role,
                   profile=profile_name, role=role, selector=selector)


def _minimax_policy(providers, omp_config, errors):
    minimax = (providers.get("providers") or {}).get("minimax-code") or {}
    for role in minimax.get("allowed_roles") or []:
        if role != "chore":
            _error(errors, "minimax_non_chore", "MiniMax allowed_roles contains forbidden role %s" % role,
                   role=role)
    for role in (providers.get("roles") or {}):
        for selector in selectors_of((omp_config.get("modelRoles") or {}).get(role)):
            if provider_of(selector) == "minimax-code" and role != "chore":
                _error(errors, "minimax_non_chore", "omp role %s routes to MiniMax; only chore is allowed" % role,
                       role=role, selector=selector)
    for pattern, selectors in (((omp_config.get("retry") or {}).get("fallbackChains") or {}).items()):
        for selector in selectors or []:
            if provider_of(selector) == "minimax-code":
                _error(errors, "minimax_fallback",
                       "MiniMax cannot be a fallback target because fallback chains are not chore-specific",
                       chain=pattern, selector=selector)


def check_policy(path=None, omp_config=None):
    path = path or policy_dir()
    errors = []
    try:
        data = load_policy(path)
    except (OSError, ValueError) as exc:
        raise PolicyError("cannot load policy directory %s: %s" % (path, exc))
    providers, aliases = data["providers"], data["aliases"]
    _schema_errors("providers", providers, errors, "providers.json")
    _schema_errors("aliases", aliases, errors, "aliases.json")
    for name, profile in sorted(data["profiles"].items()):
        _schema_errors("profile", profile, errors, "profiles/%s.json" % name)
    _alias_owners(aliases, errors)
    omp_config = omp_config if omp_config is not None else load_omp_config()
    _minimax_policy(providers, omp_config, errors)
    for name, profile in sorted(data["profiles"].items()):
        _role_routes(name, profile, providers, omp_config, errors)
    return {"schema_version": 1, "policy_dir": os.path.abspath(path),
            "verdict": "pass" if not errors else "fail", "errors": errors}


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(prog="policy-check", description="Validate the live conductor policy without modifying it.")
    parser.add_argument("--json", action="store_true", help="compact JSON output")
    args = parser.parse_args(argv)
    try:
        result = check_policy()
    except (PolicyError, OSError, ValueError) as exc:
        print(json.dumps({"schema_version": 1, "verdict": "error", "error": str(exc)}, indent=2))
        return 3
    print(json.dumps(result, indent=None if args.json else 2, sort_keys=args.json))
    return 0 if result["verdict"] == "pass" else 2


if __name__ == "__main__":
    sys.exit(main())
