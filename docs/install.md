# Installing conductor-orca (agent recipe)

Entrypoint for agents: [`AGENTS.md`](../AGENTS.md). Tool: `bin/conductor-install` (stdlib Python, `conductor_orca/install.py`, launcher `conductor_orca/launch.py`). It adds no platform: it installs no package and reuses the existing gates, schemas and JSON outputs. This file is the full recipe; the README has a short pinned version of the clone, install and verify steps ([Install into an existing project](../README.md#install-into-an-existing-project)).

## Trust model

- **Paths and manifests are data, never code.** Installed wrappers are fixed text with no embedded path. Input locations live in `.conductor-orca/config.json` and are read by `launch.py` as JSON. Spaces, quotes, `$(...)` and backticks in a path stay literal. The pre-push hook writer (`install-pre-push`) quotes its values the same way.
- **The project directory is untrusted until proven.** `verify` and `detect` run an installed wrapper only when the manifest is complete, every recorded entry is intact, each wrapper has the hash of the text *this toolkit* generates (a recorded hash alone is attacker-writable), `config.json` is valid and `.conductor-orca/toolkit` resolves to this toolkit. Otherwise they report the failure and execute nothing.
- **The manifest is a record, not an authority.** What the installer may own is derived from this toolkit: the seven wrappers, `config.json`, the `toolkit` link, the four directories `.conductor-orca`, `.conductor-orca/bin`, `.omp`, `.omp/rules`, and one link `.omp/rules/<name>.md` per rule this toolkit ships, whose target must be exactly `<toolkit>/rules/ttsr/<name>.md`. A traversal, a path outside that set or a rule link with another target is refused (exit 2) before anything is deleted. `uninstall` removes a file or link only if its current content is exactly what *this toolkit would write today*: canonical wrapper text, the `toolkit` link to this checkout, a shipped rule link to its exact target, and a `config.json` whose bytes equal the file regenerated from the inputs the manifest recorded, never from the file's own values. Recorded inputs that `launch.load_config` would reject (not absolute path strings) match nothing. An edited `config.json`, even one that keeps the canonical formatting, is kept: `uninstall` exits 4, names it under `kept`; see the `kept` rule under Retry and rollback. Limit: the recorded inputs live in the manifest, so someone who edits both `config.json` and the manifest's `inputs` consistently is indistinguishable from the installer. Unknown rule pathnames (not shipped by this checkout, including rules a later checkout dropped) are kept and make `uninstall` partial (exit 4); a recorded rule link with a different target is refused (exit 2). Hashes in the manifest never authorise removal: a user revision at a reserved path stays, even if the manifest was edited to match it.
- **Directories.** Only `.conductor-orca/` and `.conductor-orca/bin/` can be removed, and only when empty (`rmdir`, never recursive). `.omp/` and `.omp/rules/` are shared with other tools: `uninstall` never removes them, even if this installer created them, and reports them under `kept` (exit 0). Leave them: they belong to other tools, and they are listed under `kept` even when empty. No device/inode or `created` flag is trusted for any decision.
- **Claims are separated from evidence.** See levels below.

## Components and data flow

```
 read-only inputs                          project-local install (the only writes)
 policy dir (owner-owned)  ──┐            <project>/.conductor-orca/
 omp config                  ├─ read as    bin/<gate>      fixed sh wrapper, no paths
 (config.json stores paths)  ┘   data      toolkit         symlink -> <toolkit> (this checkout, never modified)
                                           config.json     {policy_dir, omp_config}, read by launch.py as JSON
 TOOLKIT: policy-check pick alias-guard    manifest.json   schema install-manifest/1 (status, entries, next)
  report-check ledger-append ──► JSON      state/          ledger, judge.log, otel.log (created lazily by gates that write them)
  context-pack jev-ask ──► advisory       <project>/.omp/rules/*.md  symlinks into <toolkit>/rules/ttsr (opt-in)

 ROUTING DEPENDENCIES (external)  `pick` needs conductor.py, `orca` and `omp` at run time; not installed here
 ORCA/OMP ADAPTER (optional)      Orca runs workers; omp resolves `@role` models and loads .omp/rules
 PHOENIX (optional)               docker compose ops/observability; nothing here starts or requires it
```

| Component | Source of truth | Installed by this tool | Needed for |
|---|---|---|---|
| Toolkit | this repo; contracts in `schemas/` | wrappers, link, config, manifest | policy-check, alias-guard, report-check, ledger-append |
| Policy | owner's policy dir | never | policy-check, pick, alias-guard, ledger-append |
| Routing dependencies | `conductor.py` (`$CONDUCTOR`), `orca` (`$ORCA`) and `omp` (`$OMP`) on PATH | never | `pick` (route selection for `implement`, `review`, ...) |
| Orca/omp adapter | Orca app, omp config | only opt-in project rule links | dispatching workers; TTSR early warnings |
| Phoenix | `docs/observability.md` | never | optional trace viewing |

`pick` is not usable from the toolkit alone: it reads conductor status, Orca worker inventory and omp usage (`conductor_orca/picker.py`). Fixtures in `verify` replace all three, so a green `verify` says the gate code works on synthetic data, not that routing works here.

Authority is unchanged: exit codes of `policy-check`, `pick`, `alias-guard`, `report-check` decide; Jev, TTSR and context packs only advise.

## Prerequisites and inputs

| Need | Check | Missing means |
|---|---|---|
| Python >= 3.8 (tested 3.12) with PyYAML | `python3 -c 'import yaml'` | exit 3, nothing written |
| git on PATH; the toolkit is its own `git clone` of the repository | `git -C "$TK" rev-parse --show-toplevel` prints the toolkit path itself | exit 3 (`toolkit ... is not a git checkout`) when there is no Git metadata above it, nothing written |
| Policy dir with `providers.json`, `aliases.json` | `--policy-dir` / `$POLICY_DIR`; the toolkit default is `$HOME` plus `common.POLICY_SUBPATH` | exit 3 |
| omp config with a `modelRoles` object | `--omp-config` / `$OMP_CONFIG` (default `$HOME/.omp/agent/config.yml`) | exit 3 |
| Target: top level of an existing git work tree | you create it (`git init`) | exit 2 |
| For routing only: conductor.py, `orca`, `omp` | `verify --require-routing` lists each | `routing:*` checks fail |

Obtain the toolkit with `git clone https://github.com/hoainho/conductor-orca-toolkit.git` into its own directory, then `git checkout v0.1.0` (the first release). A GitHub source archive (zip or tarball) extracted on its own has no Git metadata, so the installer cannot record the toolkit commit and exits 3; there is no archive-only install. The installer does not detect an archive extracted inside another git work tree: it accepts it and records that outer repository's commit, which says nothing about the toolkit. Never use the toolkit as an archive extracted inside another repository. Nothing needs secrets, accounts or network. Rehearse with `--policy-dir tests/fixtures/policy --omp-config tests/fixtures/omp.yml`.

## Recipe

```sh
# Paths may contain spaces: keep every double quote below.
TK="/path/to/toolkit-checkout"; P="/path/to/project-git-root"
export POLICY_DIR="$TK/tests/fixtures/policy" OMP_CONFIG="$TK/tests/fixtures/omp.yml"   # rehearsal inputs; omit for the real policy
# Each command runs only if the one before it exited 0: a refused or failed step stops the chain, so an installed gate is never run after a failed `verify`.
"$TK/bin/conductor-install" plan    --target "$P" --with-omp-rules &&   # 0; 19 file/link/directory entries plus the manifest; writes nothing, not even bytecode
"$TK/bin/conductor-install" install --target "$P" --with-omp-rules &&   # 0 installed|unchanged, 5 interrupted (see Retry and rollback; do not rely on `recovery`)
"$TK/bin/conductor-install" verify  --target "$P" &&                    # 0 = integrity + fixture smoke; says nothing about routing
"$TK/bin/conductor-install" detect  --probe --target "$P" --require toolkit:usable &&
"$P/.conductor-orca/bin/policy-check" --json                            # installed gate; POLICY_DIR in the environment still wins
```

To remove (separate on purpose; see "The `kept` rule" before deleting anything it reports):

```sh
"$TK/bin/conductor-install" uninstall --target "$P"
```

Synthetic routing task (benign, read-only, no worker started). It needs the real `conductor.py`, `orca` and `omp`:

```sh
"$TK/bin/conductor-install" verify --target "$P" --require-routing --profile personal
# routing.mode "real", exit 0 and routing.ready=true only if all three resolve with no override AND the installed `pick personal implement` selected an allowed route
```

Every dependency is reported with its resolved `path`, whether an environment variable `overridden` it, and whether it is a toolkit `fixture`. If any is a fixture (`tests/fixtures/...`) or an override nobody vouched for, `routing.mode` is `rehearsal`: `verify --require-routing` refuses (`routing:real-dependencies`, exit 1) unless you pass `--rehearsal`, and even then `routing.ready` stays `false` and only `routing.rehearsal_passed` can be `true`. To rehearse without the real services, point `CONDUCTOR`, `ORCA`, `OMP` at `tests/fixtures/bin/fake-*` and add `--rehearsal`. That proves decision logic only. `--trust-override` vouches that an override outside `tests/fixtures` is the real dependency (`routing.mode` `attested-override`); it never applies to a fixture.

Exit codes (JSON on stdout, one object):

| Code | Meaning | Written? |
|---|---|---|
| 0 | ok; `verdict` is `planned`, `installed`, `unchanged`, `uninstalled`, `not_installed`, `pass` | per verb |
| 1 | `verify` failed a check, or a `detect --require` is unmet | no |
| 2 | refused: unsafe target, conflicting or modified file, invalid manifest, path outside the installer namespace | no |
| 3 | missing prerequisite or unreadable input | no |
| 4 | partial `uninstall`: modified entries were kept | partly |
| 5 | `install` interrupted or its manifest write failed; a pending record may remain, from this attempt or an earlier one | maybe; see Retry and rollback |
| 64 | usage error | no |

`verify` checks: `manifest` complete; `entries` each recorded file/link matches its hash/target and none dangles; `entries_canonical` wrappers are the canonical text, toolkit link and config are valid; `toolkit_commit` equals the recorded commit; `fixture:*` run the installed wrappers on bundled synthetic data with temp state. `--live` adds the installed `policy-check` (and `alias-guard` with `--profile`) on the real inputs. `--omp` runs `omp ttsr list` in the target and requires every installed rule to resolve into this toolkit. `--require-routing` adds `routing:*` dependency checks and the installed `pick` task. If integrity fails, no installed file is executed and `fixture:smoke` is reported as not run.

## Owned writes and side effects (complete list)

At `install` (all inside `<project>`; `plan` prints the same list):

1. `.conductor-orca/`, `.conductor-orca/bin/` directories.
2. `.conductor-orca/bin/{policy-check,pick,alias-guard,report-check,context-pack,jev-ask,ledger-append}`: fixed-text `sh` wrappers, mode 0755 (every file and link is first written to a temporary entry created exclusively under an unpredictable name in its destination directory, its mode set on the open descriptor, then atomically renamed into place, so a link planted in `.conductor-orca/bin/` cannot redirect the write or the mode change outside the install), running `python3 -B <install>/toolkit/conductor_orca/launch.py`.
3. `.conductor-orca/toolkit`: symlink to the toolkit checkout.
4. `.conductor-orca/config.json`: `{policy_dir, omp_config}` absolute paths, written last.
5. `.conductor-orca/manifest.json`: written `pending` before the first other file, `complete` last; atomic replace.
6. Only with `--with-omp-rules`: `.omp/`, `.omp/rules/`, six symlinks `.omp/rules/<rule>.md` into `<toolkit>/rules/ttsr/`.

At run time the launcher creates nothing. A gate that really appends creates `state/` (mode 0700, files 0600) itself: `ledger-append` (`state/orca-ledger.jsonl`), `jev-ask` and `context-pack` (`state/judge.log`, `state/otel.log`), and only for files the caller did not redirect with `ORCA_LEDGER`, `JEV_LOG` or `CONDUCTOR_OTEL_LOG`. `--help`, rejected input and `policy-check`, `pick`, `alias-guard`, `report-check` leave no `state/`. Before those three gates run, the launcher refuses (exit 3, nothing run) a `state/` that is a symlink or non-directory and a default state file that is a symlink, FIFO or other non-regular file, or a regular file with more than one hard link (an append would also grow the other name). Residual race: the check and the gate's own open are separate steps, so a path swapped in between them, or hard-linked after the check, is not defended against. The launcher sets `POLICY_DIR`, `ALIASES_JSON`, `OMP_CONFIG`, `ORCA_LEDGER`, `JEV_LOG`, `CONDUCTOR_OTEL_LOG` only when the caller has not (caller values win) and `PYTHONDONTWRITEBYTECODE=1`.

Nothing else. `plan`, `verify` and `detect` never write into the toolkit checkout (no bytecode; the dirty check uses `git --no-optional-locks`, so the index is untouched), the project or HOME. No write to `~/.omp`, `~/.orca`, `~/.conductor`, `~/.ssh`, git config or hooks (`install-pre-push` stays separate and explicit), no PATH edit, no package install, no sudo, no Orca/omp/Docker state change, no provider call, no telemetry enablement, no policy edit (`new-profile --apply` stays owner-approved). `jev-ask` and `context-pack` call Jev/NanoBrain when an agent runs them, and `jev-ask` emits a loopback-only metadata span when a Collector listens (existing toolkit behavior). Add `.conductor-orca/state/` to the project's ignore list if you do not want ledger lines committed; the installer does not edit `.gitignore`.

Read-only probes by `detect --probe` / `verify --omp`: installed gates after an integrity pass, `omp ttsr list`, `orca status`, `orca worktree current`, `orca orchestration worker-list --limit 1`, `orca orchestration worker-show --dispatch <id>`, `docker compose ps -q`, GET `127.0.0.1:6006/healthz` and `/v1/projects`, TCP connect to `127.0.0.1:4318`. `omp` may create its own cache under its home on first use. No launch, stop, release, send or dispatch command is ever issued.

Target refusals (exit 2, before any write): not an existing directory; filesystem root; HOME or an ancestor; inside `~/.ssh .gnupg .aws .omp .orca .claude .codex .conductor .nano-brain .config .local .cache Library` (compared ignoring case, because the default macOS filesystem is case-insensitive); inside `/System /usr /bin /sbin /etc /Library /Applications /opt`; overlaps the toolkit, the policy dir or the omp config; not the top level of a git work tree. Symlinks are resolved first. An existing file at an owned path whose content is not a recorded state refuses the whole install.

## Retry and rollback

- **Identical rerun** returns `unchanged` and writes nothing only for an intact, completed install whose recorded state and toolkit commit and dirty flag are unchanged. After an interrupted final manifest write, or after the toolkit checkout's dirty flag changed, `plan` can still report a manifest write and `install` can rewrite the manifest. Nothing more is promised. Options are additive: rerunning without `--with-omp-rules` keeps installed rules.
- **Interrupted install or update, or a failing `verify`** (exit 5, a crash, or `verify` exit 1): the supported path is `uninstall`, then `install` again. If `uninstall` exits 4 because it kept a file (an edited `config.json`, a modified wrapper, an unknown rule link), follow the `kept` rule below and run `uninstall` again until it exits 0. In-place recovery of an interrupted update is not supported: a repeated `install` after a second interruption, or after an interruption by an older toolkit version, can be refused (exit 2) or leave `uninstall` partial (exit 4). Exit 5 does not tell you whether a pending manifest exists: it is also returned when the manifest write itself fails, and a pending record left by an earlier attempt can remain after the failure. The JSON field `recovery` and the matching text in the module's docstring and top-level `--help` are legacy wording: `manifest is pending; rerun install to finish, or uninstall to roll back` and `nothing was installed; fix the cause and rerun install` can both be false, the second one on a retry while an earlier pending record remains, and `apply; idempotent` holds only for an intact, completed install with unchanged inputs. Do not rely on `recovery`, and do not resume in place; the supported recovery is `uninstall`, then `install` again. `error` still names the cause. While a manifest is `pending`, `verify` reports `fail` and installed gates may be incomplete (by phase on a first install: if the failure came before `config.json` was written there is no config and installed gates refuse with exit 3; if it came on the final `complete` manifest write, `config.json` is already in place, an installed `policy-check` can still pass, and `verify` still fails).
- **Toolkit update or move.** `verify` reports `toolkit_commit` when the checkout's commit differs from the recorded one. Moving or replacing the toolkit checkout, or advancing it to another revision, is supported only as: run `uninstall` from the ORIGINAL checkout, before it is moved or replaced, then `install` again from the new location, with or without `--with-omp-rules`. After the checkout has already moved, with rules enabled `verify` and `uninstall` both exit 2 and print no `kept` list, so there is no automated rollback. The only proven recoveries are: restore the original checkout path, run `uninstall` from it, then `install` from the new location; or reinstall into a fresh target. Removing the dangling `toolkit` link or the rule links by hand does not make the installer usable: `verify`, `uninstall` and `install` still exit 2, because the manifest keeps the old rule targets. Without rules `verify` exits 1 and `uninstall` exits 4; removing the one dangling `.conductor-orca/toolkit` link, then `uninstall` and `install`, works. Nothing more is promised.
- **`uninstall`** removes only recorded paths whose current content is exactly what this toolkit writes (see trust model), then `.conductor-orca/bin/` and `.conductor-orca/` if empty. Modified entries (including an edited `config.json`), unknown rule links, `state/`, user files and the shared `.omp` directories stay; exit 4 lists the modified or unknown entries under `kept` and the manifest keeps only what remains.
- **The `kept` rule.** `kept` is a report, not a deletion list. Read each `kept[].reason`. Back up or remove only the single conflicting file or link the reason names (for example an edited `config.json`). Never delete a directory listed there (`.conductor-orca/`, `.omp/`, `.omp/rules/` are reported when they are shared or not empty), and never delete user files, `state/` or other data. Then rerun `uninstall`, `install` and `verify`.
- **`install` over existing files** applies the same test: an existing reserved wrapper or `config.json` that is not what this toolkit writes (for `config.json`, for the manifest's recorded inputs) is refused with exit 2 and left untouched, whatever digest the manifest carries; back up or remove only that one file, then rerun `install`.
- **Installs made by earlier toolkit versions** (manifests written by pre-release toolkit versions carry directory `identity` fields) are not migrated in place: `uninstall`, then `install` again with the current toolkit. The `identity` fields are ignored and never trusted.
- **Refusal (2) and missing prerequisite (3)** need no cleanup; fix the cause named in `error`.

## Detecting Orca and validating the integration

`bin/conductor-install detect [--probe] [--target P] [--profile p] [--dispatch id] [--require component:level]` prints, per component (`toolkit`, `policy`, `routing`, `orca`, `omp_adapter`, `phoenix`), a `level` and the rows behind it. A level is reached only when every non-informational row at it and below is `ok`; `null` means not attempted and blocks the level; `info` rows are shown but never raise a level.

| Level | Meaning | Evidence |
|---|---|---|
| `available` | binary or file exists | `orca --version`, `omp --version`, `docker`, toolkit commit, policy files, routing dependencies resolvable |
| `configured` | state is set up | manifest complete, entries intact and canonical; `policy-check` verdict pass; `orca status` runtime reachable; omp `modelRoles.implement` set; Phoenix compose containers running |
| `usable` | a read-only call works | fixture smoke on a trusted install; installed `policy-check`; installed `pick <profile> implement` selects a route (routing); `orca worktree current` and `worker-list` return `ok`; `omp ttsr list` loads and finds installed rules; Phoenix `/healthz` 200 and Collector port open |
| `proven` | independent causal evidence | **Orca only:** `worker-show --dispatch <id>` returns a worker whose worktree is this target and whose state is `succeeded` |

Caps, deliberately: `omp_adapter` and `phoenix` never exceed `usable`. A dispatch's `effective.agent == omp` is shown as an informational row only (it does not show omp consulted the installed rules). A Phoenix project name is informational only. `toolkit` and `policy` have no `proven` level; run the real workflow and read its ledger. The `orca` `proven` check is a worker that succeeded in this worktree; it still does not show that this installation caused it. `worktree_registered` is true only when Orca returns this target's worktree; a null worktree fails it. Treat `proven` as "Orca recorded a successful worker here", nothing more.

Rehearsal binaries: `detect` resolves `orca`, `omp` and `conductor.py` exactly as `verify` does (`$ORCA`, `$OMP`, `$CONDUCTOR`, else the default or PATH) and prints `path`, `override` and `fixture` on each row. A toolkit fixture or an unvouched override keeps `routing` below `usable`, stops `detect` from running that `orca` or `omp` at all beyond `--version`, and leaves `orca` at `available`. `omp_adapter` can still show `configured` because that level reads the omp config file's `modelRoles`, not the binary; its `usable` level needs a real, non-fixture `omp`. A fake binary therefore never reads as `usable` for any component. `--trust-override` vouches for an override outside `tests/fixtures`.

Without `--probe`, `detect` runs no external command beyond version checks and, on a trusted install, the fixture smoke. `routing` is `usable` only through `--probe --profile <p>` with all dependencies present; otherwise it stays at most `available`.

Typical gate: `detect --probe --target "$P" --profile personal --dispatch "$ID" --require toolkit:usable --require routing:usable --require orca:proven`; exit 1 lists `requirements_unmet`.

## Known limits

- Installed wrappers read the policy and omp config by the absolute paths stored in `config.json`, and run the toolkit through the `toolkit` link; moving or deleting the toolkit breaks them (they fail visibly) and `verify` reports it; the supported repair is `uninstall` run from the ORIGINAL checkout before it is moved, then `install` from the new location. After the move, an install with rules cannot be rolled back automatically (`verify` and `uninstall` exit 2); see Retry and rollback. A caller `POLICY_DIR` still overrides the stored default.
- `launch.py` runs the gate in-process through `runpy`; a gate that reads its own `argv[0]` would see its toolkit path, not the wrapper.
- `--with-omp-rules` rules are inert until omp's `judge` role resolves to Jev (see the README's [TTSR section](../README.md#rulesttsrmd-omp-ttsr-question-rules)); the installer does not change that role.
- `uninstall`'s ownership test and the wrapper integrity check read the files at check time; there is no lock, so a concurrent writer can race either one (TOCTOU), as can the state-file check described under run-time writes. Run one installer per project at a time. A hard link created after the launcher's check is not detected.
- Integrity covers the files the manifest lists. It does not prove the toolkit checkout itself is unmodified (`toolkit_commit` and the `dirty` flag report that) or that `python3` on PATH is the interpreter you expect.
- The live policy must pass `bin/policy-check` for `policy:configured`. `limits.max_workers_total` and `limits.max_workers_per_provider` accept `0` (no count cap) and positive integers; negative, non-integer or boolean values fail the schema and the picker refuses them instead of coercing them. A missing key is different: the schema and `policy-check` require both keys and fail without them, but the picker alone reads a missing key (or a missing `limits` object) as unlimited, so do not rely on that; always run `policy-check` and keep both keys. A toolkit checkout older than this change refuses `0` (exit 2); update the toolkit, not the policy.
- Ownership of `config.json` rests on the inputs recorded in the manifest, which is project data: a `config.json` and manifest `inputs` edited consistently are indistinguishable from what the installer wrote.
- `install-pre-push` (separate from `conductor-install`, never run by it) writes straight to the hook path it computes and does not use the exclusive-temporary write. A dangling symlink at `<git hooks>/pre-push` is written through even without `--force` (it creates the link's target with mode 0755), and `--force` overwrites through a symlink to a file outside the hooks directory. The write follows any symlink at the hook path and needs write permission on the link's destination (or on its parent directory when the destination is missing); a read-only or unwritable hooks directory is not a safeguard, and both symlink cases still succeeded with the hooks directory mode 0555. Failures only occur once a write is attempted: without `--force`, an existing symlink to an existing file is refused (exit 2) before the destination is opened and the file is unchanged; with `--force` the write is attempted, and it exits 1 (PermissionError) if the destination cannot be opened for writing (a 0444 file stays unchanged). The script then runs `chmod 0755` on the destination, which needs ownership of it: a writable destination the caller does not own (observed with a link to `/dev/null`) is opened successfully and then fails the chmod with exit 1. Inspect `<git hooks>/pre-push` (`ls -l`) before running it, and do not run it where an untrusted party can create entries in the hooks directory. This is a documented limit, not a fix.
- A hard kill (SIGKILL was exercised; power loss was not) between creating an installer temporary file and renaming it can leave an orphan. Identify an orphan **only by its name pattern**: `.tmp-<hex>.tmp` (a wrapper, `config.json` or link, in `.conductor-orca/bin/` or directly in `.conductor-orca/`) or `.manifest-*` (the manifest, in `.conductor-orca/`). It is not necessarily empty, partial or under `bin/`: the orphans observed were a complete canonical wrapper in `bin/`, a complete `config.json` directly in `.conductor-orca/`, and a complete manifest copy in `.conductor-orca/` with no `manifest.json` at all. Never use size or content to decide, and confirm the name is not a user file. Orphans are never cleaned automatically. The manifest may stay `pending` (wrapper or config kill) or be absent (manifest kill). After the kill, `uninstall` exits 0 and removes the manifest, but reports the directories it cannot remove under `kept` because they are not empty; when no manifest was ever written it reports `not_installed` and removes nothing. Safe manual removal: delete only the exact orphan file or files (no wildcard over other names, no recursive delete). If you delete them before `uninstall`, a wrapper or config orphan lets `uninstall` finish cleanly. If `uninstall` already ran, or the manifest was never written, a rerun only reports `not_installed`: then `rmdir` (non-recursive, it refuses a non-empty directory) the directories that still exist, `.conductor-orca/bin` first and then `.conductor-orca`.
- Platforms: the installer lifecycle (plan, install, verify, uninstall) and the unit suite were exercised on macOS with Python 3.12; on Linux arm64, a focused subset of the tests and the installer lifecycle. Windows and other platforms were not tested. The wrappers need a POSIX `sh` and `python3` on PATH.
- The installer's tests use fixtures, mocks and disposable directories. No live Orca, omp, Phoenix, Jev or provider was exercised through the installer, so every `orca`, `omp` and Phoenix level other than `available` rests on the documented probes, not on observed runs. Separate checks of Phoenix ingestion, omp rule discovery and Jev question schemas are recorded in the README and in [`observability.md`](observability.md); the unit suite does not repeat them, and its Docker-only collector probe is skipped unless `O1_DOCKER_TESTS=1`.
