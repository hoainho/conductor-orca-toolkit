---
description: Use only the current profile's git email, SSH alias and remotes.
condition: 'git\s+(commit|push|pull|fetch|clone|remote|config)\b|\bssh\s|GIT_(AUTHOR|COMMITTER)_EMAIL|user\.email|[\w.-]+@[\w-]+(\.[\w-]+)+:|https?://(www\.)?(github|gitlab|bitbucket)[\w.-]*/'
scope:
  - tool:bash
question: Does this git command use an author email, SSH host alias or remote URL that is NOT in the current company profile's git_emails, ssh_aliases or remote_prefixes (given in the task context or aliases.json), or that belongs to another profile? Answer no when every email, alias and remote it uses matches the current profile.
---
STOP. That identity belongs to another profile (or to none). Use only this profile's git email, SSH alias and remotes. Run `alias-guard <profile> <worktree>` and fix the remote or email it names; never use another profile's alias, even if it would work. Do not change git config to work around this; ask your coordinator.
