import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from conductor_orca import install
from tests.fakes import sh

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures")
FAKE_DEPS = {"CONDUCTOR": os.path.join(FIX, "bin", "fake-conductor"), "ORCA": os.path.join(FIX, "bin", "fake-orca"),
             "OMP": os.path.join(FIX, "bin", "fake-omp")}


def tree(base, skip=(".git",)):
    out = {}
    for dirpath, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in skip]
        for name in dirs + files:
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, base)
            if os.path.islink(path):
                out[rel] = ("link", os.readlink(path))
            elif os.path.isdir(path):
                out[rel] = ("dir",)
            else:
                with open(path, "rb") as f:
                    out[rel] = ("file", hashlib.sha256(f.read()).hexdigest())
    return out


def digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


class Base(unittest.TestCase):
    """Disposable HOME, project and PATH. PATH holds only python3 and git, so Orca/omp/docker are absent."""

    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.home = os.path.join(self.d, "home")
        self.proj = os.path.join(self.d, "proj")
        self.bindir = os.path.join(self.d, "path")
        for p in (self.home, self.proj, self.bindir):
            os.makedirs(p)
        os.symlink(sys.executable, os.path.join(self.bindir, "python3"))
        os.symlink(shutil.which("git"), os.path.join(self.bindir, "git"))
        subprocess.run(["git", "init", "-q", self.proj], check=True)
        with open(os.path.join(self.proj, "notes.txt"), "w") as f:
            f.write("mine")

    def env(self, **extra):
        env = {"PATH": self.bindir, "HOME": self.home, "POLICY_DIR": os.path.join(FIX, "policy"),
               "OMP_CONFIG": os.path.join(FIX, "omp.yml")}
        env.update(extra)
        return {k: v for k, v in env.items() if v is not None}

    def cli(self, *args, toolkit=ROOT, **extra):
        r = subprocess.run([sys.executable, os.path.join(toolkit, "bin", "conductor-install")] + list(args),
                           env=self.env(**extra), capture_output=True, text=True)
        return r.returncode, json.loads(r.stdout)

    def inproc(self, *args, **extra):
        buf = io.StringIO()
        with mock.patch.dict(os.environ, self.env(**extra), clear=True), contextlib.redirect_stdout(buf):
            code = install.main(list(args))
        return code, json.loads(buf.getvalue())

    def gate(self, tool, *args, project=None, **extra):
        path = os.path.join(project or self.proj, ".conductor-orca", "bin", tool)
        return subprocess.run([path] + list(args), env=self.env(**extra), capture_output=True, text=True)

    def installed(self, *flags):
        code, out = self.cli("install", "--target", self.proj, *flags)
        self.assertEqual((code, out["verdict"]), (0, "installed"), out)

    def manifest_path(self, project=None):
        return os.path.join(project or self.proj, ".conductor-orca", "manifest.json")

    def edit_manifest(self, fn):
        with open(self.manifest_path()) as f:
            m = json.load(f)
        fn(m)
        with open(self.manifest_path(), "w") as f:
            json.dump(m, f)


class LifecycleTest(Base):
    def test_plan_writes_nothing_install_is_idempotent_and_verifies(self):
        before = tree(self.proj)
        code, plan = self.cli("plan", "--target", self.proj, "--with-omp-rules")
        self.assertEqual((code, plan["verdict"]), (0, "planned"))
        self.assertEqual(tree(self.proj), before)
        self.installed("--with-omp-rules")
        code, again = self.cli("install", "--target", self.proj, "--with-omp-rules")
        self.assertEqual((code, again["verdict"]), (0, "unchanged"))
        self.assertEqual(self.cli("install", "--target", self.proj)[1]["verdict"], "unchanged")  # options are additive
        code, ver = self.cli("verify", "--target", self.proj)
        self.assertEqual((code, ver["verdict"]), (0, "pass"), ver)
        self.assertEqual(os.listdir(self.home), [])

    def test_conflict_refuses_everything_and_preserves_user_files(self):
        os.makedirs(os.path.join(self.proj, ".omp", "rules"))
        mine = os.path.join(self.proj, ".omp", "rules", "test-guard.md")
        with open(mine, "w") as f:
            f.write("MINE")
        before = tree(self.proj)
        code, out = self.cli("install", "--target", self.proj, "--with-omp-rules")
        self.assertEqual((code, out["verdict"]), (2, "refused"))
        self.assertIn("test-guard.md", out["error"])
        self.assertEqual(tree(self.proj), before)

    def test_unsafe_targets_are_refused(self):
        plain = os.path.join(self.d, "plain")
        os.makedirs(plain)
        for target in ("/", self.home, os.path.join(self.proj, ".git"), ROOT, plain, os.path.join(self.d, "absent")):
            with self.subTest(target=target):
                code, out = self.cli("install", "--target", target)
                self.assertEqual((code, out["verdict"]), (2, "refused"), out)
        self.assertEqual(os.listdir(plain), [])

    def test_missing_input_is_exit_3_and_writes_nothing(self):
        before = tree(self.proj)
        code, out = self.cli("install", "--target", self.proj, POLICY_DIR=os.path.join(self.d, "nope"))
        self.assertEqual((code, out["verdict"]), (3, "missing_prerequisite"))
        self.assertEqual(tree(self.proj), before)

    def test_uninstall_removes_only_unmodified_entries(self):
        self.installed("--with-omp-rules")
        wrapper = os.path.join(self.proj, ".conductor-orca", "bin", "pick")
        with open(wrapper, "a") as f:
            f.write("# user edit\n")
        self.assertEqual(self.cli("verify", "--target", self.proj)[0], 1)
        code, out = self.cli("uninstall", "--target", self.proj)
        self.assertEqual((code, out["verdict"]), (4, "partial"))
        self.assertTrue(os.path.exists(wrapper))
        os.unlink(wrapper)
        self.assertEqual(self.cli("uninstall", "--target", self.proj)[0], 0)
        self.assertEqual(set(tree(self.proj)), {"notes.txt", ".omp", ".omp/rules"})  # shared dirs are never removed

    def test_installed_wrapper_runs_a_synthetic_task_end_to_end(self):
        self.installed()
        r = self.gate("report-check", os.path.join(FIX, "worker-report.json"), os.path.join(FIX, "task-spec.yaml"))
        self.assertEqual((r.returncode, json.loads(r.stdout)["verdict"]), (0, "pass"), r.stderr)
        r = self.gate("ledger-append", os.path.join(FIX, "ledger-record.json"),
                      POLICY_DIR=None, OMP_CONFIG=None)  # inputs come from the install, not the caller
        self.assertEqual(r.returncode, 0, r.stderr)
        ledger = os.path.join(self.proj, ".conductor-orca", "state", "orca-ledger.jsonl")
        with open(ledger) as f:
            self.assertEqual(len(f.read().splitlines()), 1)
        r = self.gate("policy-check", "--json", POLICY_DIR=None, OMP_CONFIG=None)
        self.assertEqual((r.returncode, json.loads(r.stdout)["verdict"]), (0, "pass"), r.stderr)
        self.assertEqual(os.listdir(self.home), [])


class ShellInjectionTest(Base):
    """Input paths are data. Benign control: `echo` stands in for a command; if it ever ran, its output would
    appear in the path the installed gate reports."""

    def test_paths_with_shell_syntax_and_spaces_are_literal(self):
        weird = os.path.join(self.d, "po licy $(echo expanded) `echo expanded` 'q\" ;&|")
        shutil.copytree(os.path.join(FIX, "policy"), weird)
        proj = os.path.join(self.d, "my proj $(echo expanded)")
        os.makedirs(proj)
        subprocess.run(["git", "init", "-q", proj], check=True)
        code, out = self.cli("install", "--target", proj, "--policy-dir", weird)
        self.assertEqual((code, out["verdict"]), (0, "installed"), out)
        r = self.gate("policy-check", "--json", project=proj, POLICY_DIR=None)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(r.stdout)["policy_dir"], weird)
        self.assertEqual(self.cli("verify", "--target", proj)[0], 0)

    def test_wrappers_carry_no_input_paths(self):
        weird = os.path.join(self.d, "po licy")
        shutil.copytree(os.path.join(FIX, "policy"), weird)
        self.installed()
        before = {n: digest(os.path.join(self.proj, ".conductor-orca", "bin", n)) for n in os.listdir(
            os.path.join(self.proj, ".conductor-orca", "bin"))}
        text = open(os.path.join(self.proj, ".conductor-orca", "bin", "pick")).read()
        for needle in (FIX, self.d, ROOT, "POLICY_DIR"):
            self.assertNotIn(needle, text)
        code, out = self.cli("install", "--target", self.proj, "--policy-dir", weird)
        self.assertEqual((code, out["verdict"]), (0, "installed"), out)
        after = {n: digest(os.path.join(self.proj, ".conductor-orca", "bin", n)) for n in before}
        self.assertEqual(before, after)  # a different input changes data, never the executable text

    def test_pre_push_hook_treats_profile_and_paths_as_data(self):
        from conductor_orca import alias
        guard, wt, profile = "/tmp/a b/$(echo expanded)/alias-guard", "/tmp/w `echo expanded` 'x\"", "pro $(echo expanded)"
        script = alias.render_hook(profile, guard, wt).replace("exec ", "printf '%s\\n' ", 1)
        path = os.path.join(self.d, "hook.sh")
        with open(path, "w") as f:
            f.write(script)
        r = subprocess.run(["/bin/sh", path, "remote", "url"], env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True)
        self.assertEqual(r.stdout.splitlines(), [guard, profile, wt, "--pre-push", "remote", "url"], r.stderr)


class IntegrityBeforeExecutionTest(Base):
    def tamper(self, name="policy-check"):
        marker = os.path.join(self.d, "executed-marker")
        path = os.path.join(self.proj, ".conductor-orca", "bin", name)
        with open(path) as f:
            lines = f.read().splitlines(True)
        lines.insert(1, ": > '%s'\n" % marker)  # spy: records execution, does nothing else
        with open(path, "w") as f:
            f.writelines(lines)
        return marker

    def test_verify_and_detect_never_run_a_modified_wrapper(self):
        self.installed()
        marker = self.tamper()
        code, out = self.cli("verify", "--target", self.proj, "--live")
        self.assertEqual((code, out["verdict"]), (1, "fail"))
        self.assertFalse(os.path.exists(marker), "verify executed a wrapper whose hash was rejected")
        code, out = self.cli("detect", "--target", self.proj)
        self.assertFalse(os.path.exists(marker), "detect executed a wrapper whose hash was rejected")
        self.assertNotIn(out["components"]["toolkit"]["level"], ("usable", "proven"))
        code, out = self.cli("detect", "--target", self.proj, "--probe", "--profile", "personal")
        self.assertFalse(os.path.exists(marker), "detect --probe executed a wrapper whose hash was rejected")

    def test_dangling_or_redirected_toolkit_link_blocks_execution(self):
        self.installed()
        marker = os.path.join(self.d, "decoy-ran")
        os.makedirs(os.path.join(self.d, "decoy", "conductor_orca"))
        with open(os.path.join(self.d, "decoy", "conductor_orca", "launch.py"), "w") as f:
            f.write("open(%r, 'w').close()\n" % marker)  # spy: records execution only
        link = os.path.join(self.proj, ".conductor-orca", "toolkit")
        os.unlink(link)
        os.symlink(os.path.join(self.d, "decoy"), link)
        for args in (("verify",), ("verify", "--live"), ("detect", "--probe", "--profile", "personal")):
            code, out = self.cli(*args, "--target", self.proj)
            self.assertFalse(os.path.exists(marker), args)
        self.assertEqual(self.cli("verify", "--target", self.proj)[0], 1)


class ManifestAuthorityTest(Base):
    """The manifest is repository-writable data; it must not authorize deletion or ownership by itself."""

    def test_unowned_or_unhashed_entries_are_refused_everywhere(self):
        self.installed("--with-omp-rules")
        victim = os.path.join(self.proj, "user-owned.txt")
        with open(victim, "w") as f:
            f.write("keep")
        digest_ok = hashlib.sha256(b"keep").hexdigest()
        bad = [{"path": "user-owned.txt", "kind": "file", "created": False},
               {"path": "user-owned.txt", "kind": "file", "created": True, "sha256": digest_ok},
               {"path": ".git/config", "kind": "file", "created": True, "sha256": "0" * 64},
               {"path": ".omp/rules/../../user-owned.txt", "kind": "symlink", "target": "x", "created": True},
               {"path": ".conductor-orca/state/orca-ledger.jsonl", "kind": "file", "created": True, "sha256": "0" * 64},
               {"path": ".conductor-orca/manifest.json", "kind": "file", "created": True, "sha256": "0" * 64},
               {"path": "notes.txt", "kind": "dir", "created": True}]
        with open(self.manifest_path()) as f:
            good = f.read()
        for entry in bad:
            for key in ("entries", "next"):
                with self.subTest(entry=entry["path"], where=key, kind=entry["kind"]):
                    m = json.loads(good)
                    if key == "entries":
                        m["entries"].append(entry)
                    else:
                        m["status"] = "pending"
                        m["next"] = {k: m[k] for k in ("toolkit", "inputs", "options")}
                        m["next"]["entries"] = m["entries"] + [entry]
                    with open(self.manifest_path(), "w") as f:
                        json.dump(m, f)
                    for verb in ("uninstall", "install", "verify"):
                        code, out = self.cli(verb, "--target", self.proj)
                        self.assertEqual((code, out["verdict"]), (2, "refused"), (verb, out))
                    with open(victim) as f:
                        self.assertEqual(f.read(), "keep")
                    self.assertTrue(os.path.exists(os.path.join(self.proj, ".git", "config")))
        with open(self.manifest_path(), "w") as f:
            f.write(good)
        self.assertEqual(self.cli("verify", "--target", self.proj)[0], 0)
        self.assertEqual(self.cli("uninstall", "--target", self.proj)[0], 0)
        with open(victim) as f:
            self.assertEqual(f.read(), "keep")

    def test_tampered_manifest_cannot_escape_target(self):
        self.installed()
        self.edit_manifest(lambda m: m["entries"].append(
            {"path": "../evil", "kind": "file", "sha256": "0" * 64, "created": True}))
        for verb in ("install", "uninstall", "verify"):
            with self.subTest(verb=verb):
                code, out = self.cli(verb, "--target", self.proj)
                self.assertEqual((code, out["verdict"]), (2, "refused"), out)


class InterruptionTest(Base):
    def failing_materialize(self, nth):
        real, calls = install._materialize, []

        def spy(target, ent):
            calls.append(ent["path"])
            if len(calls) == nth:
                raise OSError("injected failure")
            return real(target, ent)
        return mock.patch.object(install, "_materialize", spy)

    def test_interrupted_install_is_completed_by_rerun(self):
        self.cli("install", "--target", self.proj, "--with-omp-rules")
        path = os.path.join(self.proj, ".conductor-orca", "manifest.json")
        with open(path) as f:
            manifest = json.load(f)
        manifest["status"] = "pending"
        with open(path, "w") as f:
            json.dump(manifest, f)
        os.unlink(os.path.join(self.proj, ".conductor-orca", "bin", "pick"))
        self.assertEqual(self.cli("verify", "--target", self.proj)[0], 1)
        self.assertEqual(self.cli("install", "--target", self.proj)[1]["verdict"], "installed")
        self.assertEqual(self.cli("verify", "--target", self.proj)[0], 0)

    def failing_materialize_at(self, rel_path):
        real = install._materialize

        def spy(target, ent):
            if ent["path"] == rel_path:
                raise OSError("injected failure")
            return real(target, ent)
        return mock.patch.object(install, "_materialize", spy)

    def test_interrupted_update_keeps_old_state_working_and_rerun_finishes(self):
        self.installed()
        other = os.path.join(self.d, "omp-other.yml")
        shutil.copy(os.path.join(FIX, "omp.yml"), other)
        args = ("install", "--target", self.proj, "--with-omp-rules", "--omp-config", other)
        with self.failing_materialize(2):
            code, out = self.inproc(*args)
        self.assertEqual((code, out["verdict"]), (5, "interrupted"), out)
        r = self.gate("policy-check", "--json", OMP_CONFIG=None)
        self.assertEqual((r.returncode, json.loads(r.stdout)["verdict"]), (0, "pass"), r.stdout + r.stderr)
        self.assertEqual(self.cli("verify", "--target", self.proj)[0], 1)  # pending is reported, not hidden
        code, out = self.cli(*args)
        self.assertEqual((code, out["verdict"]), (0, "installed"), out)
        self.assertEqual(self.cli("verify", "--target", self.proj)[0], 0)
        with open(self.manifest_path()) as f:
            self.assertEqual(json.load(f)["inputs"]["omp_config"], other)

    def test_interrupted_first_install_is_not_runnable_then_completes(self):
        with self.failing_materialize_at(".conductor-orca/bin/alias-guard"):  # two wrappers exist, config.json does not
            code, out = self.inproc("install", "--target", self.proj, "--with-omp-rules")
        self.assertEqual((code, out["verdict"]), (5, "interrupted"), out)
        self.assertTrue(os.path.exists(os.path.join(self.proj, ".conductor-orca", "bin", "policy-check")))
        r = self.gate("policy-check", "--json", POLICY_DIR=None)
        self.assertNotEqual(r.returncode, 0)  # refuses instead of guessing half-installed inputs
        code, out = self.cli("install", "--target", self.proj, "--with-omp-rules")
        self.assertEqual((code, out["verdict"]), (0, "installed"), out)
        self.assertEqual(self.cli("verify", "--target", self.proj)[0], 0)

    def test_rollback_after_interruption_removes_only_what_was_created(self):
        with self.failing_materialize(5):
            self.inproc("install", "--target", self.proj, "--with-omp-rules")
        with open(os.path.join(self.proj, "notes.txt"), "a") as f:
            f.write("!")
        code, out = self.cli("uninstall", "--target", self.proj)
        self.assertEqual((code, out["verdict"]), (0, "uninstalled"), out)
        self.assertEqual(set(tree(self.proj)), {"notes.txt", ".omp", ".omp/rules"})


class ClaimsTest(Base):
    def test_verify_separates_fixture_gate_logic_from_real_routing_dependencies(self):
        self.installed()
        code, out = self.cli("verify", "--target", self.proj, CONDUCTOR=os.path.join(self.d, "missing.py"))
        self.assertEqual((code, out["verdict"]), (0, "pass"))
        self.assertFalse(out["routing"]["ready"])
        self.assertTrue(all(c["name"].startswith(("fixture:", "manifest", "entries", "toolkit")) for c in out["checks"]))
        code, out = self.cli("verify", "--target", self.proj, "--require-routing", CONDUCTOR=os.path.join(self.d, "missing.py"))
        self.assertEqual((code, out["verdict"]), (1, "fail"))
        failed = {c["name"] for c in out["checks"] if not c["ok"]}
        self.assertEqual(failed, {"routing:conductor.py", "routing:orca", "routing:omp"})

    def test_installed_routing_task_with_declared_dependencies(self):
        self.installed()
        code, out = self.cli("verify", "--target", self.proj, "--require-routing", "--profile", "personal", "--rehearsal", **FAKE_DEPS)
        self.assertEqual((code, out["verdict"]), (0, "pass"), out)
        self.assertFalse(out["routing"]["ready"])  # fixture stand-ins validate decision logic only
        self.assertTrue(out["routing"]["rehearsal_passed"])
        self.assertIn("routing:installed-pick", {c["name"] for c in out["checks"]})
        r = self.gate("pick", "personal", "implement", "--json", **FAKE_DEPS)
        self.assertEqual(json.loads(r.stdout)["selector"], "anthropic/claude-sonnet-5-5:high", r.stderr)

    def test_detect_levels_follow_evidence_and_require_gates_exit(self):
        code, out = self.cli("detect", "--target", self.proj)
        self.assertEqual(code, 0)
        self.assertEqual(out["components"]["toolkit"]["level"], "available")
        self.assertEqual(out["components"]["policy"]["level"], "configured")
        self.assertEqual(out["components"]["orca"]["level"], "absent")  # not on this PATH
        self.assertEqual(out["components"]["routing"]["level"], "absent")
        self.installed()
        code, out = self.cli("detect", "--target", self.proj, "--require", "toolkit:usable")
        self.assertEqual((code, out["components"]["toolkit"]["level"]), (0, "usable"))
        code, out = self.cli("detect", "--target", self.proj, "--require", "orca:proven")
        self.assertEqual((code, out["requirements_unmet"]), (1, ["orca:proven: have absent"]))

    def run_detect(self, responses, dispatch, **flags):
        """detect with every external command and HTTP response mocked; nothing real is contacted."""
        if not os.path.exists(self.manifest_path()):
            self.installed()

        real_run = install._run

        def fake_run(cmd, cwd=None, env=None, timeout=20):
            if cmd[0] == "git":
                return real_run(cmd, cwd=cwd, env=env, timeout=timeout)
            key = " ".join([os.path.basename(cmd[0])] + list(cmd[1:3]))
            for prefix, reply in responses.items():
                if key.startswith(prefix):
                    return reply
            return 1, "unmocked: " + key
        gets = {"/healthz": (200, "ok"), "/v1/projects": (200, json.dumps({"data": [{"name": "conductor-personal"}]}))}
        args = ["detect", "--target", self.proj, "--probe", "--profile", "personal"]
        if dispatch:
            args += ["--dispatch", "ctx_x"]
        with mock.patch.object(install, "_run", fake_run), mock.patch.object(install, "smoke", lambda d: []), \
                mock.patch.object(install, "_port_open", lambda p: True), \
                mock.patch.object(install, "_get", lambda url: gets[url.replace(install.PHOENIX, "")]), \
                mock.patch.object(install.shutil, "which", lambda n: "/mock/" + os.path.basename(n)):
            code, out = self.inproc(*args)
        return out["components"]

    def responses(self, state="succeeded", worktree=None, agent="omp"):
        wt = worktree or self.proj
        worker = {"result": {"worker": {"worktreeId": "repo::" + wt, "state": state,
                                        "startOptions": {"launch": {"effective": {"agent": agent}}}}}}
        status = {"ok": True, "result": {"runtime": {"reachable": True}}}
        return {"orca --version": (0, "1.0"), "omp --version": (0, "1.0"),
                "orca status --json": (0, json.dumps(status)),
                "orca worktree current": (0, json.dumps({"ok": True, "result": {"worktree": {"path": self.proj}}})),
                "orca orchestration worker-list": (0, json.dumps({"ok": True, "result": {"workers": []}})),
                "orca orchestration worker-show": (0, json.dumps(dict(worker, ok=True))),
                "omp ttsr list": (0, "[]"),
                "docker compose -f": (0, "a\nb\n")}

    # E. a null worktree does not count as registered
    def test_null_worktree_does_not_satisfy_worktree_registered(self):
        responses = self.responses()
        responses["orca worktree current"] = (0, json.dumps({"ok": True, "result": {"worktree": None}}))
        comps = self.run_detect(responses, dispatch=True)
        rows = {r["check"]: r for r in comps["orca"]["checks"]}
        self.assertFalse(rows["worktree_registered"]["ok"], rows["worktree_registered"])
        self.assertNotEqual(comps["orca"]["level"], "proven")

    def test_dispatch_for_another_worktree_or_a_failed_run_does_not_prove_orca(self):
        for label, kw in (("other worktree", {"worktree": os.path.join(self.d, "elsewhere")}), ("failed", {"state": "failed"})):
            with self.subTest(label):
                comps = self.run_detect(self.responses(**kw), dispatch=True)
                self.assertEqual(comps["orca"]["level"], "usable")

    def test_matching_succeeded_dispatch_proves_orca_but_nothing_proves_omp_or_phoenix(self):
        comps = self.run_detect(self.responses(), dispatch=True)
        self.assertEqual(comps["orca"]["level"], "proven")
        self.assertEqual(comps["omp_adapter"]["level"], "usable")
        self.assertEqual(comps["phoenix"]["level"], "usable")
        listed = [c for c in comps["phoenix"]["checks"] if c["check"] == "project_listed"][0]
        self.assertTrue(listed["info"] and listed["level"] == "usable")


class RereviewFindingsTest(Base):
    """Regression tests for the second independent review. Every filesystem fixture is disposable and benign."""

    def forge(self, entry, under="entries"):
        def edit(m):
            if under == "next":
                m["status"] = "pending"
                m["next"] = {k: m[k] for k in ("toolkit", "inputs", "options")}
                m["next"]["entries"] = m["entries"] + [entry]
            else:
                m["entries"].append(entry)
        self.edit_manifest(edit)

    # A. ownership of removable links and directories comes from toolkit ground truth, not from the manifest
    def test_forged_manifest_cannot_remove_a_user_owned_rule_link(self):
        self.installed("--with-omp-rules")
        mine = os.path.join(self.proj, ".omp", "rules", "mine.md")
        user_target = os.path.join(self.d, "elsewhere", "mine.md")  # same basename: the old check accepted this
        os.symlink(user_target, mine)
        for under in ("entries", "next"):
            with self.subTest(under=under):
                self.forge({"path": ".omp/rules/mine.md", "kind": "symlink", "target": user_target, "created": True}, under)
                code, out = self.cli("uninstall", "--target", self.proj)
                self.assertEqual((code, out["verdict"]), (2, "refused"), out)
                self.assertTrue(os.path.islink(mine))
        # reset the forged manifest by reinstalling a pristine tree
        self.cli("uninstall", "--target", self.proj)

    def test_rule_link_must_point_at_an_existing_toolkit_rule(self):
        self.installed("--with-omp-rules")
        for target in (os.path.join(ROOT, "rules", "ttsr", "absent-rule.md"), os.path.join(self.d, "elsewhere", "test-guard.md"),
                       os.path.join(ROOT, "rules", "ttsr", "..", "ttsr", "test-guard.md")):
            with self.subTest(target=target):
                self.forge({"path": ".omp/rules/test-guard.md", "kind": "symlink", "target": target, "created": True})
                code, out = self.cli("uninstall", "--target", self.proj)
                self.assertEqual((code, out["verdict"]), (2, "refused"), out)
                self.edit_manifest(lambda m: m["entries"].pop())

    def test_forged_created_flag_cannot_remove_user_owned_empty_directories(self):
        os.makedirs(os.path.join(self.proj, ".omp", "rules"))  # user's own, empty, pre-existing
        self.installed()  # without rules: .omp is never part of this install
        self.forge({"path": ".omp/rules", "kind": "dir", "created": True, "identity": "1:1"})
        self.forge({"path": ".omp", "kind": "dir", "created": True})
        code, out = self.cli("uninstall", "--target", self.proj)
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.isdir(os.path.join(self.proj, ".omp", "rules")))
        self.assertTrue(os.path.isdir(os.path.join(self.proj, ".omp")))

    def test_preexisting_empty_omp_directories_survive_a_rules_install_and_uninstall(self):
        os.makedirs(os.path.join(self.proj, ".omp", "rules"))
        self.installed("--with-omp-rules")
        code, out = self.cli("uninstall", "--target", self.proj)
        self.assertEqual((code, out["verdict"]), (0, "uninstalled"), out)
        self.assertTrue(os.path.isdir(os.path.join(self.proj, ".omp", "rules")))
        self.assertEqual(os.listdir(os.path.join(self.proj, ".omp", "rules")), [])

    def test_shared_omp_directories_are_reported_kept_even_when_the_installer_made_them(self):
        self.installed("--with-omp-rules")
        code, out = self.cli("uninstall", "--target", self.proj)
        self.assertEqual(code, 0, out)
        self.assertEqual({k["path"] for k in out["kept"]}, {".omp/", ".omp/rules/"})
        self.assertEqual(os.listdir(os.path.join(self.proj, ".omp", "rules")), [])
        self.assertFalse(os.path.exists(os.path.join(self.proj, ".conductor-orca")))

    # B. fixture stand-ins are never reported as real routing
    def routing(self, **env):
        self.installed()
        return self.cli("verify", "--target", self.proj, "--require-routing", "--profile", "personal", **env)

    def test_fixture_dependencies_are_marked_and_never_reported_ready(self):
        code, out = self.routing(**FAKE_DEPS)
        self.assertFalse(out["routing"]["ready"], out["routing"])
        self.assertEqual(out["routing"]["mode"], "rehearsal")
        for name in ("conductor.py", "orca", "omp"):
            dep = out["routing"]["dependencies"][name]
            self.assertTrue(dep["overridden"] and dep["fixture"], dep)
            self.assertTrue(os.path.isabs(dep["path"]))
        self.assertEqual(code, 1)

    def test_rehearsal_flag_allows_fixture_run_but_stays_labelled_not_real(self):
        self.installed()
        code, out = self.cli("verify", "--target", self.proj, "--require-routing", "--profile", "personal", "--rehearsal", **FAKE_DEPS)
        self.assertEqual(code, 0, out)
        self.assertEqual((out["routing"]["mode"], out["routing"]["ready"]), ("rehearsal", False))
        self.assertEqual(out["routing"]["task"], "ran")
        self.assertTrue(out["routing"]["rehearsal_passed"])

    def test_environment_override_outside_fixtures_is_flagged_and_not_ready_without_rehearsal(self):
        decoy = os.path.join(self.d, "decoy-orca")
        shutil.copy(FAKE_DEPS["ORCA"], decoy)
        os.chmod(decoy, 0o755)
        code, out = self.routing(CONDUCTOR=FAKE_DEPS["CONDUCTOR"], ORCA=decoy, OMP=FAKE_DEPS["OMP"])
        self.assertTrue(out["routing"]["dependencies"]["orca"]["overridden"])
        self.assertFalse(out["routing"]["ready"])
        self.assertEqual(out["routing"]["mode"], "rehearsal")

    def test_detect_never_reports_usable_routing_or_orca_from_overrides(self):
        self.installed()
        code, out = self.cli("detect", "--probe", "--target", self.proj, "--profile", "personal", **FAKE_DEPS)
        routing = out["components"]["routing"]
        self.assertNotIn(routing["level"], ("usable", "proven"), routing)
        rows = {r["check"]: r for r in routing["checks"]}
        self.assertTrue(rows["routing:conductor.py"]["override"])
        self.assertTrue(rows["routing:conductor.py"]["fixture"])
        self.assertTrue(os.path.isabs(rows["routing:conductor.py"]["path"]))
        self.assertIn("rehearsal", " ".join(r["detail"] for r in routing["checks"]).lower())

    def test_detect_fixture_omp_is_never_usable_and_never_executed_beyond_version(self):
        self.installed()
        code, out = self.cli("detect", "--probe", "--target", self.proj, "--profile", "personal", OMP=FAKE_DEPS["OMP"])
        omp = out["components"]["omp_adapter"]
        self.assertNotIn(omp["level"], ("usable", "proven"), omp)
        row = [r for r in omp["checks"] if r["check"] == "cli"][0]
        self.assertTrue(row["override"] and row["fixture"], row)
        self.assertIn("ttsr_list", {r["check"] for r in omp["checks"]})
        self.assertIsNone([r for r in omp["checks"] if r["check"] == "ttsr_list"][0]["ok"])

    def test_detect_orca_component_uses_the_same_resolution_as_routing(self):
        self.installed()
        code, out = self.cli("detect", "--probe", "--target", self.proj, "--profile", "personal", ORCA=FAKE_DEPS["ORCA"])
        orca = out["components"]["orca"]
        row = [r for r in orca["checks"] if r["check"] == "cli"][0]
        self.assertTrue(row["override"] and row["fixture"], row)
        self.assertEqual(orca["level"], "available")  # rehearsal binary: never configured or above

    def test_real_resolution_has_no_override_marker(self):
        bindir = os.path.join(self.d, "realbin")
        os.makedirs(bindir)
        for name in ("orca", "omp"):
            os.symlink(FAKE_DEPS["OMP"], os.path.join(bindir, name))
        self.installed()
        code, out = self.cli("verify", "--target", self.proj, "--require-routing", "--profile", "personal",
                             PATH=self.bindir + os.pathsep + bindir, CONDUCTOR=None)
        dep = out["routing"]["dependencies"]["orca"]
        self.assertFalse(dep["overridden"], dep)
        self.assertEqual(os.path.realpath(dep["path"]), os.path.realpath(FAKE_DEPS["OMP"]))

    def test_agents_guidance_does_not_imply_real_routing_from_fixtures(self):
        with open(os.path.join(ROOT, "AGENTS.md")) as f:
            text = f.read()
        self.assertIn("rehearsal", text)
        self.assertIn("mode", text)

    # C. a redirected state/ directory must not redirect gate writes
    def test_state_symlink_does_not_redirect_gate_writes(self):
        self.installed()
        outside = os.path.join(self.d, "outside")
        os.makedirs(outside)
        os.symlink(outside, os.path.join(self.proj, ".conductor-orca", "state"))
        r = self.gate("ledger-append", os.path.join(FIX, "ledger-record.json"))
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertEqual(os.listdir(outside), [])
        self.assertIn("state", r.stderr)

    def test_state_directory_is_created_privately_inside_the_install(self):
        self.installed()
        r = self.gate("ledger-append", os.path.join(FIX, "ledger-record.json"))
        self.assertEqual(r.returncode, 0, r.stderr)
        state = os.path.join(self.proj, ".conductor-orca", "state")
        self.assertTrue(os.path.isdir(state) and not os.path.islink(state))

    # D. protected directory refusal on case-insensitive filesystems
    def test_protected_home_directories_are_matched_case_insensitively(self):
        for i, name in enumerate((".SSH", ".Gnupg", ".OMP", "library")):
            with self.subTest(name=name):
                target = os.path.join(self.home, name, "proj%d" % i)
                os.makedirs(target)
                subprocess.run(["git", "init", "-q", target], check=True)
                code, out = self.cli("plan", "--target", target)
                self.assertEqual((code, out["verdict"]), (2, "refused"), out)

    # F. messages that name what actually happened
    def test_failure_before_any_write_is_not_reported_as_pending(self):
        with mock.patch.object(install, "_write_manifest", side_effect=OSError("injected")):
            code, out = self.inproc("install", "--target", self.proj)
        self.assertEqual(code, 5, out)
        self.assertNotIn("pending", out["recovery"].lower())
        self.assertEqual(set(tree(self.proj)), {"notes.txt"})

    def test_plan_reports_the_manifest_write_and_the_count_it_documents(self):
        code, out = self.cli("plan", "--target", self.proj, "--with-omp-rules")
        self.assertEqual(code, 0)
        self.assertEqual(len(out["actions"]), 19)
        self.assertEqual(out["manifest_write"], ".conductor-orca/manifest.json")
        with open(os.path.join(ROOT, "docs", "install.md")) as f:
            self.assertIn("19 file/link/directory entries plus the manifest", f.read())


class DefaultsTest(Base):
    def test_public_sources_carry_no_owner_specific_home_paths(self):
        offenders = []
        for rel in ("conductor_orca/common.py", "conductor_orca/install.py", "conductor_orca/launch.py", "docs/install.md",
                    "AGENTS.md"):
            with open(os.path.join(ROOT, rel)) as f:
                text = f.read()
            for needle in ("/Users/", "/home/"):
                if needle in text:
                    offenders.append((rel, needle))
        self.assertEqual(offenders, [])

    def test_default_locations_resolve_under_home_when_no_variable_is_set(self):
        from conductor_orca import common
        with mock.patch.dict(os.environ, {"HOME": "/home/x"}, clear=True), mock.patch.object(common, "HOME", "/home/x"):
            self.assertEqual(common.policy_dir(), "/home/x/.conductor/policy")
            self.assertEqual(common.conductor_path(), "/home/x/.conductor/conductor.py")


class DefaultEnvironmentSideEffectsTest(Base):
    """Run in the default environment: no PYTHONDONTWRITEBYTECODE, no env tweaks, on a copy of the toolkit."""

    def setUp(self):
        super().setUp()
        self.tk = os.path.join(self.d, "toolkit")
        shutil.copytree(ROOT, self.tk, ignore=shutil.ignore_patterns("__pycache__", ".git"))
        sh(["git", "init", "-q"], self.tk)
        sh(["git", "add", "-A"], self.tk)  # disposable copy, never the shared worktree
        sh(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "x"], self.tk)

    def snapshot(self):
        return (tree(self.tk, skip=()), digest(os.path.join(self.tk, ".git", "index")), tree(self.proj, skip=()),
                tree(self.home))

    def test_plan_leaves_toolkit_target_and_home_unchanged(self):
        # a stat-dirty tracked file makes plain `git status` rewrite .git/index; the installer must not
        os.utime(os.path.join(self.tk, "AGENTS.md"), (1, 1))
        before = self.snapshot()
        code, out = self.cli("plan", "--target", self.proj, "--with-omp-rules", toolkit=self.tk)
        self.assertEqual((code, out["verdict"]), (0, "planned"))
        after = self.snapshot()
        self.assertEqual(after, before)
        self.assertEqual([p for p in after[0] if "__pycache__" in p or p.endswith(".pyc")], [])

    def test_install_verify_detect_never_write_bytecode_into_the_toolkit(self):
        self.assertEqual(self.cli("install", "--target", self.proj, toolkit=self.tk)[0], 0)
        self.assertEqual(self.cli("verify", "--target", self.proj, "--live", toolkit=self.tk)[0], 0)
        self.assertEqual(self.cli("detect", "--target", self.proj, "--probe", "--profile", "personal", toolkit=self.tk)[0], 0)
        r = self.gate("policy-check", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        found = [os.path.join(b, f) for b, _, fs in os.walk(self.tk) for f in fs if f.endswith(".pyc")]
        self.assertEqual(found, [])
        self.assertEqual(os.listdir(self.home), [])




class ThirdReviewTest(Base):
    """Uninstall authority, read-only verbs, fixture spelling and legacy installs. Disposable, benign filesystem fixtures."""

    def snapshot(self):
        return tree(self.proj, skip=()), tree(self.home)

    def forge_entry(self, entry):
        self.edit_manifest(lambda m: m["entries"].append(entry))

    def test_manifest_hash_of_a_user_revision_of_a_reserved_path_does_not_authorise_removal(self):
        self.installed()
        pick = os.path.join(self.proj, ".conductor-orca", "bin", "pick")
        with open(pick, "w") as f:
            f.write("# user revision\n")
        digest_user = digest(pick)
        self.edit_manifest(lambda m: [e.update(sha256=digest_user) for e in m["entries"] if e["path"].endswith("/bin/pick")])
        code, out = self.cli("uninstall", "--target", self.proj)
        self.assertEqual((code, out["verdict"]), (4, "partial"), out)
        with open(pick) as f:
            self.assertEqual(f.read(), "# user revision\n")

    def test_nonshipped_rule_link_named_in_the_manifest_is_kept(self):
        self.installed("--with-omp-rules")
        mine = os.path.join(self.proj, ".omp", "rules", "mine.md")
        target = os.path.join(ROOT, "rules", "ttsr", "mine.md")  # the spelling a removal would expect
        os.symlink(target, mine)
        self.forge_entry({"path": ".omp/rules/mine.md", "kind": "symlink", "target": target, "created": True})
        code, out = self.cli("uninstall", "--target", self.proj)
        self.assertEqual((code, out["verdict"]), (4, "partial"), out)
        self.assertTrue(os.path.islink(mine))
        self.assertEqual(os.readlink(mine), target)

    def test_a_user_edited_config_json_is_kept(self):
        self.installed()
        cfg = os.path.join(self.proj, ".conductor-orca", "config.json")
        with open(cfg, "a") as f:
            f.write("\n")
        code, out = self.cli("uninstall", "--target", self.proj)
        self.assertEqual(code, 4, out)
        self.assertTrue(os.path.exists(cfg))

    def test_cold_verify_and_detect_leave_the_target_untouched(self):
        self.installed()
        before = self.snapshot()
        for args in (("verify",), ("verify", "--live", "--profile", "personal"), ("detect", "--probe", "--profile", "personal")):
            with self.subTest(args=args):
                self.cli(*args, "--target", self.proj)
                self.assertEqual(self.snapshot(), before)
        self.assertFalse(os.path.exists(os.path.join(self.proj, ".conductor-orca", "state")))
        r = self.gate("policy-check", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.proj, ".conductor-orca", "state")))

    def test_state_is_created_only_by_a_gate_that_writes_it(self):
        self.installed()
        r = self.gate("ledger-append", os.path.join(FIX, "ledger-record.json"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(os.listdir(os.path.join(self.proj, ".conductor-orca", "state")), ["orca-ledger.jsonl"])

    def test_a_symlinked_default_ledger_leaf_is_refused_and_the_target_file_is_unchanged(self):
        self.installed()
        state = os.path.join(self.proj, ".conductor-orca", "state")
        os.makedirs(state)
        outside = os.path.join(self.d, "outside.jsonl")
        with open(outside, "w") as f:
            f.write("sentinel\n")
        os.symlink(outside, os.path.join(state, "orca-ledger.jsonl"))
        r = self.gate("ledger-append", os.path.join(FIX, "ledger-record.json"))
        self.assertEqual(r.returncode, 3, r.stderr)
        with open(outside) as f:
            self.assertEqual(f.read(), "sentinel\n")

    def test_a_fixture_executable_under_another_name_is_still_a_fixture(self):
        alias = os.path.join(self.d, "innocent-name")
        os.link(FAKE_DEPS["OMP"], alias)  # same file, no path in common with tests/fixtures
        self.assertTrue(install.resolve_dependency.__globals__["_is_fixture"](os.path.realpath(alias)))
        self.installed("--with-omp-rules")
        code, out = self.cli("verify", "--target", self.proj, "--omp", "--trust-override", OMP=alias)
        names = {c["name"]: c for c in out["checks"]}
        self.assertFalse(names["omp:rules"]["ok"], out)
        self.assertIn("not run", names["omp:rules"]["detail"])

    def test_verify_omp_does_not_run_a_fixture_omp_or_substitute_another(self):
        self.installed("--with-omp-rules")
        code, out = self.cli("verify", "--target", self.proj, "--omp", OMP=os.path.join(self.d, "missing-omp"))
        names = {c["name"]: c for c in out["checks"]}
        self.assertFalse(names["omp:rules"]["ok"], out)
        self.assertIn("not run", names["omp:rules"]["detail"])
        code, out = self.cli("verify", "--target", self.proj, "--omp", OMP=FAKE_DEPS["OMP"])
        self.assertFalse({c["name"]: c for c in out["checks"]}["omp:rules"]["ok"], out)

    def test_case_variant_spelling_of_a_fixture_is_a_fixture_on_a_case_insensitive_filesystem(self):
        variant = FAKE_DEPS["OMP"].replace("/fixtures/", "/FIXTURES/")
        if not os.path.exists(variant):
            self.skipTest("case-sensitive filesystem")
        self.assertTrue(install._is_fixture(variant))

    def test_install_made_by_the_previous_toolkit_without_directory_identity_still_verifies_and_uninstalls(self):
        self.installed("--with-omp-rules")

        def legacy(m):
            for e in m["entries"]:
                e.pop("identity", None)
        self.edit_manifest(legacy)
        self.assertEqual(self.cli("verify", "--target", self.proj)[0], 0)
        self.assertEqual(self.cli("install", "--target", self.proj, "--with-omp-rules")[1]["verdict"], "unchanged")
        code, out = self.cli("uninstall", "--target", self.proj)
        self.assertEqual((code, out["verdict"]), (0, "uninstalled"), out)
        self.assertFalse(os.path.exists(os.path.join(self.proj, ".conductor-orca")))

    def test_an_unchanged_plan_reports_no_manifest_write(self):
        self.installed()
        code, out = self.cli("plan", "--target", self.proj)
        self.assertEqual((code, out["verdict"], out["manifest_write"]), (0, "unchanged", None))


class FinalRoundTest(Base):
    """Config ownership, hard-linked state files, install-over-existing and lazy state. Every test builds its own
    disposable target and uses real file operations; nothing is reused between tests."""

    def config_path(self):
        return os.path.join(self.proj, ".conductor-orca", "config.json")

    def write_config(self, **values):
        base = {"schema_version": 1, "policy_dir": os.path.join(FIX, "policy"), "omp_config": os.path.join(FIX, "omp.yml")}
        base.update(values)
        with open(self.config_path(), "w") as f:  # exactly the installer's serialisation: only the values differ
            f.write(json.dumps(base, indent=2, sort_keys=True) + "\n")

    def state(self, *parts):
        return os.path.join(self.proj, ".conductor-orca", "state", *parts)

    # 1. config removal needs equality with what the installer wrote, not with the file's own values
    def test_user_edited_config_in_canonical_format_is_kept(self):
        self.installed()
        edited = os.path.join(self.d, "my-own-policy")
        self.write_config(policy_dir=edited)
        before = digest(self.config_path())
        code, out = self.cli("uninstall", "--target", self.proj)
        self.assertEqual((code, out["verdict"]), (4, "partial"), out)
        self.assertEqual(digest(self.config_path()), before)
        kept = {k["path"]: k["reason"] for k in out["kept"]}
        self.assertIn(".conductor-orca/config.json", kept)
        self.assertIn("delete it by hand", kept[".conductor-orca/config.json"])
        self.assertFalse(os.path.exists(os.path.join(self.proj, ".conductor-orca", "bin", "pick")))  # the rest is removed

    def test_config_with_a_relative_input_is_kept_even_if_the_manifest_agrees(self):
        self.installed()
        self.write_config(policy_dir="relative/policy")
        self.edit_manifest(lambda m: m["inputs"].update(policy_dir="relative/policy"))
        code, out = self.cli("uninstall", "--target", self.proj)
        self.assertEqual((code, out["verdict"]), (4, "partial"), out)
        self.assertTrue(os.path.exists(self.config_path()))

    def test_config_with_a_non_string_input_is_kept(self):
        self.installed()
        self.write_config(omp_config=7)
        code, out = self.cli("uninstall", "--target", self.proj)
        self.assertEqual((code, out["verdict"]), (4, "partial"), out)
        self.assertTrue(os.path.exists(self.config_path()))

    def test_unedited_config_is_removed(self):
        self.installed()
        code, out = self.cli("uninstall", "--target", self.proj)
        self.assertEqual((code, out["verdict"]), (0, "uninstalled"), out)
        self.assertEqual(set(tree(self.proj)), {"notes.txt"})

    def test_config_written_by_an_interrupted_update_is_still_removable(self):
        self.installed()
        other = os.path.join(self.d, "omp-other.yml")
        shutil.copy(os.path.join(FIX, "omp.yml"), other)
        real, calls = install._write_manifest, []

        def spy(target, manifest):
            calls.append(manifest["status"])
            if manifest["status"] == "complete":
                raise OSError("injected failure")
            return real(target, manifest)
        with mock.patch.object(install, "_write_manifest", spy):
            code, out = self.inproc("install", "--target", self.proj, "--omp-config", other)
        self.assertEqual((code, out["verdict"]), (5, "interrupted"), out)
        with open(self.config_path()) as f:
            self.assertEqual(json.load(f)["omp_config"], other)  # the new inputs reached disk, the manifest is pending
        code, out = self.cli("uninstall", "--target", self.proj)
        self.assertEqual((code, out["verdict"]), (0, "uninstalled"), out)
        self.assertEqual(set(tree(self.proj)), {"notes.txt"})

    # 3. install over an existing file is judged by canonical content too
    def test_a_noncanonical_wrapper_with_a_matching_manifest_digest_is_not_overwritten(self):
        self.installed()
        pick = os.path.join(self.proj, ".conductor-orca", "bin", "pick")
        with open(pick, "w") as f:
            f.write("# user revision\n")
        mine = digest(pick)
        self.edit_manifest(lambda m: [e.update(sha256=mine) for e in m["entries"] if e["path"].endswith("/bin/pick")])
        for verb in ("plan", "install"):
            code, out = self.cli(verb, "--target", self.proj)
            self.assertEqual((code, out["verdict"]), (2, "refused"), (verb, out))
        self.assertEqual(digest(pick), mine)

    def test_a_user_edited_config_is_not_overwritten_by_install(self):
        self.installed()
        self.write_config(policy_dir=os.path.join(self.d, "my-own-policy"))
        before = digest(self.config_path())
        code, out = self.cli("install", "--target", self.proj)
        self.assertEqual((code, out["verdict"]), (2, "refused"), out)
        self.assertEqual(digest(self.config_path()), before)

    def test_install_still_refreshes_a_toolkit_link_left_by_a_moved_checkout(self):
        self.installed()
        link = os.path.join(self.proj, ".conductor-orca", "toolkit")
        old = os.path.join(self.d, "old-checkout-location")
        os.unlink(link)
        os.symlink(old, link)
        self.edit_manifest(lambda m: [e.update(target=old) for e in m["entries"] if e["path"].endswith("/toolkit")])
        self.assertEqual(self.cli("verify", "--target", self.proj)[0], 1)
        code, out = self.cli("install", "--target", self.proj)
        self.assertEqual((code, out["verdict"]), (0, "installed"), out)
        self.assertEqual(os.readlink(link), ROOT)
        self.assertEqual(self.cli("verify", "--target", self.proj)[0], 0)

    # 2. default append targets that are not a single plain file are refused before the gate runs
    def prepare_state(self):
        self.installed()
        os.makedirs(self.state(), mode=0o700)

    def test_a_hard_linked_default_ledger_is_refused_and_the_other_name_is_unchanged(self):
        self.prepare_state()
        outside = os.path.join(self.d, "outside.jsonl")
        with open(outside, "w") as f:
            f.write("sentinel\n")
        os.link(outside, self.state("orca-ledger.jsonl"))
        r = self.gate("ledger-append", os.path.join(FIX, "ledger-record.json"))
        self.assertEqual(r.returncode, 3, r.stderr)
        with open(outside) as f:
            self.assertEqual(f.read(), "sentinel\n")

    def test_a_hard_linked_default_jev_log_is_refused_and_the_other_name_is_unchanged(self):
        self.prepare_state()
        outside = os.path.join(self.d, "outside.log")
        with open(outside, "w") as f:
            f.write("sentinel\n")
        os.link(outside, self.state("judge.log"))
        r = self.gate("jev-ask", "--questions", "{}")
        self.assertEqual(r.returncode, 3, r.stderr)
        with open(outside) as f:
            self.assertEqual(f.read(), "sentinel\n")

    def test_a_fifo_default_ledger_is_still_refused(self):
        self.prepare_state()
        os.mkfifo(self.state("orca-ledger.jsonl"))
        r = subprocess.run([os.path.join(self.proj, ".conductor-orca", "bin", "ledger-append"), os.path.join(FIX, "ledger-record.json")],
                           env=self.env(), capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 3, r.stderr)

    def test_a_symlinked_default_jev_log_is_still_refused(self):
        self.prepare_state()
        outside = os.path.join(self.d, "outside.log")
        with open(outside, "w") as f:
            f.write("sentinel\n")
        os.symlink(outside, self.state("judge.log"))
        r = self.gate("jev-ask", "--questions", "{}")
        self.assertEqual(r.returncode, 3, r.stderr)
        with open(outside) as f:
            self.assertEqual(f.read(), "sentinel\n")

    def test_a_caller_redirected_ledger_ignores_an_unsafe_default(self):
        self.prepare_state()
        os.mkfifo(self.state("orca-ledger.jsonl"))
        mine = os.path.join(self.d, "mine.jsonl")
        r = self.gate("ledger-append", os.path.join(FIX, "ledger-record.json"), ORCA_LEDGER=mine)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.isfile(mine))

    # 4. no state for invocations that write nothing; the state directory a real write creates is private
    def test_help_creates_no_state(self):
        self.installed()
        for tool in ("ledger-append", "jev-ask", "context-pack"):
            r = self.gate(tool, "--help")
            self.assertEqual(r.returncode, 0, (tool, r.stderr))
        self.assertFalse(os.path.exists(self.state()))

    def test_a_rejected_ledger_record_creates_no_state(self):
        self.installed()
        bad = os.path.join(self.d, "bad.json")
        with open(bad, "w") as f:
            f.write("{}")
        r = self.gate("ledger-append", bad)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(self.state()))

    def test_state_created_by_a_real_append_is_private(self):
        self.installed()
        r = self.gate("ledger-append", os.path.join(FIX, "ledger-record.json"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(os.stat(self.state()).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(self.state("orca-ledger.jsonl")).st_nlink, 1)


class TempWriteBoundaryTest(Base):
    """The install writes wrappers and links through a temporary file in the destination directory. A symlink planted at
    the old, predictable temporary name must never redirect that write (or its chmod) outside the install. Every path
    is a disposable synthetic fixture; the 'outside' files are scratch files this test creates."""

    def entry(self, kind="file"):
        if kind == "file":
            return {"path": ".conductor-orca/bin/pick", "kind": "file", "data": b"#!/bin/sh\n# synthetic\n"}
        return {"path": ".conductor-orca/toolkit", "kind": "symlink", "target": ROOT}

    def prepare(self, entry):
        parent = os.path.join(self.proj, os.path.dirname(entry["path"]))
        os.makedirs(parent)
        self.outside = os.path.join(self.d, "outside", "victim.txt")
        os.makedirs(os.path.dirname(self.outside))
        with open(self.outside, "w") as f:
            f.write("outside data\n")
        os.chmod(self.outside, 0o600)
        # the name the previous implementation used: .tmp-<pid>-<basename>
        self.planted = os.path.join(parent, ".tmp-%d-%s" % (os.getpid(), os.path.basename(entry["path"])))

    def outside_state(self):
        with open(self.outside) as f:
            return f.read(), os.stat(self.outside).st_mode & 0o777

    def test_a_symlink_planted_at_the_old_temporary_name_does_not_redirect_a_file_write_or_chmod(self):
        ent = self.entry()
        self.prepare(ent)
        os.symlink(self.outside, self.planted)
        install._materialize(self.proj, ent)
        self.assertEqual(self.outside_state(), ("outside data\n", 0o600))
        final = os.path.join(self.proj, ent["path"])
        with open(final, "rb") as f:
            self.assertEqual(f.read(), ent["data"])
        self.assertEqual(os.stat(final).st_mode & 0o777, 0o755)
        self.assertEqual(os.readlink(self.planted), self.outside)  # not ours: left exactly as found

    def test_a_dangling_symlink_planted_at_the_old_temporary_name_creates_nothing_outside(self):
        ent = self.entry()
        self.prepare(ent)
        missing = os.path.join(self.d, "outside", "would-be-created.txt")
        os.symlink(missing, self.planted)
        install._materialize(self.proj, ent)
        self.assertFalse(os.path.lexists(missing))
        self.assertEqual(self.outside_state(), ("outside data\n", 0o600))

    def test_a_link_entry_is_installed_even_when_the_old_temporary_name_is_occupied(self):
        ent = self.entry("symlink")
        self.prepare(ent)
        os.symlink(self.outside, self.planted)
        install._materialize(self.proj, ent)
        self.assertEqual(os.readlink(os.path.join(self.proj, ent["path"])), ROOT)
        self.assertEqual(self.outside_state(), ("outside data\n", 0o600))

    def test_final_file_mode_does_not_depend_on_the_umask(self):
        ent = self.entry()
        self.prepare(ent)
        old = os.umask(0o077)
        try:
            install._materialize(self.proj, ent)
        finally:
            os.umask(old)
        self.assertEqual(os.stat(os.path.join(self.proj, ent["path"])).st_mode & 0o777, 0o755)

    def test_a_failed_replace_leaves_no_temporary_file_and_nothing_outside_changed(self):
        ent = self.entry()
        self.prepare(ent)
        os.symlink(self.outside, self.planted)
        before = set(os.listdir(os.path.dirname(self.planted)))
        with mock.patch.object(install.os, "replace", side_effect=OSError("injected failure")):
            with self.assertRaises(OSError):
                install._materialize(self.proj, ent)
        self.assertEqual(set(os.listdir(os.path.dirname(self.planted))), before)  # only the planted link remains
        self.assertFalse(os.path.exists(os.path.join(self.proj, ent["path"])))
        self.assertEqual(self.outside_state(), ("outside data\n", 0o600))

    def test_a_full_install_with_a_planted_link_in_bin_writes_nothing_outside(self):
        os.makedirs(os.path.join(self.proj, ".conductor-orca", "bin"))
        outside = os.path.join(self.d, "outside-bin-victim")
        with open(outside, "w") as f:
            f.write("keep\n")
        os.chmod(outside, 0o600)
        for tool in install.TOOLS:  # same pid as the in-process install below
            os.symlink(outside, os.path.join(self.proj, ".conductor-orca", "bin", ".tmp-%d-%s" % (os.getpid(), tool)))
        code, out = self.inproc("install", "--target", self.proj)
        self.assertEqual((code, out["verdict"]), (0, "installed"), out)
        with open(outside) as f:
            self.assertEqual(f.read(), "keep\n")
        self.assertEqual(os.stat(outside).st_mode & 0o777, 0o600)
        self.assertEqual(self.cli("verify", "--target", self.proj)[0], 0)


class ZeroLimitsInstalledTest(Base):
    """A policy that sets both worker limits to 0 (the supported unlimited setting) must pass the installed gate."""

    def zero_policy(self):
        policy = os.path.join(self.d, "zero-policy")
        shutil.copytree(os.path.join(FIX, "policy"), policy)
        path = os.path.join(policy, "providers.json")
        with open(path) as f:
            providers = json.load(f)
        providers["limits"] = {"max_workers_total": 0, "max_workers_per_provider": 0}
        with open(path, "w") as f:
            json.dump(providers, f)
        return policy

    def test_installed_policy_check_accepts_zero_limits(self):
        policy = self.zero_policy()
        code, out = self.cli("install", "--target", self.proj, "--policy-dir", policy)
        self.assertEqual((code, out["verdict"]), (0, "installed"), out)
        r = self.gate("policy-check", "--json", POLICY_DIR=None)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(r.stdout)["verdict"], "pass")

    def test_installed_policy_check_still_rejects_a_negative_limit(self):
        policy = self.zero_policy()
        path = os.path.join(policy, "providers.json")
        with open(path) as f:
            providers = json.load(f)
        providers["limits"]["max_workers_total"] = -1
        with open(path, "w") as f:
            json.dump(providers, f)
        self.assertEqual(self.cli("install", "--target", self.proj, "--policy-dir", policy)[0], 0)
        r = self.gate("policy-check", "--json", POLICY_DIR=None)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
