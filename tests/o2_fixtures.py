import copy


PROVIDERS = {
    "schema_version": 1,
    "roles": {
        "implement": "write code",
        "verify": "verify evidence",
        "review": "review evidence",
        "chore": "exact edits",
    },
    "providers": {
        "openai-codex": {"allowed_roles": ["implement", "verify", "review", "chore"]},
        "devin": {"allowed_roles": ["implement", "verify", "review", "chore"]},
        "anthropic": {"allowed_roles": ["implement", "verify", "review", "chore"]},
        "minimax-code": {"allowed_roles": ["chore"]},
    },
    "independence": {
        "review_vs_implement": "different_vendor",
        "verify_vs_implement": "different_vendor",
        "review_selectors": [
            "openai-codex/gpt-6-astra:high",
            "devin/claude-sonnet-5-5:high",
            "anthropic/claude-sonnet-5-5:high",
        ],
    },
    "limits": {"max_workers_total": 4, "max_workers_per_provider": 2},
}

ALIASES = {
    "schema_version": 1,
    "profiles": {
        "personal": {
            "bot": "Demo",
            "git_emails": ["global"],
            "ssh_aliases": ["github-personal"],
            "remote_prefixes": ["https://github.com/acme/"],
            "gh_account": "acme",
            "status": "active",
        }
    },
    "unassigned_ssh_aliases": [],
}

PROFILE = {
    "schema_version": 1,
    "company": "personal",
    "bot": "Demo",
    "repos": [],
    "providers_allowed": ["openai-codex", "devin", "anthropic", "minimax-code"],
    "roles_needed": ["implement", "verify", "review", "chore"],
    "status": "active",
    "workspace_root": "/tmp/personal",
    "nano_brain_tags": ["company:personal"],
}

OMP_CONFIG = {
    "modelRoles": {
        "implement": "devin/claude-sonnet-5-5:high",
        "verify": "openai-codex/gpt-6.1-sol:high",
        "review": "openai-codex/gpt-6-astra:high",
        "chore": "minimax-code/MiniMax-M3.1-Flash:high",
    },
    "retry": {
        "fallbackChains": {
            "devin/*": [
                "openai-codex/gpt-6.1-sol:high",
                "anthropic/claude-sonnet-5-5:high",
            ],
            "openai-codex/*": [
                "devin/gpt-6-2-sol:high",
                "anthropic/claude-sonnet-5-5:high",
            ],
        }
    },
}


def clone(value):
    return copy.deepcopy(value)


def usage(*rows):
    return {
        "reports": [
            {
                "provider": provider,
                "limits": [{"amount": {"remainingFraction": remaining},
                            "window": {"resetsAt": reset}}],
                "metadata": {"allowed": remaining > 0, "limitReached": remaining <= 0},
            }
            for provider, remaining, reset in rows
        ]
    }
