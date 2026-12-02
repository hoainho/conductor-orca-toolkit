# conductor-orca

Command-line gates for AI coding workers started through Orca (the multi-agent workspace). You run them before handing a task to a worker and again when the worker says it is done. Each one answers "may this proceed?" with an exit code you can script against. Models propose work and evidence; exit codes decide.

**Who it helps.** Operators, and the bots they run, who use several AI coding workers across separate profiles (for example personal and company work) and need hard boundaries between them: which Git identity a worktree may use, which model may take a role, and what counts as evidence that a task is done.

**What you can do.**

| Command | Answers | Reads |
|---|---|---|
| `policy-check` | Is my provider, role and identity policy consistent? | policy directory, omp config |
| `pick` | Which model selector may take this role right now? | policy, omp config, and live state from `conductor.py`, `orca` and `omp` |
| `alias-guard` | Does this worktree use only its profile's Git identity? | `aliases.json`, Git |
| `report-check` | Does the worker's report prove every criterion, inside the files in scope? | report JSON, task spec, optionally a Git worktree |

Optional on top of the gates: a provenance-stamped ledger (`ledger-append`), metadata-only spans in a local Phoenix, and advisory Jev and nano-brain helpers. Nothing here merges, pushes or starts a worker for you. The walk-through uses OMP, one agent Orca can start, as its example: `alias-guard` and `report-check` work on Git and JSON whichever agent ran, while `policy-check` and `pick` read OMP's model-role config and quota.

**Setup for live use.** The offline rehearsal needs only Python 3.8+, Git and PyYAML. Live routing also needs components that are not in this repository and that it never installs: your own policy directory, an omp config with `modelRoles`, `conductor.py`, and the Orca and omp CLIs signed in through their own login systems. Jev, nano-brain, and Docker with Phoenix are optional. Details: [Optional components](#optional-components-and-what-each-one-gives-you).

**Next step.** Clone the pinned release:

```sh
git clone https://github.com/hoainho/conductor-orca-toolkit.git &&
cd conductor-orca-toolkit &&
git checkout v0.1.0
```

Then paste the block under [Offline quickstart](#offline-quickstart): a rehearsal on fixtures that takes a few seconds, needs no account and writes only to a temporary directory. To put the gates into a project instead, follow [Install into an existing project](#install-into-an-existing-project) ([`docs/install.md`](docs/install.md) has the full recipe; agents start at [`AGENTS.md`](AGENTS.md)).

## What this repo does, and does not do

| This repo does | This repo does not |
|---|---|
| Validate your policy files (providers, roles, profiles, identity ownership) | Create worktrees, start workers or run models. Orca starts workers; the worker's agent (for example OMP) runs the model |
| Pick a model selector for a role, using policy, vendor independence, blocked providers, worker capacity and quota | Merge, push or open pull requests for you |
| Check that a worktree uses only its profile's Git identity (email, remotes, commit authors) | Store, read or print API keys or logins |
| Check a worker's report against the task spec: evidence per criterion, files in scope, no removed tests | Decide acceptance on its own. A person or bot reads the exit codes and decides |
| Optionally append a provenance-stamped ledger line and export metadata-only spans to a local collector | Run anything on a schedule. Nothing here starts itself, except a Git `pre-push` hook and omp TTSR rules, and only if you install them |

**What each command touches.** The four gates (`policy-check`, `pick`, `alias-guard`, `report-check`) write no files of their own. They read policy, config and Git, and `pick` also runs the external CLIs it queries for live state (`conductor.py status`, `orca orchestration worker-list`, `omp usage`). The other commands do write or call out, so check before running them for real:

| Command | What it touches |
|---|---|
| `bin/ledger-append` | appends one line to the ledger file (`ORCA_LEDGER`), creating its parent directory; reads the policy Git commit |
| `bin/new-profile --apply` | writes a new profile file, rewrites `aliases.json` with a null identity entry, and creates the profile's root directory (without `--apply` it only prints) |
| `bin/install-pre-push` | writes one `pre-push` hook file at the path Git resolves for `hooks/pre-push` (normally the repository's hooks directory). It writes through any symlink at that path, including a dangling one, and `core.hooksPath` redirects it too, so inspect the path first; details in the [`alias-guard` section](#binalias-guard-profile-worktree---pre-push) |
| `bin/jev-ask` | calls `conductor.py judge` (a real Jev call), appends to the judge log, and sends a best-effort metadata span to the loopback collector |
| `bin/context-pack` | queries the local nano-brain over HTTP and asks Jev to score hits, so it also appends to the judge log and sends spans like `jev-ask` |
| `bin/ledger-span` | reads the ledger, sends spans to the loopback collector, and writes a checkpoint file plus a lock file next to it |
| any span sender | a failed send appends a line to the telemetry log under `~/.conductor/` |

This table is a summary; each command's section in the [tool reference](#tool-reference) has the details. The installer, `bin/conductor-install`, is not in this table: its complete list of writes is in [`docs/install.md`](docs/install.md#owned-writes-and-side-effects-complete-list). The offline quickstart and the replayable steps in the worked example run only the gates against fixtures, with all writes confined to a temporary directory. The commands in the table, and `pick` against live state, act on your real files and services.

**Where to go next.** Read [the architecture picture](#architecture) and then the [worked example](#worked-example-from-request-to-accepted-change). Before real use, read [Real use: credentials stay in your login system](#real-use-credentials-stay-in-your-login-system) and [Best practices](#best-practices). For the data contracts, see [`docs/architecture.md`](docs/architecture.md) and [`schemas/`](schemas/).

## Get the toolkit

Clone as shown at the top of this page; `git checkout v0.1.0` pins the first release tag, and Git reports a detached HEAD, which is expected. Confirm the pin:

```sh
git describe --tags --exact-match   # prints v0.1.0 when the checkout is on the release
```

| Need | Used for | Check |
|---|---|---|
| Python 3.8 or newer | every command (the installer refuses older versions) | `python3 --version` |
| PyYAML | reading the omp config and task specs | `python3 -c 'import yaml'`; if it fails, `pip install pyyaml` (the toolkit installs no package itself) |
| Git | the installer, `alias-guard`, `report-check --worktree`, `ledger-append`, the quickstart | `git --version`; the quickstart blocks need Git 2.32 or newer (see [Offline quickstart](#offline-quickstart)) |
| bash, zsh or dash | pasting the quickstart blocks | any one of them |

**Use a clone, never an archive.** A GitHub source archive (zip or tarball) extracted on its own has no Git metadata, so the installer exits 3 before writing anything and the quickstart's last step (`ledger-append`, which reads a commit from Git) fails. An archive extracted inside another Git work tree is not detected: the installer accepts it and records that outer repository's commit, which says nothing about the toolkit.

No account, key or network is needed to rehearse. Orca, omp, `conductor.py`, nano-brain, Jev and Docker with Phoenix are optional and are not needed for the offline quickstart.

## Offline quickstart

**This is a rehearsal, not an installation.** It writes no wrappers, links or hooks and does not touch your policy. To install, follow [Install into an existing project](#install-into-an-existing-project). It needs a clone of the toolkit ([Get the toolkit](#get-the-toolkit)): the last step below (`ledger-append`) reads a commit from Git, so the block fails (exit 1) when there is no Git repository above the toolkit directory.

**Run from:** the root of your clone of this repository.

**Prerequisites:** Python 3.8 or newer and Git 2.32 or newer (tested with Python 3.8.20 and 3.12, Git 2.39; Git 2.30.2 fails the examples at the first commit because it ignores `GIT_CONFIG_GLOBAL`), PyYAML (`pip install pyyaml`), a clone of the toolkit, and bash, zsh or dash. No account, key, network, Orca, omp or Docker is needed.

**Input:** only the files under [`tests/fixtures/`](tests/fixtures/). The "tools" it talks to are the stand-ins `tests/fixtures/bin/fake-conductor`, `fake-orca` and `fake-omp`, which print fixed JSON. No model is called and no worker is dispatched.

**Safety:** the block runs in a subshell, so pasting it into an open terminal leaves no variables behind and a failure does not close your terminal. It uses a temporary Git config and temporary directory (deleted on exit); it does not touch your real policy, Git config or home directory.

`expect_exit N "label" command...` runs a command and requires exactly exit code `N`. Successes must exit 0. Deliberate refusals must exit exactly 2, so a refusal that unexpectedly succeeds is also a failure. Any mismatch prints the command output and ends the whole block with exit 1.

```sh
(
set -eu
S="$(mktemp -d)"
trap 'rm -rf "$S"' EXIT
expect_exit() {
  want=$1; label=$2; shift 2; rc=0
  "$@" >"$S/out" 2>&1 || rc=$?
  if [ "$rc" -ne "$want" ]; then
    echo "FAIL: $label: exit $rc, expected $want" >&2
    sed 's/^/    /' "$S/out" >&2
    exit 1
  fi
  echo "ok   exit $rc  $label"
}

F="$PWD/tests/fixtures"
export POLICY_DIR="$F/policy" OMP_CONFIG="$F/omp.yml" ALIASES_JSON="$F/policy/aliases.json"
export CONDUCTOR="$F/bin/fake-conductor" ORCA="$F/bin/fake-orca" OMP="$F/bin/fake-omp"

expect_exit 0 "policy is valid" bin/policy-check --json
expect_exit 0 "implementer selected" bin/pick personal implement
expect_exit 0 "reviewer selected, different vendor" bin/pick personal review --against anthropic/claude-sonnet-5-5
expect_exit 2 "review refused without --against" bin/pick personal review
expect_exit 0 "worker report accepted" bin/report-check "$F/worker-report.json" "$F/task-spec.yaml"

printf '[user]\n\tname = demo\n\temail = demo@example.invalid\n' > "$S/gitconfig"
export GIT_CONFIG_GLOBAL="$S/gitconfig" GIT_CONFIG_NOSYSTEM=1
R="$S/repo"
git init -q -b main "$R"
git -C "$R" remote add origin https://github.com/acme/demo.git
git -C "$R" commit -q --allow-empty -m init
expect_exit 0 "identity matches profile" bin/alias-guard personal "$R"
git -C "$R" remote set-url origin https://github.com/other/demo.git
expect_exit 2 "foreign remote refused" bin/alias-guard personal "$R"

export ORCA_LEDGER="$S/ledger.jsonl"
expect_exit 0 "ledger line appended (temp file)" bin/ledger-append "$F/ledger-record.json"
echo "PASS: every check behaved as expected"
)
```

**Expected result:** eight `ok` lines, then `PASS: every check behaved as expected`, and exit code 0 for the whole block (check with `echo $?` right after pasting). The two refusals print nothing themselves; they are counted as successes because they exited 2. A broken step prints `FAIL: <label>: exit X, expected Y` plus the command output on stderr and the block exits 1.

```text
ok   exit 0  policy is valid
ok   exit 0  implementer selected
ok   exit 0  reviewer selected, different vendor
ok   exit 2  review refused without --against
ok   exit 0  worker report accepted
ok   exit 0  identity matches profile
ok   exit 2  foreign remote refused
ok   exit 0  ledger line appended (temp file)
PASS: every check behaved as expected
```

The full unit-test suite (195 tests: 194 pass and one Docker-only test is skipped unless `O1_DOCKER_TESTS=1`; about a minute on an Apple-silicon Mac with Python 3.12; Git is real but runs in scratch repositories, everything else is faked):

```sh
python3 -I -m unittest discover -s tests -t .
```

### When something is missing

| Symptom | Cause | What to do |
|---|---|---|
| `policy-check` prints `"verdict": "error"` and exits 3 (`cannot load policy directory`); `pick` exits 2 with the same message | `POLICY_DIR` points nowhere or lacks `providers.json` / `aliases.json` | Point `POLICY_DIR` at a complete policy directory. To try things out, use `tests/fixtures/policy` |
| `pick`: `omp modelRoles has no selector for role X` (exit 2); `policy-check`: `role_unmapped` | The omp config has no route for that role | Add `modelRoles.<role>` to the omp config (`OMP_CONFIG`) and re-run `policy-check` |
| `pick`: `omp usage failed` or `conductor status failed` (exit 2) | No quota or identity data: omp or `conductor.py` is not installed, not signed in, or failing | Sign in inside that tool itself (never paste a key here). To stay offline, point `OMP`, `CONDUCTOR`, `ORCA` at the `fake-*` stand-ins as above |
| `pick`: `unknown profile` (exit 2) | No `profiles/<name>.json` | `bin/new-profile <name> --bot NAME --root DIR` (dry run by default), then have the policy owner assign providers and identity |
| `pick` exits 3 | The total worker cap is reached, or no selector is left and at least one candidate was skipped because its provider is at the per-provider cap (`limits`; the other candidates may have been refused for other reasons, such as a block or exhausted quota). One provider at its cap is only skipped while another candidate is selectable: `pick` selects that one and exits 0 | Wait for a worker to finish, or raise `limits` in policy |
| `ledger-append` exits 2 with `cannot resolve policy git commit` or `playbook heading has no version` | The policy directory is not inside a Git repository, or its `playbook.md` has no version such as `(v1)` on the first line | Use a policy directory under Git with a versioned `playbook.md`; the fixtures work when the toolkit is a clone |
| `pick`: `no allowed selector` (exit 2) | Every candidate is outside the profile, blocked, quota-exhausted or the same vendor as `--against` | Read the per-candidate reasons in the message and fix the cause in policy or conductor state |
| `alias-guard`: `cannot determine default branch` (exit 3) | The scratch repo has no `main` branch or commit | Create the first commit on `main`, as the block does |
| `alias-guard` exits 2 | Remote or email does not belong to the profile | Fix the remote or email named in the message (it also names the profile that owns a foreign alias). Do not change Git config to get around it |
| Python reports PyYAML is required | PyYAML is not installed | `pip install pyyaml` |

## Install into an existing project

`bin/conductor-install` puts fixed-text wrappers for seven gates into `<project>/.conductor-orca/`, so the project can call them without knowing where the toolkit lives. Everything it writes is inside that directory (and, only with `--with-omp-rules`, `<project>/.omp/rules/`). It writes nothing to HOME, global omp or Git config, hooks or PATH, and needs no account or network. The complete list of writes, the trust model and the refusals are in [`docs/install.md`](docs/install.md#owned-writes-and-side-effects-complete-list).

**You need:** the pinned clone from [Get the toolkit](#get-the-toolkit); a project that is the top level of an existing Git work tree (not your home directory, not inside the toolkit); a policy directory (`providers.json`, `aliases.json`) and an omp config with a `modelRoles` object. To try the installer first, use the fixtures below: they are stand-ins for a rehearsal, not a policy for real work.

**Run from** the toolkit clone. Keep every double quote: paths may contain spaces. The block runs in a subshell, so it leaves nothing behind in your terminal. If `plan`, `install` or `verify` fails, it stops at that command, prints the exit code, and the installed gate on the last line never runs.

```sh
(
TK="$PWD"                                  # the toolkit clone
P="/path/to/your/project"                  # top level of an existing Git work tree
# Rehearsal inputs. For real use, point both at your own policy directory and omp config.
export POLICY_DIR="$TK/tests/fixtures/policy" OMP_CONFIG="$TK/tests/fixtures/omp.yml"

"$TK/bin/conductor-install" plan    --target "$P" &&   # dry run: lists every write, changes nothing
"$TK/bin/conductor-install" install --target "$P" &&   # exit 0, "verdict": "installed"
"$TK/bin/conductor-install" verify  --target "$P" &&   # exit 0, "verdict": "pass"
"$P/.conductor-orca/bin/policy-check" --json ||        # the installed gate: exit 0, "verdict": "pass"
{ rc=$?; echo "STOPPED (exit $rc): the last command above failed, and nothing after it ran. See docs/install.md#retry-and-rollback" >&2; exit "$rc"; }
)
```

**Success** is the exit code and the `verdict` in the JSON each command prints on stdout. A second `install` with the same inputs on an intact install reports `"verdict": "unchanged"` and writes nothing. Exit codes 2 (refused), 3 (missing prerequisite), 4 (partial uninstall) and 5 (interrupted install) are listed in [`docs/install.md`](docs/install.md#recipe).

**What `verify` proves, and what it does not.** It checks that every installed file is intact and runs the installed gates on bundled fixture data. That is not evidence that routing works: `pick` also needs a real `conductor.py`, `orca` and `omp`, and a plain `verify` reports `routing.ready: false`. Check those with `verify --target "$P" --require-routing --profile <profile>`, and read `routing.mode` and `routing.ready` in the result: only `real` (or `attested-override`) with `ready: true` means routing is usable here, and `rehearsal` means a fixture or an unvouched override was used. `conductor-install detect --probe` reports a level per component, from `available` to `usable`; only Orca can reach `proven` ([levels](docs/install.md#detecting-orca-and-validating-the-integration)).

**State files.** Installed gates that append (`ledger-append`, `jev-ask`, `context-pack`) write under `<project>/.conductor-orca/state/`, created on the first real write. Add it to your ignore list if you do not want ledger lines committed. `ledger-span` has no wrapper; pass an installed ledger to it with `--ledger "$P/.conductor-orca/state/orca-ledger.jsonl"`.

**Options and later changes.** `--with-omp-rules` also links the six omp TTSR rules into `<project>/.omp/rules/`; they stay inert until omp's `judge` role resolves to Jev ([`rules/ttsr/*.md`](#rulesttsrmd-omp-ttsr-question-rules)). To switch from the fixtures to your own policy, `uninstall` and `install` again with the real inputs. If an install is interrupted or `verify` fails, run `uninstall`, then `install`. To move or replace the toolkit clone, run `uninstall` from the original location first ([retry and rollback](docs/install.md#retry-and-rollback)).

```sh
(
TK="$PWD"                                  # the toolkit clone, as above
P="/path/to/your/project"                  # the same project as above
"$TK/bin/conductor-install" uninstall --target "$P" ||   # removes only what the installer wrote; your files, state/ and the shared .omp/ directories stay
{ rc=$?; echo "STOPPED (exit $rc): uninstall did not finish; read kept[].reason in the output above, see docs/install.md#retry-and-rollback" >&2; exit "$rc"; }
)
```

## Optional components and what each one gives you

These components are not part of this repository's code. The toolkit neither installs nor starts them (it only ships the compose file for the optional Phoenix stack) and never reads a key from any of them.

| Component | Comes from | Used by | Without it |
|---|---|---|---|
| Policy directory: `providers.json`, `aliases.json`, optional `profiles/<name>.json`, `playbook.md` | you (`POLICY_DIR`; fixtures in `tests/fixtures/policy`) | `policy-check`, `pick`, `alias-guard`, the installer; `ledger-append` also needs the directory to be inside a Git repository and a `playbook.md` whose first line carries a version such as `(v1)` | no live use; rehearse with the fixtures |
| omp config with `modelRoles` | you (`OMP_CONFIG`) | `policy-check`, `pick`, `ledger-append`, the installer | `pick` and `policy-check` refuse a role with no route |
| `conductor.py` | a separate program, not included; `CONDUCTOR` points at it. Interface: `status --json` and `judge` | `pick` (blocks and running work), `jev-ask`, `context-pack` | `pick` exits 2 (`conductor status failed`) |
| Orca CLI | the Orca app | `pick` (running workers); you, to start workers | `pick` exits 2 |
| omp | the OMP agent | `pick` (`omp usage --json`); model roles; TTSR rules | `pick` exits 2 |
| Jev | a hosted judge model reached through `conductor.py judge` | `jev-ask`, `context-pack` scoring, TTSR rule questions | none of the gates changes; the answers are advice |
| nano-brain | a local HTTP memory service (default `http://localhost:3101/api/v1`) | `context-pack` | the pack says the workspace is unavailable and exits 0 |
| Docker, OpenTelemetry Collector, Phoenix | `ops/observability/` (two pinned images, pulled on first start) | viewing spans sent by `ledger-span` and `jev-ask` | nothing else changes; a failed send is logged and never fails a tool |

**Terms.** A *profile* is one boundary (for example `personal`) with its own allowed providers, Git identity and workspace root. A *role* (`implement`, `review`, `verify`, `chore` in the fixtures) is a kind of work that omp's `modelRoles` map to a model *selector* such as `provider/model:effort`. The *playbook* is your own `playbook.md` in the policy directory; the toolkit uses only its first-line version, to stamp ledger lines. The *ledger* is a local JSON-lines file of task outcomes. *TTSR rules* are omp rules that warn a worker early; they advise and never gate.

**What the offline fixtures are.** [`tests/fixtures/`](tests/fixtures/) holds a sample policy, omp config, task spec, worker report and ledger record, plus three stand-in programs, `fake-conductor`, `fake-orca` and `fake-omp`, that print fixed JSON whatever arguments they get (no running workers, one fixed quota report). They show that the gates make the documented decision on synthetic data. They say nothing about your live quota, policy or workers, and a result obtained with them is a rehearsal: label it so (the installer does, as `routing.mode: rehearsal`).

**What you can observe, and what it does not mean.**

| Signal | Where | Means | Does not mean |
|---|---|---|---|
| Exit code and JSON verdict | every gate | the gate allowed or refused (0 pass, 2 refused, 3 missing input or capacity; see each command) | acceptance: a person or bot decides |
| `verify` pass | installer | installed files are intact and the gates run on fixture data | routing works |
| `detect` level | installer | `available` < `configured` < `usable` < `proven` per component; `omp_adapter` and `phoenix` stop at `usable`; a fake `orca`, `omp` or `conductor.py` never reads as `usable` | `proven` is only "Orca recorded a succeeded worker in this worktree" |
| Ledger line | `ledger-append` | the outcome as the conductor recorded it, stamped with policy commit, playbook version and model-role hash | the change is good |
| Phoenix span | `ledger-span` | one span per ledger record, metadata only, in project `conductor-<profile>` | delivery: read `exported`; an absent attribute is not zero |

**Platforms and evidence.** Exercised on macOS (the full unit suite and the installer lifecycle) and on Linux arm64 (a focused subset of the tests and the installer lifecycle). Not tested: Windows and other platforms; the wrappers need a POSIX `sh` and `python3` on PATH. The installer's tests use fixtures, mocks and disposable directories; no live Orca, omp, Phoenix, Jev or provider was exercised through it. Checks the author ran against live tools (Phoenix ingestion, omp rule discovery, Jev question schemas) are described in the [tool reference](#tool-reference) and in [`docs/observability.md`](docs/observability.md); the test suite does not repeat them, and the Docker-only collector probe is skipped by default. No CI results are published with this release; run the suite yourself.

## Architecture

```mermaid
flowchart TB
  who(["Operator or bot<br/>types each command"])
  pol[("Policy + omp config<br/>files the gates read")]
  rt[("Runtime, queried live:<br/>conductor.py, orca, omp usage")]
  A["1 alias-guard"]
  B["2 policy-check"]
  C["3 pick"]
  W["4 Worker<br/>started by Orca<br/>(example agent: OMP),<br/>outside this repo"]
  D["5 report-check"]
  E["6 pick review<br/>--against"]
  L["Optional: ledger-append,<br/>ledger-span by hand,<br/>Collector + Phoenix"]

  who --> A --> B --> C -.-> W -.-> D --> E
  pol --> A
  pol --> B
  pol --> C
  rt --> C
  who -.-> L
```

How to read it: one narrow column so it fits small screens. Numbers 1-6 are the **recommended order**, not an order the code enforces. Solid arrows mean "reads data" or "next command"; dotted arrows mean a manual or optional step. If your viewer cannot render Mermaid, here is the same picture in words:

- **A person or bot types every `bin/*` command.** Nothing runs them in the background. The only exceptions are a Git `pre-push` hook (written by `bin/install-pre-push`) and omp TTSR rules, and only if you installed them.
- **Policy is files; runtime is live state.** `policy-check` and `pick` read the policy directory and the omp config (`modelRoles`, fallbacks). `alias-guard` reads `aliases.json` and Git. `pick` additionally asks three live sources: `conductor.py status --json` (a separate conductor repository), `orca orchestration worker-list` and `omp usage --json`.
- **Starting the worker is outside this repo.** No command here creates a worker. The operator reads the `pick` result and starts the worker through Orca (this README's example agent is OMP). The worker returns a report JSON plus Git changes, which `report-check` checks.
- **Review:** `pick <profile> review --against <model that implemented>` selects a model from a different vendor.
- **Optional parts:** `ledger-append` appends one JSON line to a local ledger file. `ledger-span` (manual, no schedule) reads the ledger and sends metadata-only spans to a loopback Collector; the Collector and Phoenix run in Docker on your machine ([`docs/observability.md`](docs/observability.md)). Everything else works without them.
- **Advisory, not in the picture:** `jev-ask` and `context-pack` call Jev through `conductor.py judge` and (for `context-pack`) a local nano-brain. Their output is a hint. The deciding gates are the exit codes of `policy-check`, `alias-guard` and `report-check`.

### Local setup versus this repository

| | Local setup (your machine) | This repository (your clone) |
|---|---|---|
| What | your real policy, omp config, `conductor.py`, Orca, ledger, Docker | `bin/`, `conductor_orca/`, `schemas/`, `tests/`, docs |
| In the clone? | No | Yes |
| Use it for | real runs ([Real use](#real-use-credentials-stay-in-your-login-system)) | offline trials with fixtures ([Offline quickstart](#offline-quickstart)) |

### Limits and external dependencies

| Topic | Behaviour |
|---|---|
| `limits.max_workers_total`, `limits.max_workers_per_provider` | `0` means no count cap for that limit (it does not mean "no workers"), a positive integer is a cap, and a negative, non-integer or boolean value is refused (`pick` and `policy-check` both exit 2). `pick` exits 3 when the total cap is reached, or when no selector is left and at least one candidate was skipped for its provider's per-provider cap; a single provider at its own cap is skipped while another candidate is selectable (exit 0). The providers schema accepts `0` and requires both keys |
| External programs | `conductor.py`, Orca, omp, Jev and nano-brain are not included in this repository; which command needs which is in [Optional components](#optional-components-and-what-each-one-gives-you). Set `CONDUCTOR` to an implementation of the `conductor.py` interface (`status --json` for `pick`, `judge` for `bin/jev-ask`). Offline trials use the stand-ins in `tests/fixtures/bin/` |

## Worked example: from request to accepted change

An illustrative request, matching the task spec in the fixtures: *"Add a new gate module to `conductor-orca` with a unit test that is shown failing first and then passing."* Every output below was produced from the fixtures in [`tests/fixtures/`](tests/fixtures/), so the repo-runnable steps can be replayed offline. Step 4 needs Orca and omp installed and signed in; it is marked **external**. Steps marked *repo-runnable* use only this clone.

For each step: **Who acts**, **Input**, **You see**.

### 0. Write the task brief and acceptance criteria

- **Who acts:** operator or bot.
- **Input:** the request, plus the files that may change.
- **You see:** a task spec in the toolkit's contract format. Below is the complete fixture [`tests/fixtures/task-spec.yaml`](tests/fixtures/task-spec.yaml); the contract is [`schemas/task-spec.schema.json`](schemas/task-spec.schema.json), which requires every field shown (`schema_version`, `task`, `profile`, `repo`, `role`, `budget`, `files_in_scope`, `criteria`, `context_pack`, `rules`):

```yaml
schema_version: 1
task: add the fixture gate
profile: personal
repo: conductor-orca
role: implement
budget:
  max_cost_usd: 2
  max_time: 30m
files_in_scope:
  - conductor_orca/example.py
  - tests/test_example.py
criteria:
  - id: C1
    text: unit behavior is proved red then green
    level: unit
    test: python3 -m unittest tests.test_example
context_pack: fixture
rules:
  - test first
```

  The criteria are what the worker must prove and what `report-check` checks later; `files_in_scope` is the fence. The `report-check` runs in this README validate this file against the schema every time.

- **Two different consumers.** The YAML above is the *toolkit's* contract: only `report-check` reads it as structured data. What you hand to Orca is separate: `orca orchestration worker-start` takes the worker's instructions as `--spec <text>` or `--spec-file <path>` (see its `--help`), and nothing in this repo makes Orca validate or parse that text. Giving the worker this same file is one convenient choice; a plain-language brief also works, provided the worker's report uses the same criterion ids.

### 1. Profile and Git identity (repo-runnable)

- **Who acts:** operator or bot, running `bin/alias-guard personal <worktree>`.
- **Input:** the profile name, the worktree to be used, and `aliases.json` in the policy directory. The profile owns its email(s), SSH aliases and remote prefixes; a new profile starts with null identity and refuses everything until the owner fills it in (`bin/new-profile` is a dry run unless you pass `--apply`).
- **You see:** exit 0 and `"verdict": "pass"` when remotes, effective email and branch authors all belong to the profile. A refusal is exit 2 with the reason:

  ```text
  "verdict": "refused"
  "reason": "remote origin is not under any remote_prefixes or ssh_aliases of personal"
  ```

  A refusal is a stop, not a warning: fix the remote or email, never the Git config.

### 2. Validate policy (repo-runnable)

- **Who acts:** operator or bot, running `bin/policy-check`.
- **Input:** the policy directory (`POLICY_DIR`) and the omp config (`OMP_CONFIG`).
- **You see:** exit 0 and `"verdict": "pass"`. Failures are exit 2 with stable codes such as `role_unmapped` (omp has no route for a role the profile needs). An unreadable policy directory is exit 3. Do not dispatch while this fails.

### 3. Select the implementer (repo-runnable with fixtures)

- **Who acts:** operator or bot, running `bin/pick personal implement`.
- **Input:** the profile, the role, policy, the omp `modelRoles` and fallbacks, and three live reads: conductor status, Orca workers and omp quota.
- **You see:** a selector and the reasons:

  ```text
  anthropic/claude-sonnet-5-5:high
  - role implement resolved from omp modelRoles and fallbacks
  - selected anthropic with remaining=0.800 reset=2000.0; running=0/4, provider=0/2
  ```

  The primary route in the fixture is another provider, but `pick` also weighs fallbacks and quota and chose the candidate with the most quota left. Refusals: exit 2 when no candidate is allowed (for example every provider is blocked), exit 3 when the total worker cap is reached (`pick: worker capacity reached: 4/4 total`) or when no selector is left and at least one candidate was skipped for its provider's per-provider cap (`pick: every policy-eligible provider is at per-provider capacity`; the other candidates may have been refused for other reasons, such as a block or exhausted quota). A single provider at its own cap is skipped, not a refusal, while another candidate is selectable. Neither refusal is a selector, so do not dispatch.

### 4. Start the worker (**external**: Orca, with OMP as the example agent)

- **Who acts:** operator or bot calls the Orca CLI. **Orca** creates or reuses worktrees, starts the worker and records the dispatch; this repo does none of that. Orca supports several agents (`orca agent installed` lists the ones on your host). This walk-through uses OMP, one supported example, which accepts model roles and selectors in `--model`. Not every Orca worker has a terminal; follow one with `orca orchestration worker-read --dispatch <id>` (see its `--help`).
- **Input:** the task spec file, one existing worktree that this single writer will own, and the selector from step 3. Pass `pick`'s concrete selector rather than a bare role such as `@implement`: a role lets OMP resolve the model itself and skips `pick`'s quota, blocked-route and capacity checks.
- **Also record the base.** Before the worker changes anything, the worktree must be clean and sitting on the commit you intend to start from (for example the tip of your main branch). That commit is `BASE_SHA`, the pre-change comparison point step 5 needs.
- **Template, illustrative only.** The block below is valid shell, but it is not pasteable as-is: with real values it **starts a real worker**, so never run it to test this README. It stops at the first unset variable. The `orca orchestration worker-start` options come from that command's `--help`.

  ```sh
  (
  set -eu
  : "${PROFILE:?export PROFILE first (your profile name)}"
  : "${TASK_SPEC:?export TASK_SPEC first (path to the task spec file)}"
  : "${WORKTREE_PATH:?export WORKTREE_PATH first (the existing worktree this writer owns)}"
  [ -z "$(git -C "$WORKTREE_PATH" status --porcelain)" ] || { echo "worktree is not clean" >&2; exit 1; }
  BASE_SHA="$(git -C "$WORKTREE_PATH" rev-parse HEAD)"
  echo "BASE_SHA=$BASE_SHA   (save this for step 5)"
  PICKED="$(bin/pick "$PROFILE" implement)"
  SELECTOR="$(printf '%s\n' "$PICKED" | sed -n 1p)"
  orca orchestration worker-start \
    --spec-file "$TASK_SPEC" \
    --worktree "path:$WORKTREE_PATH" \
    --agent omp \
    --model "$SELECTOR"
  )
  ```

- **You see:** the worktree check and `BASE_SHA` print first, then Orca's start receipt. Keep one writer per worktree. Optional omp TTSR rules in `rules/ttsr/` give an OMP worker early warnings; they are advisory.

### 5. Hand-off: tests, report, review (repo-runnable)

- **What changes hands:** the worker returns a report JSON ([`tests/fixtures/worker-report.json`](tests/fixtures/worker-report.json)) and commits in its worktree. Two different commits matter:
  - `BASE_SHA`: the **pre-change** commit recorded in step 4.
  - `HEAD_SHA`: the worker's final commit, the one a reviewer will read.
- **How `report-check` uses them:** `bin/report-check report.json task-spec.yaml --worktree "$WORKTREE_PATH" --base "$BASE_SHA"` compares the **current worktree** (committed, staged, unstaged and untracked changes) against `--base`. It does not take `HEAD_SHA`, so first confirm the worktree is clean and at the commit you will hand over: `git -C "$WORKTREE_PATH" status --porcelain` prints nothing and `git -C "$WORKTREE_PATH" rev-parse HEAD` equals `HEAD_SHA`. Never pass `HEAD_SHA` as `--base` to get a pass: the worktree is then compared with itself and the check proves nothing. Measured on a scratch repository: a worker commit that touched an out-of-scope file was refused (exit 2, `file_out_of_scope`) with the true `BASE_SHA` and passed (exit 0) when `HEAD_SHA` was passed as `--base`.
- **You see:** exit 0 and `"verdict": "pass"` when each criterion has failing-then-passing evidence, changes stay in scope and no test was weakened. Otherwise exit 2 with codes, for example:

  ```text
  "code": "file_out_of_scope"   changed file README.md is outside files_in_scope
  "code": "red_not_failing"     unit criterion C1 lacks non-zero red evidence
  ```

**Try it offline.** This block builds a scratch repository with a distinct base commit and worker commit, runs `report-check` with `BASE_SHA` (never `HEAD_SHA`) against the fixture spec and report, then adds a commit that touches `README.md`, which is outside `files_in_scope`, and requires a refusal (exit 2 with `file_out_of_scope`). Same conventions as the quickstart: subshell, temporary files only, any unexpected exit ends the block with exit 1.

```sh
(
set -eu
S="$(mktemp -d)"
trap 'rm -rf "$S"' EXIT
expect_exit() {
  want=$1; label=$2; shift 2; rc=0
  "$@" >"$S/out" 2>&1 || rc=$?
  if [ "$rc" -ne "$want" ]; then
    echo "FAIL: $label: exit $rc, expected $want" >&2
    sed 's/^/    /' "$S/out" >&2
    exit 1
  fi
  echo "ok   exit $rc  $label"
}

F="$PWD/tests/fixtures"
printf '[user]\n\tname = demo\n\temail = demo@example.invalid\n' > "$S/gitconfig"
export GIT_CONFIG_GLOBAL="$S/gitconfig" GIT_CONFIG_NOSYSTEM=1
W="$S/worktree"
git init -q -b main "$W"
printf 'demo\n' > "$W/README.md"
git -C "$W" add README.md
git -C "$W" commit -q -m "base: before the worker starts"
BASE_SHA="$(git -C "$W" rev-parse HEAD)"

mkdir "$W/conductor_orca" "$W/tests"
printf 'VALUE = 1\n' > "$W/conductor_orca/example.py"
printf 'import unittest\n\nclass T(unittest.TestCase):\n    def test_value(self):\n        self.assertEqual(1, 1)\n' > "$W/tests/test_example.py"
git -C "$W" add conductor_orca tests
git -C "$W" commit -q -m "worker: add the gate and its test"
HEAD_SHA="$(git -C "$W" rev-parse HEAD)"
[ "$BASE_SHA" != "$HEAD_SHA" ] || { echo "FAIL: base and head are the same commit" >&2; exit 1; }
[ -z "$(git -C "$W" status --porcelain)" ] || { echo "FAIL: worktree is not clean" >&2; exit 1; }
[ "$(git -C "$W" rev-parse HEAD)" = "$HEAD_SHA" ] || { echo "FAIL: worktree is not at HEAD_SHA" >&2; exit 1; }

expect_exit 0 "in-scope change accepted" bin/report-check "$F/worker-report.json" "$F/task-spec.yaml" --worktree "$W" --base "$BASE_SHA"

printf 'extra\n' >> "$W/README.md"
git -C "$W" commit -q -am "worker: also touched README"
expect_exit 2 "out-of-scope change refused" bin/report-check "$F/worker-report.json" "$F/task-spec.yaml" --worktree "$W" --base "$BASE_SHA"
grep -q '"code": "file_out_of_scope"' "$S/out" || { echo "FAIL: refusal lacks file_out_of_scope" >&2; exit 1; }
echo "PASS: in-scope change accepted, out-of-scope change refused"
)
```

Expected: two `ok` lines, then `PASS: in-scope change accepted, out-of-scope change refused`, and exit 0 for the block.

```text
ok   exit 0  in-scope change accepted
ok   exit 2  out-of-scope change refused
PASS: in-scope change accepted, out-of-scope change refused
```

### 6. Fix and review, versus acceptance

- **Fix loop:** a failing `report-check` goes back to the **same** worker in the **same** worktree with the exact error codes. The worker adds a new commit and a new report; you re-run `report-check` with the **same** `BASE_SHA`, on a clean worktree at the new `HEAD_SHA`. Do not hand the fix to a second writer on that worktree.
- **Independent review (repo-runnable):** `bin/pick personal review --against anthropic/claude-sonnet-5-5` (the model that actually implemented) returns a model of a different vendor:

  ```text
  openai-codex/gpt-6-astra:high
  - model vendor openai is independent from anthropic
  ```

  Without `--against`, or with an unrecognised model, `pick` refuses with exit 2. The reviewer gets the exact `HEAD_SHA` that passed `report-check` (and the `BASE_SHA` to diff against) and judges the diff against the criteria.
- **Acceptance is a person's or bot's decision**, not a tool's: `report-check` passing means "evidence is present and in scope", and the reviewer's verdict means "the change is sound". Merging happens outside this repo.

### 7. Record the evidence (optional, repo-runnable)

- **Who acts:** operator or bot, running `bin/ledger-append record.json`.
- **Input:** one record ([`tests/fixtures/ledger-record.json`](tests/fixtures/ledger-record.json)) with `outcome` (`accepted`, `send_back`, `failed`, ...), the requested and actual model, and the review result.
- **You see:** the same record stamped with the schema version, the policy commit, the playbook version and a hash of the omp `modelRoles`, appended to the ledger file (`ORCA_LEDGER`; default `~/.conductor/orca-ledger.jsonl`, or `<project>/.conductor-orca/state/orca-ledger.jsonl` through an installed wrapper). Record the send-back rounds as well as the final acceptance so you can later measure them. Give the record an `id` if you want to find the task later in Phoenix (see [Observability](#observability-optional)). Exporting these records to a local Phoenix is a separate, manual, optional step ([`docs/observability.md`](docs/observability.md)).

## Real use: credentials stay in your login system

A real run needs components that live **on your machine, not in this clone**: your policy directory, your omp config, `conductor.py` (a separate repository), the Orca CLI and omp. This repo cannot promise to work on a clone that lacks those CLIs.

This block is a template for your own machine, not for the offline fixtures. It is valid shell and stops with a message if a variable is unset. If `conductor.py` is not at its default path (see `conductor_orca/common.py`), `export CONDUCTOR` first. `bin/pick` reads live state through the Orca, omp and conductor CLIs, so it only works where those are installed and signed in. Set the two variables to your own values before pasting (they are plain names, not secrets):

```sh
(
set -eu
: "${POLICY_DIR:?export POLICY_DIR first (your policy directory)}"
: "${PROFILE:?export PROFILE first (your profile name)}"
export POLICY_DIR
bin/policy-check
bin/pick "$PROFILE" implement
)
```

- **Credentials never pass through this repo.** The toolkit does not read, accept or print keys. Quota and sign-in belong to omp, Orca and `conductor.py`, each using its own login system. `bin/jev-ask` only calls `conductor.py judge`; `conductor.py` fetches and masks the TypeSafe key itself. Do not paste keys into a task spec, report, ledger line, issue or commit.
- **Defaults and overrides.** Default locations of the policy, omp config, `conductor.py` and ledger are in `conductor_orca/common.py`; each has an environment override (`POLICY_DIR`, `OMP_CONFIG`, `CONDUCTOR`, `ORCA_LEDGER`, `ALIASES_JSON`, `JEV_LOG`, `NANO_BRAIN_URL`).
- **Do not paste real ledgers, logs or quota into docs or issues.** Use the fixtures or a redacted copy.

## Best practices

Each rule comes from a way this workflow actually goes wrong.

- **One writer per worktree.** Two writers on one worktree produce commits that mix unrelated edits, and tools that attribute changes to a session can no longer say whose lines are whose. Give each writer its own worktree; send fixes back to the same writer.
- **Pin an exact SHA for tests and for independent review.** A branch name moves, and amending a commit changes its SHA. Run `report-check --base` and hand the reviewer the full SHA; if you amend, say so and re-run both.
- **Make roles, quota and blocked routes explicit.** `pick` can only choose among routes your omp config and policy define; a missing `modelRoles` entry is a refusal, and a provider blocked by the conductor is skipped, not retried. Review and verify must name the actual implementer with `--against`.
- **A refusal is not success.** Exit 2 and exit 3 mean "do not proceed". In scripts, assert the exact exit code you expect: a command that should refuse but returns 0 is as wrong as one that fails unexpectedly, and `cmd || true` or a trailing `echo` can hide both.
- **Keep fixture evidence and real evidence apart.** Fixtures prove the tools behave; they say nothing about your live quota, policy or workers. Label which one an output came from, and never present a fixture run as a real one.
- **Credentials never appear in examples or outgoing commits.** Use placeholders, a temporary home directory and a temporary Git identity for trials. Scan the diff and every commit you intend to send before sharing it, and share only counts and locations of any hit, never the value.
- **Treat advisory output as advice.** Jev answers and TTSR warnings can inform a decision; only `alias-guard`, `policy-check` and `report-check` gate one.

## Observability (optional)

Nothing here is needed by the gates, the [offline quickstart](#offline-quickstart) or the installer. It shows recorded task metadata in a local Phoenix UI. Everything stays on your machine: the Collector and Phoenix listen on loopback only, spans carry metadata (never prompts, replies or file contents), and Phoenix keeps its data in one Docker volume. The full guide is [`docs/observability.md`](docs/observability.md); the short sections below keep their old README anchors and link to it.

### Open Phoenix locally

Needs Docker with Compose v2 and free local ports 4317, 4318 and 6006. **Check for a running stack first.** If this prints `otel-collector` and `phoenix`, a stack is already up: skip the start command and use it, because the Compose project name is fixed and a second stack would get its own empty data volume.

```sh
docker compose -f ops/observability/docker-compose.yml ps --status running --services
```

Only if it printed nothing, start the stack (first run pulls two pinned images), then check that Phoenix answers (expected output: `OK`):

```sh
docker compose -f ops/observability/docker-compose.yml up -d
python3 -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:6006/healthz').read().decode())"
```

Then open `http://127.0.0.1:6006`. An empty UI is normal: spans arrive only when something sends them. All steps, expected output and the port table: [Run it](docs/observability.md#run-it).

### Send recorded tasks

- **`bin/ledger-span` is the manual step that sends ledger records**, one span per record. Nothing runs it on a schedule. By default it sends your **real** ledger (`~/.conductor/orca-ledger.jsonl` plus `~/.conductor/ledger/*/result.json`); pass `--ledger`, `--results`, `--state` and `--profile` to send something else.
- **Exit 0 does not mean delivered.** A down Collector gives exit 0 with `failed` above 0; read `exported`.
- **A span cannot be moved to another Phoenix project afterwards**, so check the profile before you send real data.

Moved: which fields become attributes, how the profile picks the project, and the checkpoint rules are in [Ledger export](docs/observability.md#ledger-export-binledger-span).

### Evaluate one task

Moved: the step-by-step evaluation and the table for reading the result are in [Evaluating a task in Phoenix](docs/observability.md#evaluating-a-task-in-phoenix).

### A synthetic worked example

Moved: a two-record end-to-end check of ingestion is in [A synthetic worked example](docs/observability.md#a-synthetic-worked-example). It sends two invented spans: run it only against a stack that holds no real data.

### Stop without deleting data

```sh
docker compose -f ops/observability/docker-compose.yml stop     # keeps containers and the data volume
docker compose -f ops/observability/docker-compose.yml start    # resume later
```

Only stop a stack you started. **Do not use `down -v`**: it permanently deletes the trace database. `stop` and plain `down` keep the data volume. The Collector's metadata-only policy is in [Collector policy](docs/observability.md#collector-policy-fail-closed-all-profiles).

## Tool reference

### Architecture gates

- `bin/policy-check [--json]` validates the policy schemas, unique alias ownership, role/provider routing, model-vendor independence and the rule that MiniMax serves only `chore`. `POLICY_DIR` and `OMP_CONFIG` override where it reads; it does not write policy. Exit 0 pass, 2 policy errors, 3 policy unreadable.
- `bin/pick <profile> <role> [--against provider/model] [--json]` chooses a selector from the omp role and fallback chain after applying policy, model-vendor independence, conductor blocks, Orca/conductor capacity and omp quota. `review` and `verify` require `--against` to name exactly one recognised model that actually implemented. Exit 2: no permitted selector; exit 3: the total worker cap is reached, or no selector is left and at least one candidate was skipped for its provider's per-provider cap (one capped provider is skipped while another candidate is selectable). Unknown quota is usable but ranks below candidates with positive quota.
- `bin/report-check <report.json> <spec.yaml> [--worktree PATH --base SHA]` enforces per-criterion evidence, scope and no removed tests. With `--worktree` it also inspects committed, staged, unstaged and untracked changes for scope drift and test weakening without modifying your index. Exit 0 pass, 2 fail, 3 unreadable input.
- `bin/ledger-append [record.json|-]` validates, stamps (schema, policy commit, playbook version, model-role hash) and appends one line to `ORCA_LEDGER` (default `~/.conductor/orca-ledger.jsonl`; `<project>/.conductor-orca/state/orca-ledger.jsonl` through an installed wrapper). `POLICY_DIR` must be a Git repository so the commit can be read, and its `playbook.md` must carry a version such as `(v1)` on the first line.
- `bin/new-profile <name> --bot NAME --root DIR [--apply]` is a dry run by default. `--apply` writes the new profile file, **rewrites `aliases.json`** to add a null identity entry for it, and creates the root directory; it prints, but never runs, the NanoBrain and `orca bot create --offer` commands. Without `--apply` nothing is written.

### `bin/alias-guard <profile> <worktree> [--pre-push]`

Deterministic identity check against `aliases.json` (`ALIASES_JSON` overrides). JSON on stdout; exit **0** pass, **2** refused, **3** config error.

1. every remote URL (fetch and push) starts with one of the profile's `remote_prefixes` or uses one of its `ssh_aliases`;
2. the effective `git config user.email` is in `git_emails` (`"global"` means `git config --global user.email`);
3. every commit author on the branch since the merge-base with the default branch (`origin/HEAD`, `origin/main|master`, `main|master`) is allowed;
4. an alias that belongs to another profile is refused and the message names the owner; an unassigned SSH alias is refused without an owner.

A profile whose fields are `null` refuses everything. It runs read-only Git commands only. `--pre-push` is the Git hook mode: it reads Git's ref lines on stdin and checks only the commits being pushed plus the push URL.

`bin/install-pre-push <worktree> [--profile P] [--force]` writes `<hooks>/pre-push`, which runs `alias-guard "${CONDUCTOR_PROFILE:-P}" <worktree> --pre-push "$@"` (and fails closed if there is no profile). It never edits Git config. It refuses (exit 2) when a file already exists at the hook path, unless you pass `--force`, but it **follows symlinks and `core.hooksPath`**: a dangling symlink at `hooks/pre-push` is written through even without `--force`, `--force` overwrites the file a symlink points to (and sets its mode to 755), and a `core.hooksPath` in the repository sends the hook to that directory. The write needs only permission on wherever the link points, so a read-only hooks directory is **not** a protection, and neither is controlling that directory. Inspect the hook path first, for example `( cd "$WT" && ls -ld "$(git rev-parse --git-path hooks/pre-push)" && git config --get core.hooksPath )` with `WT` set to the worktree (a `->` in the `ls` output means a symlink; the last command prints nothing and exits 1 when `core.hooksPath` is unset), and run `install-pre-push` only when you are sure where that path resolves. This repo does **not** install the hook anywhere; it is tested on scratch repositories only.

### `bin/jev-ask`: a Jev call with a log

A thin wrapper around `conductor.py judge` (same question schema as `playbook.md`). It needs a real, signed-in `conductor.py`, so it is **not** part of the offline quickstart.

Illustrative: this makes a real Jev call and writes the judge log, so do not run it to test the README. It is valid shell and stops if `PROFILE` is unset.

```sh
(
set -eu
: "${PROFILE:?export PROFILE first (your profile name)}"
bin/jev-ask --profile "$PROFILE" --item 12 --purpose lane \
  --questions '{"lane":{"type":"choice","criteria":{"tiny":"one-line change","normal":"a feature"}}}' \
  --state '{"task":"fix typo in README"}'
)
```

- Prints the Jev answer JSON. Appends one versioned line per call to `~/.conductor/judge.log` (`JEV_LOG` overrides): `{schema_version, ts, profile, item, purpose, questions, answers, confidence, latency_s, tokens}`. Failed calls are logged too, with `error`.
- It never touches the TypeSafe key (`conductor.py` fetches and masks it). Exit 0 ok, 1 TypeSafe error (short reason on stderr), 2 bad input.
- Schemas verified against the live API: `choice` = `criteria` object; `noul` = `instructions`; **`score` = `criteria` is a _list_ of labels** (`score` is then an index in `0..len-1`).
- `conductor.py judge` truncates its output at 4000 characters, so keep a call to about 6 score questions or fewer.
- `CONDUCTOR=<path>` overrides the `conductor.py` location.

### `bin/context-pack <profile> <repo-name> --task <spec.md> [--files a,b] [--max-bytes 4096] [--item N]`

Builds a Markdown context pack for a worker spec from the local nano-brain HTTP API (`http://localhost:3101/api/v1`, `NANO_BRAIN_URL` overrides). The nano-brain calls are read-only, but the command as a whole is not side-effect free: it asks Jev to score hits through `conductor.py judge`, which appends to the judge log and sends a best-effort span to the loopback Collector (see [what each command touches](#what-this-repo-does-and-does-not-do)).

- The workspace is the repo's `nano_brain_workspace` from `profiles/<profile>.json`, resolved against `GET /workspaces` (name or hash). Orca worktree paths are never used.
- It gathers items tagged `company:<company>` and `company:all` (decisions, lessons), past sessions (`session_context`) for the repo name and task keywords, and `symbols` plus `graph/impact` for `--files`.
- Jev scores every hit with a `score` question (not / somewhat / highly relevant, normalised to 0..1, 6 hits per call). It keeps hits >= 0.5, best first, up to `--max-bytes` (a hard limit).
- If the workspace is not registered, nano-brain is down or Jev fails, the pack says so and exits 0 (on Jev failure, hits stay in search order, unscored).
- nano-brain quirk: `/query` ignores `tags` while `/search` honours them, so tagged recall is done per keyword over `/search`.
- If the registered workspace is a parent directory containing the repo, the pack uses it and says so plainly. A synthetic example of the output is in [`docs/examples/context-pack-example.md`](docs/examples/context-pack-example.md).

### `rules/ttsr/*.md`: omp TTSR question rules

`test-guard`, `evidence-guard`, `scope-guard`, `danger-guard`, `alias-guard`, `nanobrain-first`. Each has a cheap regex `condition` (pre-filter), a `scope`, a `question` and the feedback text injected into the worker. They are **early warnings**; the real gates are `bin/alias-guard`, `bin/policy-check` and `bin/report-check`.

How omp runs them (verified):

- A rule with a `question` is judged at runtime by the `judge` role. With `ttsr.judge=auto` (the default) it is judged **only when `modelRoles.judge` resolves to a native TypeSafe Jev model**; otherwise the question is not judged and the rule does not fire. Check `modelRoles.judge` in your omp config.
- `omp ttsr test` never calls the judge: it only shows whether the regex pre-filter and scope matched (`matched.regex`). That is why every rule has a `condition`; the question is validated separately with Jev ([`scripts/validate_ttsr.py`](scripts/validate_ttsr.py)).
- `--config` is a flag of the main `omp` command and goes **before** the subcommand; `ttsr test` and `config get` ignore the overlay, while a real run (`omp --config ... -p ...`) honours it.
- Run-only overlay: [`config/jev-judge-overlay.yml`](config/jev-judge-overlay.yml) sets `modelRoles.judge: "typesafe/jev-latest"`. Use `omp --config <path-to-repo>/config/jev-judge-overlay.yml ...`.

Where omp discovers rules (not installed by this repo):

| Level | Location | Use |
|---|---|---|
| Project | `<repo>/.omp/rules/*.md` (also `.agent/rules`, `.agents/rules`, walking up from the cwd) | rules for one repo or Orca worktree; copy or symlink into the worker's worktree |
| Global | `~/.omp/agent/rules/*.md` (the agent dir; also `~/.agent/rules`) | every omp run of that user |

Project-level discovery was confirmed live (`omp ttsr list` and a real run in a scratch repo with `.omp/rules/`); the global path comes from omp's loader and was deliberately not tested, to avoid touching `~/.omp`.

Install (when approved): `mkdir -p ~/.omp/agent/rules && cp rules/ttsr/*.md ~/.omp/agent/rules/`, then set `modelRoles.judge` to `typesafe/jev-latest`. Per worker: `cp rules/ttsr/*.md <worktree>/.omp/rules/` and start omp with `--config <path>/config/jev-judge-overlay.yml`. Check with `omp ttsr list`. Disable one rule with `ttsr.disabledRules`.

Limits: the judge only sees what omp feeds it (the reply or tool call). `alias-guard` works best when the profile fields (`git_emails`, `ssh_aliases`, `remote_prefixes`) appear in the worker's context; `scope-guard` needs the file list in the spec; `nanobrain-first` can only see what is in the stream.

Validation: [`scripts/validate_ttsr.py`](scripts/validate_ttsr.py) runs 19 labeled cases (the regex pre-filter by `omp ttsr test`, the question by a Jev judge). It needs omp and a signed-in Jev route, so it is not part of the offline checks.

## Who calls what

| Who | When | Call |
|---|---|---|
| Operator or bot | at a Jev checkpoint in your own playbook (lane, role, verdict parse, flaky CI) | `bin/jev-ask --profile <profile> --item <n> --purpose <checkpoint> --questions ... --state ...` |
| Operator or bot | when drafting the worker brief: recall and context pack | `bin/context-pack <profile> <repo> --task <spec.md> --files a,b > pack.md`, then paste into the worker spec |
| Operator or bot | before dispatch and before the pull request: identity | `bin/alias-guard <profile> <worktree>`; non-zero blocks dispatch or the PR |
| Bot or worker | once per worktree | `bin/install-pre-push <worktree> --profile <profile>` (blocks a push with a foreign email or remote) |
| omp worker | every reply and tool call | the TTSR rules, judged by Jev through the `judge` role (**runs by itself** once you install the rules; this toolkit does not call it) |

## Related documents

- [`docs/install.md`](docs/install.md): installing the toolkit into a project (`bin/conductor-install`): prerequisites, trust model, owned writes, retry and rollback.
- [`docs/architecture.md`](docs/architecture.md): layers, versioned contracts, model selection, extension points, change process.
- [`docs/observability.md`](docs/observability.md): running the local Collector and Phoenix stack, the metadata-only Collector policy, ledger export and field mapping, how to evaluate one task, and a synthetic end-to-end check.
- [`schemas/`](schemas/): the eight JSON Schemas of contract version 1 (the eighth, `install-manifest`, belongs to [`docs/install.md`](docs/install.md)).
- [`tests/fixtures/`](tests/fixtures/): the sample policy, omp config, task spec, report and ledger record used above.

## License

This repository is released under the [MIT License](LICENSE). It does not bundle third-party code. Software it only references or that you install separately (for example PyYAML, and the Docker images of the optional observability stack: OpenTelemetry Collector Contrib and Arize Phoenix) keeps its own license; the MIT License of this repository does not change or override those.
