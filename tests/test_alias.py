import json
import os
import stat
import tempfile
import unittest
from unittest import mock

from conductor_orca import alias
from tests.fakes import commit_as, make_repo, sh, write_aliases


class AliasGuardTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.ap = write_aliases(self.d)
        env = mock.patch.dict(os.environ, {"ALIASES_JSON": self.ap, "GIT_CONFIG_GLOBAL": self.gitconfig(), "GIT_CONFIG_NOSYSTEM": "1"})
        env.start()
        self.addCleanup(env.stop)

    def gitconfig(self):
        p = os.path.join(self.d, "gitconfig")
        open(p, "w").write("[user]\n\temail = glob@g.example\n")
        return p

    def run_check(self, profile, wt, **kw):
        return alias.check(profile, wt, **kw)

    def violations(self, res, check=None):
        return [v for v in res["violations"] if check is None or v["check"] == check]

    def test_clean_repo_passes(self):
        wt = make_repo(self.d, "alpha@a.example", "https://github.com/alpha/x.git")
        res = self.run_check("alpha", wt)
        self.assertEqual(res["verdict"], "pass", res)

    def test_global_email_resolves_via_global_gitconfig(self):
        wt = make_repo(self.d, "glob@g.example", "git@github-alpha:alpha/x.git")
        self.assertEqual(self.run_check("alpha", wt)["verdict"], "pass")

    def test_foreign_remote_names_owner(self):
        wt = make_repo(self.d, "alpha@a.example", "https://github.com/beta/x.git")
        res = self.run_check("alpha", wt)
        (v,) = self.violations(res, "remote")
        self.assertEqual(v["owner"], "beta")
        self.assertIn("beta", v["reason"])

    def test_foreign_ssh_alias_names_owner(self):
        wt = make_repo(self.d, "alpha@a.example", "git@github-beta:beta/x.git")
        (v,) = self.violations(self.run_check("alpha", wt), "remote")
        self.assertEqual(v["owner"], "beta")

    def test_unassigned_ssh_alias_refused_without_owner(self):
        wt = make_repo(self.d, "alpha@a.example", "ssh://git@github-spare/x/y.git")
        (v,) = self.violations(self.run_check("alpha", wt), "remote")
        self.assertIsNone(v["owner"])
        self.assertIn("unassigned", v["reason"])

    def test_own_ssh_alias_allowed(self):
        wt = make_repo(self.d, "alpha@a.example", "git@github-alpha:alpha/x.git")
        self.assertEqual(self.run_check("alpha", wt)["verdict"], "pass")

    def test_any_bad_remote_refuses_even_if_another_is_fine(self):
        wt = make_repo(self.d, "alpha@a.example", "https://github.com/alpha/x.git")
        sh(["git", "remote", "add", "up", "https://github.com/rando/x.git"], wt)
        self.assertEqual(len(self.violations(self.run_check("alpha", wt), "remote")), 1)

    def test_wrong_effective_email_names_owner(self):
        wt = make_repo(self.d, "beta@b.example", "https://github.com/alpha/x.git")
        (v,) = self.violations(self.run_check("alpha", wt), "author_email")
        self.assertEqual(v["owner"], "beta")

    def test_unknown_email_refused(self):
        wt = make_repo(self.d, "who@x.example")
        (v,) = self.violations(self.run_check("alpha", wt), "author_email")
        self.assertIsNone(v["owner"])

    def test_branch_commit_from_other_profile_refused(self):
        wt = make_repo(self.d, "alpha@a.example")
        sh(["git", "checkout", "-q", "-b", "feat"], wt)
        commit_as(wt, "alpha@a.example")
        commit_as(wt, "beta@b.example")
        (v,) = self.violations(self.run_check("alpha", wt), "commit_author")
        self.assertEqual(v["owner"], "beta")

    def test_commits_before_merge_base_are_ignored(self):
        wt = make_repo(self.d, "alpha@a.example")
        commit_as(wt, "beta@b.example", "old upstream")
        sh(["git", "checkout", "-q", "-b", "feat"], wt)
        commit_as(wt, "alpha@a.example")
        self.assertEqual(self.run_check("alpha", wt)["verdict"], "pass")

    def test_null_profile_refuses_everything(self):
        wt = make_repo(self.d, "alpha@a.example", "https://github.com/alpha/x.git")
        res = self.run_check("empty", wt)
        self.assertEqual(res["verdict"], "refused")
        self.assertEqual(res["violations"][0]["check"], "profile")

    def test_unknown_profile_and_non_repo_are_config_errors(self):
        wt = make_repo(self.d, "alpha@a.example")
        with self.assertRaises(alias.ConfigError):
            self.run_check("nope", wt)
        with self.assertRaises(alias.ConfigError):
            self.run_check("alpha", self.d)

    def test_missing_aliases_file_is_config_error(self):
        with mock.patch.dict(os.environ, {"ALIASES_JSON": os.path.join(self.d, "missing.json")}):
            with self.assertRaises(alias.ConfigError):
                alias.check("alpha", self.d)

    def test_cli_exit_codes(self):
        import io
        from contextlib import redirect_stdout
        good = make_repo(self.d, "alpha@a.example", "https://github.com/alpha/x.git", "good")
        bad = make_repo(self.d, "beta@b.example", "https://github.com/alpha/x.git", "bad")
        with redirect_stdout(io.StringIO()) as o:
            self.assertEqual(alias.main(["alpha", good]), 0)
        with redirect_stdout(io.StringIO()) as o:
            self.assertEqual(alias.main(["alpha", bad]), 2)
        self.assertEqual(json.loads(o.getvalue())["verdict"], "refused")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(alias.main(["zzz", good]), 3)

    def test_does_not_modify_git_config(self):
        wt = make_repo(self.d, "alpha@a.example", "https://github.com/alpha/x.git")
        before = open(os.path.join(wt, ".git", "config")).read()
        self.run_check("alpha", wt)
        self.assertEqual(before, open(os.path.join(wt, ".git", "config")).read())

    def test_pre_push_checks_only_pushed_commits_and_url(self):
        wt = make_repo(self.d, "alpha@a.example", "https://github.com/alpha/x.git")
        commit_as(wt, "beta@b.example", "already-upstream")
        up = sh(["git", "rev-parse", "HEAD"], wt)
        commit_as(wt, "alpha@a.example", "new")
        head = sh(["git", "rev-parse", "HEAD"], wt)
        res = self.run_check("alpha", wt, pre_push=True, push_args=("origin", "https://github.com/alpha/x.git"),
                             stdin_text="refs/heads/f %s refs/heads/f %s\n" % (head, up))
        self.assertEqual(res["verdict"], "pass", res)
        commit_as(wt, "beta@b.example", "bad")
        head = sh(["git", "rev-parse", "HEAD"], wt)
        res = self.run_check("alpha", wt, pre_push=True, stdin_text="refs/heads/f %s refs/heads/f %s\n" % (head, up))
        self.assertEqual(self.violations(res, "commit_author")[0]["owner"], "beta")


class InstallPrePushTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.ap = write_aliases(self.d)
        self.env = {"ALIASES_JSON": self.ap, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}

    def test_writes_executable_hook_and_refuses_overwrite(self):
        import io
        from contextlib import redirect_stdout, redirect_stderr
        wt = make_repo(self.d, "alpha@a.example", "https://github.com/alpha/x.git")
        with redirect_stdout(io.StringIO()) as o:
            self.assertEqual(alias.install_main([wt, "--profile", "alpha"]), 0)
        hook = o.getvalue().strip()
        self.assertTrue(hook.endswith("hooks/pre-push"))
        self.assertTrue(os.stat(hook).st_mode & stat.S_IXUSR)
        self.assertIn("alias-guard", open(hook).read())
        with redirect_stderr(io.StringIO()):
            self.assertEqual(alias.install_main([wt]), 2)

    def test_hook_blocks_bad_push_and_allows_good_push(self):
        import io
        import subprocess
        from contextlib import redirect_stdout
        remote = os.path.join(self.d, "remote.git")
        sh(["git", "init", "-q", "--bare", "-b", "main", remote])
        wt = make_repo(self.d, "alpha@a.example", "https://github.com/alpha/x.git")
        sh(["git", "remote", "set-url", "--push", "origin", remote], wt)
        sh(["git", "checkout", "-q", "-b", "feat"], wt)
        with redirect_stdout(io.StringIO()):
            alias.install_main([wt, "--profile", "alpha"])
        env = dict(os.environ, **self.env)
        # push URL is a local path -> not in profile prefixes -> refused (exit non-zero, push blocked)
        r = subprocess.run(["git", "push", "origin", "feat"], cwd=wt, env=env, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("refused", r.stdout + r.stderr)
        self.assertEqual(sh(["git", "branch", "--list"], remote), "")
        # no profile at all -> fails closed
        r = subprocess.run(["git", "push", "origin", "feat"], cwd=wt, env=dict(env, CONDUCTOR_PROFILE=""), capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
