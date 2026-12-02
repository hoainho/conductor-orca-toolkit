# Conductor-Orca architecture

This repository turns the conductor playbook (your own `playbook.md` in the policy directory) into small deterministic gates around Orca and omp. Models may propose work and evidence; versioned contracts and exit codes decide whether the work is dispatchable or acceptable. The gates read the live policy, omp config, conductor state, Orca worker state and quota reports, and never edit those sources of truth. The one command that writes policy is `new-profile --apply` (without `--apply` it only prints), to be run with the owner's intent.

## Layers

| Layer | Source of truth | Code boundary | Failure mode |
|---|---|---|---|
| Policy | `policy/providers.json`, `aliases.json`, `profiles/*.json`, `playbook.md` | `policy-check`, `new-profile` | Fail closed before dispatch |
| Selection | omp `modelRoles` and `fallbackChains`, provider capabilities, live quota/capacity | `pick` | Exit 2 when no selector is permitted; exit 3 at capacity |
| Work contract | Task YAML and worker-report JSON | schemas plus `report-check` | Reject missing evidence, scope drift and weakened tests |
| Provenance | Policy commit, playbook version, model-role hash | `ledger-append` | Refuse an invalid or unstamped ledger line |
| Advisory intelligence | NanoBrain context, Jev questions, omp TTSR rules | existing context/Jev wrappers and `rules/ttsr` | Degrade explicitly; never override a deterministic gate |

Dependencies point inward: CLI wrappers parse input and collect observations, domain modules make deterministic decisions, and schemas define the boundary objects. Domain functions accept data as arguments so unit tests use fixtures rather than live services.

## Contracts

Contract version 1 consists of eight JSON Schemas in `schemas/` (the eighth, `install-manifest`, belongs to [`docs/install.md`](install.md)):

- `profile`: one company/bot boundary, its root, repositories, provider allowlist and required roles.
- `providers`: role definitions, provider capabilities, vendor-level independence and capacity limits.
- `aliases`: identity ownership. One email, SSH alias, remote prefix or account has at most one owner.
- `task-spec`: the bot-to-worker YAML contract: task, profile, repo, role, budget, files in scope, criteria, context pack and rules.
- `worker-report`: the worker-to-bot JSON contract: result, per-criterion evidence, changed files, test counts, risks and NanoBrain use.
- `ledger-line`: one settled-subtask record plus immutable policy/model provenance.
- `judge-log-line`: one Jev observation, including failures.
- `install-manifest`: what `bin/conductor-install` recorded writing into one project. It is a record, not an authority: `uninstall` removes a path only when its current content passes the canonical-content check (what this toolkit would write today); see `docs/install.md`.

Every record carries `schema_version`. Contract readers reject versions they do not implement. `report-check` adds semantic checks that JSON Schema cannot express: every specified criterion appears once and is met; unit criteria show a non-zero red run and a zero green run; reported and actual Git changes stay within scope; no test is removed; and an optional read-only worktree inspection covers committed, staged, unstaged and untracked files for removed assertions, deleted tests or new skip/only markers.

## Model selection

`pick` builds candidates from the requested omp role, its selector chain and configured fallbacks. It then applies, in order:

1. profile provider allowlist and provider role capability;
2. the hard rule that MiniMax serves only `chore`;
3. independence from the required, recognized actual implementer model in `--against` by model vendor, not access provider;
4. non-expired conductor provider blocks;
5. total and per-provider capacity across live Orca workers plus conductor runs (`pick` exits 3 when the total cap is reached, or when no candidate is left and at least one was skipped for its provider's per-provider cap; a capped provider is only skipped while another candidate is selectable);
6. positive quota evidence, ranked by remaining fraction and then sooner reset.

The vendor mapping is deliberately separate from the access provider. Claude models are Anthropic, GPT models are OpenAI (including `devin/gpt-6-2-sol`), Grok is xAI, SWE models are Cognition, and MiniMax is MiniMax. Unknown model families remain isolated under an `unknown:<provider>` vendor until policy adds an explicit mapping.

## Extension points

Provider extension:

- Add a provider and `allowed_roles` in `providers.json`.
- Add model-family-to-vendor data under `vendors` when the built-in families do not cover it.
- Add a quota fixture and selection tests. A new access provider is not an independence boundary by itself.

Harness extension:

- Produce the versioned task spec and worker report at the boundary of any worker harness.
- Keep harness-specific execution outside the core checker. Translate its result to criterion evidence, then pass the common report gate.
- Add integration or visual evidence as contract fields in a new schema version when it becomes mandatory.

Profile extension:

- Run `new-profile` without `--apply`, review the proposed profile, null identity and commands, then apply only with owner intent.
- A new profile remains `needs_owner` with no providers or identity until those values are explicitly assigned.
- Keep its workspace root, Git identity/aliases, NanoBrain workspace and telemetry project separate from every other profile. Customer profiles record references and metrics, not customer content; a failed profile must not block another profile.

Check extension:

- A deterministic check consumes a versioned record and emits structured findings with stable `code` values.
- Checks must be fixture-testable, read-only against external sources, and fail closed when required evidence is unavailable.
- New mandatory checks join `report-check` in a new contract version; advisory checks may ship independently if they cannot change acceptance.

Jev question catalog as data:

- Store stable question IDs, question type, criteria/instructions, permitted decision, confidence threshold and catalog version as data rather than Python branches.
- Catalog changes are evaluated like prompt changes: old and new catalogs run on the same labeled examples, and the judge log records the catalog/question IDs.
- Jev may classify or parse; it never decides acceptance, merge, high risk or provider policy.

TTSR rules:

- Add one Markdown rule under `rules/ttsr/` with a cheap regex condition, narrow scope, typed question and actionable feedback.
- Validate both the regex prefilter and the Jev question with fixtures. A TTSR warning is an early signal, not a substitute for `alias-guard`, `policy-check` or `report-check`.

## Change process

1. Write labeled fixtures for the new policy, selector, question or rule and capture the current result.
2. Run an A/B evaluation on the same cases. Record false accepts, false rejects, latency and cost; deterministic regressions block the change.
3. Commit the contract and implementation together on a feature branch. A schema-breaking or semantic change increments the affected schema version.
4. Canary on one profile only. Keep the other profiles on the previous behavior until the canary has representative successful and rejected cases.
5. Inspect gate output and ledger provenance, then roll out profile by profile. Roll back the code and contract together if the canary regresses.

High-risk changes—identity ownership, provider data boundaries, acceptance semantics, destructive behavior or credential handling—still require owner approval even when an A/B evaluation passes.

## Versioning and provenance

Schema versions are integers. Adding optional descriptive data is backward compatible within a version; adding a required field, changing an enum/exit-code meaning, or changing acceptance semantics requires a new schema version and an explicit migration. Readers support only declared versions and never silently coerce an unknown version.

Every appended ledger line records the policy repository commit, the version parsed from the playbook heading and a SHA-256 hash of canonicalized omp `modelRoles`. Those values make a later decision reproducible even if policy and configuration evolve.

## Scope

The core implemented here stops at contracts and deterministic gates. The ledger and judge log are inputs to later quality analysis (for example first-round review acceptance, send-back rounds, test-weakening catches, and cost and quota by role, model and profile). Dashboards, scheduled prechecks and escaped-defect tracking are not implemented by the current CLIs and would need their own fixtures and gates.
