# conductor-orca

A small set of command-line gates that sit around AI coding workers started through Orca (the multi-agent workspace). The walk-through uses OMP, one agent Orca can start, as its example. `alias-guard` and `report-check` work on Git and JSON whichever agent ran; `policy-check` and `pick` read OMP's model-role config and quota. A person or a bot (the *conductor*) runs these commands before handing a task to a worker and again when the worker says it is done. Each command answers "may this proceed?" with an exit code you can script against. Models propose work and evidence; exit codes decide.

> **Installing the toolkit into a project?** Start with the install guide, [`docs/install.md`](docs/install.md) (full recipe), and [`AGENTS.md`](AGENTS.md) (the short entry point for agents). The installer is `bin/conductor-install`; its `plan` step writes nothing. **The toolkit must be its own Git clone** (`git clone` into its own directory). A downloaded source archive (zip or tarball) extracted on its own has no Git metadata, so the installer exits 3 before writing anything. Do not extract an archive inside another Git work tree either: the installer does not detect that and would record the outer repository's commit. The [offline quickstart](#offline-quickstart) below is a **rehearsal, not an installation**: it runs the gates on fixtures and leaves nothing behind in any project.

## Get the toolkit

```sh
git clone https://github.com/hoainho/conductor-orca-toolkit.git
cd conductor-orca-toolkit
git checkout v0.1.0
```

`v0.1.0` is the first release tag; `git describe --tags --exact-match` prints it when the checkout is on the release. Use a clone, not a downloaded archive (see the note above). The core smoke test, the [offline quickstart](#offline-quickstart), needs only Python 3, Git and PyYAML: no paid service, account, key or network. Orca, omp, `conductor.py`, nano-brain, Jev and Docker with Phoenix are optional and are not needed for it.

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

**Who it is for:** operators (or their bots) who run several AI workers across separate profiles, for example personal and company work, and need hard boundaries between them.

**Where to start:**

1. To install the toolkit into a project, follow [`docs/install.md`](docs/install.md) (and [`AGENTS.md`](AGENTS.md) if you are an agent), from the toolkit's own Git clone. To try the gates first without installing anything, run the [offline quickstart](#offline-quickstart): a rehearsal that takes a few seconds and needs no account.
2. Read [the architecture picture](#architecture) and then the [worked example](#worked-example-from-request-to-accepted-change).
3. Before real use, read [Real use: credentials stay in your login system](#real-use-credentials-stay-in-your-login-system) and [Best practices](#best-practices).
4. For the data contracts, see [`docs/architecture.md`](docs/architecture.md) and [`schemas/`](schemas/).

## Offline quickstart

**This is a rehearsal, not an installation.** It does not install the toolkit into a project and it writes no wrappers, links or hooks, and it does not touch your policy. To install, follow [`docs/install.md`](docs/install.md). Both want a clone of the toolkit: for a standalone archive the installer exits 3, and the last step below (`ledger-append`) reads a commit from Git, so the block fails (exit 1) when there is no Git repository above the toolkit directory.

**Run from:** the root of your clone of this repository.

**Prerequisites:** Python 3.8 or newer and Git 2.32 or newer (tested with Python 3.8.20 and 3.12, Git 2.39; Git 2.30.2 fails the examples at the first commit because it ignores `GIT_CONFIG_GLOBAL`), the toolkit obtained by `git clone` (not a downloaded archive), PyYAML (`pip install pyyaml`), and bash, zsh or dash. No account, key, network, Orca, omp or Docker is needed.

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

The full unit-test suite (two to three minutes in the check runs for this snapshot; Git is real but runs in scratch repositories, everything else is faked; one Docker-only test is skipped unless `O1_DOCKER_TESTS=1`):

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
| `pick` exits 3 | The total worker cap is reached, or every policy-eligible provider is at its per-provider cap (`limits`). One provider at its cap is only skipped: `pick` selects another eligible provider and exits 0 | Wait for a worker to finish, or raise `limits` in policy |
| `pick`: `no allowed selector` (exit 2) | Every candidate is outside the profile, blocked, quota-exhausted or the same vendor as `--against` | Read the per-candidate reasons in the message and fix the cause in policy or conductor state |
| `alias-guard`: `cannot determine default branch` (exit 3) | The scratch repo has no `main` branch or commit | Create the first commit on `main`, as the block does |
| `alias-guard` exits 2 | Remote or email does not belong to the profile | Fix the remote or email named in the message (it also names the profile that owns a foreign alias). Do not change Git config to get around it |
| Python reports PyYAML is required | PyYAML is not installed | `pip install pyyaml` |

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
| `limits.max_workers_total`, `limits.max_workers_per_provider` | `0` means no count cap for that limit (it does not mean "no workers"), a positive integer is a cap (`pick` exits 3 when the total cap is reached, or when every policy-eligible provider is at its per-provider cap; a single provider at its own cap is skipped and `pick` selects another, exit 0), and a negative, non-integer or boolean value is refused (`pick` and `policy-check` both exit 2). The providers schema accepts `0` and requires both keys |
| `conductor.py` | An external program that this repository does not include. `pick` runs `conductor.py status --json` and `bin/jev-ask` runs `conductor.py judge`; set `CONDUCTOR` to an implementation of that interface. Offline trials use the stand-in `tests/fixtures/bin/fake-conductor` |
| nano-brain, Jev | Optional advisory services used only by `bin/context-pack` and `bin/jev-ask`. Neither is included; the gates do not need them |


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

  The primary route in the fixture is another provider, but `pick` also weighs fallbacks and quota and chose the candidate with the most quota left. Refusals: exit 2 when no candidate is allowed (for example every provider is blocked), exit 3 when the total worker cap is reached (`pick: worker capacity reached: 4/4 total`) or when every eligible provider is at its per-provider cap. A single provider at its own cap is skipped, not a refusal. Neither is a selector, so do not dispatch.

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
- **You see:** the same record stamped with the schema version, the policy commit, the playbook version and a hash of the omp `modelRoles`, appended to the ledger file (`ORCA_LEDGER`, default under `~/.conductor/`). Record the send-back rounds as well as the final acceptance so you can later measure them. Give the record an `id` if you want to find the task later in Phoenix (see [Observability](#observability-optional)). Exporting these records to a local Phoenix is a separate, manual, optional step ([`docs/observability.md`](docs/observability.md)).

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

Nothing in this section is needed by the gates or by the [offline quickstart](#offline-quickstart). It shows how to look at recorded task metadata in a local Phoenix UI. Everything stays on your machine: the Collector and Phoenix listen on loopback only, spans carry metadata (never prompts, replies or file contents), and Phoenix keeps its data in one Docker volume. The full ingestion policy, every retained attribute and the privacy rules are in [`docs/observability.md`](docs/observability.md) (see also [Run it](docs/observability.md#run-it) and [Ledger export](docs/observability.md#ledger-export-binledger-span)).

### Open Phoenix locally

**Prerequisites:** Docker with Compose v2 (`docker compose version`; tested with v2.6.0, not with the old `docker-compose` v1), network access once to pull two pinned images, and free local ports 4317, 4318 and 6006. Run every command from the repository root.

1. **Check whether a stack is already running.** The Compose project is named `conductor-observability` (set by `name:` in `ops/observability/docker-compose.yml`; do not override it with `-p`, which would create a second project with its own empty data volume).

   ```sh
   docker compose -f ops/observability/docker-compose.yml ps --status running --services
   ```

   If it prints `otel-collector` and `phoenix`, a stack is already up: skip step 2 and use it. If another project already holds those ports, do not start a second stack; use the existing one.

2. **Start it** (first run pulls the images):

   ```sh
   docker compose -f ops/observability/docker-compose.yml up -d
   docker compose -f ops/observability/docker-compose.yml ps
   ```

   Expected: two services, `otel-collector` and `phoenix`, both `running`, with only `127.0.0.1` ports published.

3. **Check that Phoenix answers** (plain Python 3, no extra tools; use `python` if `python3` is not on your path):

   ```sh
   python3 -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:6006/healthz').read().decode())"
   ```

   Expected: `OK`. A connection error means Phoenix is still starting (retry after about 15 seconds) or not running.

4. **Open the UI** at `http://127.0.0.1:6006` in any browser (paste it, or use your system's open-a-URL command). No sign-in was requested in the setup used to check this README. The ports are loopback only, so the page is not reachable from another machine.

| Port | Purpose | Used by this toolkit |
|---|---|---|
| `127.0.0.1:6006` | Phoenix UI, REST API | you, in the browser |
| `127.0.0.1:4318` | Collector OTLP/HTTP (`/v1/traces`) | yes: `ledger-span`, `jev-ask` and other senders |
| `127.0.0.1:4317` | Collector OTLP/gRPC | no |

An empty UI is normal at this point. Spans arrive only when something sends them.

### Send recorded tasks

`bin/ledger-span` is the manual, optional step that turns ledger records into spans (one span per ledger record). Nothing runs it on a schedule.

- **It sends your real ledger.** Defaults: `~/.conductor/orca-ledger.jsonl` plus every `~/.conductor/ledger/*/result.json`. Run it for real only when you mean to send those records' metadata to your local Phoenix: `CONDUCTOR_PROFILE=<profile> bin/ledger-span`. To send something else, pass `--ledger`, `--results` (a glob; point it at a path that matches nothing to skip the default result files), `--state` and `--profile`.
- **Output** is one JSON object: `exported`, `skipped`, `failed`, `state_saved`, `error`. **Exit 0 does not mean delivered.** A down Collector gives exit 0 with `failed` above 0; read `exported`.
- **Checkpoint.** After a span is accepted, its record is marked sent in `~/.conductor/ledger-span-state.json` (next to it, a `.lock` file serializes runs). A re-run reports those records under `skipped`. Delivery is at-least-once: a crash between send and save can re-send a record, so counts can contain duplicates.
- **Profile decides the Phoenix project.** The project is `conductor-<profile>`. The profile comes from `--profile`, else a `profile` field in the record, else `CONDUCTOR_PROFILE`, else `personal`. A line written by `bin/ledger-append` has a `company` field, which is **not** used for routing. The Collector accepts only profiles listed in `CONDUCTOR_KNOWN_PROFILES` (default `personal`); anything else lands in `conductor-quarantine`.
- **A span cannot be moved to another project afterwards.** Its trace and span IDs are derived from the ledger source path and the record content, not from the profile or the checkpoint file, and Phoenix keeps the first span it saw for an ID. Measured on a throwaway Phoenix 15.10.0 with one synthetic record that first went to `conductor-personal`:
  - Exporting the **same file** again with a different `--profile` and a fresh `--state` made the sender print `exported: 1`, but neither project changed: still one row in `conductor-personal`, none in `conductor-quarantine`. The sender's count only says the Collector accepted the request. To know what happened, query the intended project and match the record's `id`.
  - Exporting a **copy at a new path** with a fresh `--state` created a distinct second observation: one row in each project, and the first row stayed where it was.
  - For real data, do not rewrite, copy or re-point the production ledger to "move" rows, and do not delete quarantine rows: they are evidence of what was sent. Fix the profile upstream (the sender's `--profile` / `CONDUCTOR_PROFILE`, the record's `profile` field, or add the profile to `CONDUCTOR_KNOWN_PROFILES`) so that future records route correctly.
- **Only some record fields become attributes.** Where a field has alternatives, the exporter takes the **first truthy value** in the order shown. Missing, `null`, `""`, `[]`, `0` and `false` are all falsy and let the next alternative be tried; any other value is taken as it is. These rules only choose which field is read. They do not check that a value is a good identifier or model name: the Collector applies its own value rules afterwards (for example it stores a model name that fails them as `other`; see [`docs/observability.md`](docs/observability.md)).

  | Phoenix attribute | Taken from |
  |---|---|
  | `conductor.ledger.id` | `id`, then `task_id`, then `run_id` |
  | `conductor.ledger.role` | `role` |
  | `conductor.ledger.status` | `status`, then `outcome` |
  | `gen_ai.request.model` | see **Model** below |
  | `gen_ai.provider.name` | `provider_slot`, then `provider` |
  | `gen_ai.usage.input_tokens` | `usage.input`, then `usage.input_tokens` (see **Numbers**) |
  | `gen_ai.usage.output_tokens` | `usage.output`, then `usage.output_tokens` (see **Numbers**) |
  | `conductor.duration_s` | `duration_s`, then `latency_s` (see **Numbers**) |
  | `conductor.cost_api_equiv_usd` | `cost_api_equiv_usd` only (see **Numbers**) |
  | `conductor.requests`, `conductor.exit_code`, `conductor.stop_reason` | `requests`; `exit`; `stopReason`, then `stop_reason` (a stop reason outside the Collector's known list is stored as `other`) |

  **Model.** First the exporter picks a collection: `resolved_models` if it is truthy, otherwise `models`. If that pick is a non-empty list, the span takes **its first entry, whatever it is**. There is no fallback from that entry to a later one, to the other list, or to `model`: an empty-string first entry is stored as `other`, and a `null` first entry leaves the attribute absent. If the pick is not a non-empty list (neither field is set, or it is a string instead of a list), the span takes the plain `model` field. A truthy non-list `resolved_models` also wins the pick, so it hides a valid `models`. Checked in Phoenix: `resolved_models: []` with `models: ["a"]` gave `a`; `resolved_models: ["x"]` gave `x` even with `models` and `model` set; `resolved_models: "s"` with `models: ["a"]` and `model: "m"` gave `m`; `resolved_models: [""]` gave `other`; `resolved_models: [null, "second"]` gave no model; `models: []` with `model: "m"` gave `m`.

  **Numbers** (tokens, duration, cost, `requests`, `exit`). Only these fields must be real numbers, and the check happens after the alternative is chosen. A string such as `"5"` or a boolean is dropped, and when that value was the truthy first choice the other alternative is **not** tried. A zero behaves in three different ways, depending on whether the field has an alternative:

  | Record | Phoenix shows |
  |---|---|
  | `usage.input: 0`, `usage.input_tokens: 111` | `111`: the primary zero is falsy, so the fallback is used |
  | `usage.input: 0`, `usage.input_tokens: 0` | `0`: the fallback zero is kept |
  | `usage.input_tokens: 0` only | `0` |
  | `usage.input: 0` only | absent: the lone primary zero is dropped and there is no fallback |
  | `usage.input: "5"`, `usage.input_tokens: 111` | absent: the truthy string wins, is rejected, and the fallback is not tried |
  | `duration_s: 0`, `latency_s: 8` | `8`; `duration_s: 0` alone, or `duration_s: "9"` with `latency_s: 8`, is absent |
  | `cost_api_equiv_usd: 0` | `0`: cost has no alternative, so a zero is kept; the string `"0.05"` is absent |
  | `requests: 0`; `exit: 0` | `0` for each: neither field has an alternative, so a zero is kept and an `exit` of `0` (success) stays visible; the strings `"3"` and `"0"` are absent |

  Output tokens follow the same rules as input tokens. So for tokens and duration, **absent means one of: missing, a lone primary zero, or a non-number**. For cost, `requests` and `exit`, which have no alternative, **absent means missing or a non-number**, and a recorded `0` is shown as `0`. Open the ledger record to tell which; do not read absent as "no tokens used", "free" or "exit succeeded".

  The fixture record `tests/fixtures/ledger-record.json` has no `id`, `model`, `usage` or `duration_s`, so it exports only role, status and provider. **To be able to find a task in Phoenix, give its record an `id`** (letters, digits and `. _ : -`, at most 64 characters, for example a task slug). `item` and `dispatch` are not exported.
- **Time is export time.** The span ends when `ledger-span` ran and starts `duration_s` earlier. The time window in Phoenix therefore selects when you exported, not when the task ran.

Other senders (omp, Claude Code, Jev) use different span names and have no `conductor.ledger.*` attributes; they are not tied to a task id, so do not count them as tasks.

### Evaluate one task

1. **Pick the project.** Open **Projects** and choose `conductor-<profile>` (for example `conductor-personal`). `conductor-quarantine` holds spans whose profile was missing or unknown. Phoenix may also show a `default` project of its own.
2. **Set the time window** at the top right (the default is the last 7 days). Make it cover the moment you ran `ledger-span`.
3. **Find the task.** On the **Spans** tab, type a filter such as the one below. In the version checked (Phoenix 15.10.0) the nested form matches and the flat form `attributes['conductor.ledger.id']` returns nothing.

   ```text
   attributes['conductor']['ledger']['id'] == 'my-task-slug'
   ```

   Ledger spans are root spans; each is its own trace.
4. **Read the span.** Status, duration, and under attributes: `conductor.ledger.status`, role, model, provider, token counts, `conductor.duration_s`, `conductor.cost_api_equiv_usd`.
5. **Separate three things:** what was recorded (the attributes), what is absent (no attribute, or no span at all), and what was never checked here (code quality). Use the rubric below.

**Rubric.** Read it top to bottom; stop at the first row that applies.

| Observed signal | Interpretation | Next action |
|---|---|---|
| No `conductor-*` project, or the project has zero spans | Telemetry is not arriving, or nothing was exported. This says nothing about the task | Check `ps` and the health URL; re-run `ledger-span` and read `exported`; if sends failed, see `~/.conductor/otel.log`. Only senders on loopback `127.0.0.1:4318` work |
| Spans only in `conductor-quarantine`, or an empty `conductor-<profile>` while quarantine has data | The profile was missing, wrongly cased or not in `CONDUCTOR_KNOWN_PROFILES` | Keep the quarantine rows as evidence. Fix the profile upstream for **future** records (see [A span cannot be moved](#send-recorded-tasks)). Do not copy or rewrite the production ledger to move rows, and do not trust `exported: 1` from a retry: the same source and record keeps its first row, so check both projects for the record's `id` |
| The filter finds nothing but the project has ledger spans | The record has no `id`, or the filter used the flat key, or the window misses the export time | Check the record fields, use the nested filter, widen the window |
| `conductor.ledger.status` = `accepted` / `send_back` / `failed` | The recorded outcome, as the conductor wrote it. It is not proof that the change is good | For quality, look at `report-check` output for the exact `HEAD_SHA` and the independent reviewer's verdict on that same SHA |
| Green check on a span whose recorded outcome is `failed` or `send_back` | The span turns red only when the record has an `error` field or its `status` is `error` or `failed`. A record that uses `outcome` (as `bin/ledger-append` lines do) or a status such as `send_back` stays green | Trust `conductor.ledger.status`, not the span colour. Absence of red is not absence of failures |
| An attribute such as model, tokens, duration or cost is absent | The record did not carry a usable value: it was missing, a lone primary zero, or not a number (see [Send recorded tasks](#send-recorded-tasks)). Absent is not zero | Open the ledger record and fix the field at the source before drawing conclusions |
| Latency | Phoenix latency equals `conductor.duration_s` for these spans (the span is built from it). It is the recorded task duration, not queue time or review time | Compare only tasks with the same role, model and comparable scope |
| Token counts and cost | Tokens are as recorded. `conductor.cost_api_equiv_usd` is an API-price estimate, not a bill. Phoenix's own **Total Cost** is computed from its model price table and can read `$0` for these spans | Use tokens for relative size; take real spend from your provider's own usage view |
| Span count versus task count | One span is one ledger record, not one task: send-back rounds, retries and at-least-once re-sends add spans, and other senders add unrelated spans | Count distinct `conductor.ledger.id` values over like-for-like records, not rows |

### A synthetic worked example

All values here are invented. Run it only against a stack you own and that holds no real data: the two spans stay in the Phoenix volume until that volume is deleted. `--results` points at a path that matches nothing, so no real result files are read; the ledger and checkpoint live in a temporary directory.

Two checks matter, and they are different. `/healthz` answers **Phoenix is up**. It says nothing about whether the Collector is up, whether a sender can reach it, or whether a span was kept. The proof that **ingestion works** is that the two synthetic records show up, with the expected status, in the intended project. The block therefore sends with an explicit `--endpoint http://127.0.0.1:4318/v1/traces` on every export, so a stray `OTEL_EXPORTER_OTLP_*` variable in your shell cannot redirect it, and then queries Phoenix for the two ids. Each run builds its ids from a random UUID (not from the clock), so two runs do not share ids and earlier rows cannot satisfy the check. Freshness comes from `uuid4`; the block's own test is only a **format check** that the generator printed exactly 32 lowercase hex characters (a failing, short, overlong, uppercase or non-hex generator stops the block before anything is sent). With the stack from the steps above running:

```sh
(
set -eu
D="$(mktemp -d)"
trap 'rm -rf "$D"' EXIT
EP=http://127.0.0.1:4318/v1/traces
U="$(python3 -c 'import uuid; print(uuid.uuid4().hex)')" || U=
case "$U" in *[!0-9a-f]*) U= ;; esac
[ "${#U}" -eq 32 ] || { echo "FAIL: could not generate a 32-character lowercase hex tag" >&2; exit 1; }
TAG="demo-$U"
echo "tag: $TAG"
cat > "$D/ledger.jsonl" <<EOF
{"id":"$TAG-1","role":"implement","status":"accepted","model":"demo/model-a","provider":"demo","duration_s":42,"usage":{"input":1200,"output":300},"cost_api_equiv_usd":0.05}
{"id":"$TAG-2","role":"implement","status":"send_back","model":"demo/model-a","provider":"demo","duration_s":95,"usage":{"input":2600,"output":900},"cost_api_equiv_usd":0.12}
EOF
out="$(bin/ledger-span --endpoint "$EP" --ledger "$D/ledger.jsonl" --results "$D/none/*.json" --state "$D/state.json" --profile personal)"
echo "$out"
case "$out" in
  *'"exported": 2'*) echo "ok   Collector accepted 2 spans" ;;
  *) echo "FAIL: Collector did not accept both spans; is the stack up on 127.0.0.1:4318?" >&2; exit 1 ;;
esac
python3 - "$TAG" <<'PY'
import json, sys, time, urllib.error, urllib.request
tag = sys.argv[1]
url = "http://127.0.0.1:6006/v1/projects/conductor-personal/spans?limit=100"
want = {tag + "-1": "accepted", tag + "-2": "send_back"}
for _ in range(30):
    try:
        rows = json.load(urllib.request.urlopen(url))["data"]
    except (urllib.error.URLError, ValueError):
        rows = []  # on a fresh stack the project does not exist until the first span is processed
    got = {r["attributes"].get("conductor.ledger.id"): r["attributes"].get("conductor.ledger.status") for r in rows}
    if all(got.get(k) == v for k, v in want.items()):
        print("PASS: both synthetic records are in project conductor-personal with the expected status")
        sys.exit(0)
    time.sleep(1)
print("FAIL: records not found in conductor-personal; checked ids %s" % sorted(want), file=sys.stderr)
sys.exit(1)
PY
)
```

Expected: `tag: demo-<32 hex characters>`, the sender's JSON with `"exported": 2` and `"failed": 0`, then `ok   Collector accepted 2 spans`, then `PASS: both synthetic records are in project conductor-personal with the expected status`, exit 0. If Phoenix is up but the Collector is not, the block stops at the first `FAIL` with exit 1, because `/healthz` would still say `OK`. If the Collector accepts spans but they land elsewhere (for example a profile that is not in `CONDUCTOR_KNOWN_PROFILES`), the second check fails with exit 1 after waiting up to 30 seconds. On a brand-new stack the project only appears once Phoenix has processed the first span, so the check keeps polling instead of failing at once. A failed send can also append a line to `~/.conductor/otel.log`.

In the UI: project `conductor-personal`, a wide time window, **Spans** tab. The block prints its tag first (`demo-` plus 32 hex characters); use it in the filters. What you should see, and how to read it:

| What you see | Reading |
|---|---|
| Two new rows named `conductor.ledger` (on a fresh stack, **Total Traces** 2) | Two ledger records. Total Traces counts every trace in the project, including earlier runs, so on a used stack read the rows whose id carries your tag |
| Filter `attributes['conductor']['ledger']['id'] == '<tag>-2'` shows one row: `send_back`, 95 s, 2600 in / 900 out, estimate 0.12 | The conductor recorded a send-back. That is an outcome, not a verdict on the code. Next: read the reviewer's findings and re-run `report-check` with the same `BASE_SHA` at the fixed `HEAD_SHA` |
| `<tag>-1`: `accepted`, 42 s, 1200 in / 300 out, estimate 0.05 | Recorded as accepted. Quality still rests on exact-SHA tests and independent review, which are not in Phoenix |
| Stats show **Total Cost** `$0` although the attributes carry 0.05 and 0.12 | Phoenix prices tokens with its own table, which does not know `demo/model-a`. The `conductor.cost_api_equiv_usd` attribute is the estimate to read |
| Task 2 took longer and used more tokens than task 1 | Two points, possibly different scope: not a like-for-like comparison and not a trend. Compare same role, same model, similar size, over more records |

Running the block again creates two more spans with a new tag, so the project then holds four rows for four distinct ids. Count distinct ids, not rows.

The checks behind this example were run on a throwaway, isolated pair of containers with synthetic data and on non-default host ports, not on a shared stack.

### Stop without deleting data

```sh
docker compose -f ops/observability/docker-compose.yml stop     # keeps containers and the data volume
docker compose -f ops/observability/docker-compose.yml start    # resume later
```

Only stop a stack you started. If `ps` showed it already running when you arrived, it may be shared: leave it alone. Do **not** use `down -v` (or `--volumes`): it permanently deletes the trace database, and Phoenix has no automatic expiry, so the volume grows until you remove it on purpose. Plain `down` removes the containers but keeps the volume.

## Tool reference

### Architecture gates

- `bin/policy-check [--json]` validates the policy schemas, unique alias ownership, role/provider routing, model-vendor independence and the rule that MiniMax serves only `chore`. `POLICY_DIR` and `OMP_CONFIG` override where it reads; it does not write policy. Exit 0 pass, 2 policy errors, 3 policy unreadable.
- `bin/pick <profile> <role> [--against provider/model] [--json]` chooses a selector from the omp role and fallback chain after applying policy, model-vendor independence, conductor blocks, Orca/conductor capacity and omp quota. `review` and `verify` require `--against` to name exactly one recognised model that actually implemented. Exit 2: no permitted selector; exit 3: the total worker cap is reached or every eligible provider is at its per-provider cap (one capped provider is skipped and another is selected). Unknown quota is usable but ranks below candidates with positive quota.
- `bin/report-check <report.json> <spec.yaml> [--worktree PATH --base SHA]` enforces per-criterion evidence, scope and no removed tests. With `--worktree` it also inspects committed, staged, unstaged and untracked changes for scope drift and test weakening without modifying your index. Exit 0 pass, 2 fail, 3 unreadable input.
- `bin/ledger-append [record.json|-]` validates, stamps (schema, policy commit, playbook version, model-role hash) and appends one line to `ORCA_LEDGER` (default `~/.conductor/orca-ledger.jsonl`). `POLICY_DIR` must be a Git repository so the commit can be read.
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
| Company bot | playbook Jev checkpoints (lane, role, verdict parse, flaky CI) | `bin/jev-ask --profile <company> --item <n> --purpose <checkpoint> --questions ... --state ...` |
| Company bot | step 2, recall and context pack | `bin/context-pack <profile> <repo> --task <spec.md> --files a,b > pack.md`, then paste into the worker spec |
| Company bot | step 5 and step 9, identity | `bin/alias-guard <profile> <worktree>`; non-zero blocks dispatch or the PR |
| Bot or worker | once per worktree | `bin/install-pre-push <worktree> --profile <profile>` (blocks a push with a foreign email or remote) |
| omp worker | every reply and tool call | the TTSR rules, judged by Jev through the `judge` role (**runs by itself** once you install the rules; this toolkit does not call it) |

## Related documents

- [`docs/install.md`](docs/install.md): installing the toolkit into a project (`bin/conductor-install`): prerequisites, trust model, owned writes, retry and rollback.
- [`docs/architecture.md`](docs/architecture.md): layers, versioned contracts, model selection, extension points, change process.
- [`docs/observability.md`](docs/observability.md): Collector, Phoenix, metadata filtering policy, ledger export.
- [`schemas/`](schemas/): the eight JSON Schemas of contract version 1 (the eighth, `install-manifest`, belongs to [`docs/install.md`](docs/install.md)).
- [`tests/fixtures/`](tests/fixtures/): the sample policy, omp config, task spec, report and ledger record used above.

## License

This repository is released under the [MIT License](LICENSE). It does not bundle third-party code. Software it only references or that you install separately (for example PyYAML, and the Docker images of the optional observability stack: OpenTelemetry Collector Contrib and Arize Phoenix) keeps its own license; the MIT License of this repository does not change or override those.
