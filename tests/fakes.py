import json
import os
import subprocess
import tempfile

FAKE_CONDUCTOR = '''#!/usr/bin/env python3
import json, sys
a = sys.argv
if "FAIL" in " ".join(a):
    sys.exit("System One HTTP 401: bad key sk-SECRET")
if "GARBAGE" in " ".join(a):
    print("{ not json"); sys.exit(0)
if "BADMETA" in " ".join(a):
    print(json.dumps({"model": 7, "answers": 5, "usage": "x", "_latency_s": "not-a-number"})); sys.exit(0)
q = json.loads(a[a.index("--questions") + 1])
ans = {}
for k, v in q.items():
    if v["type"] == "score":
        ans[k] = {"type": "score", "score": 2.0 if k.endswith("0") else 0.0, "confidence": 0.9}
    elif v["type"] == "choice":
        ans[k] = {"type": "choice", "choice": next(iter(v["criteria"])), "confidence": 0.8}
    else:
        ans[k] = {"type": "noul", "noul": 0.5}
print(json.dumps({"model": "jev-test", "answers": ans, "usage": {"input_tokens": 10, "output_tokens": 2}, "_latency_s": 0.25}))
'''


def make_fake_conductor(d):
    p = os.path.join(d, "conductor.py")
    open(p, "w").write(FAKE_CONDUCTOR)
    return p


def sh(args, cwd=None, env=None):
    e = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    e.update(env or {})
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, env=e, check=True).stdout.strip()


def make_repo(d, email, remote=None, name="repo"):
    """Scratch repo on branch main with one base commit, plus optional origin remote."""
    wt = os.path.join(d, name)
    os.makedirs(wt)
    sh(["git", "init", "-q", "-b", "main"], wt)
    sh(["git", "config", "user.email", email], wt)
    sh(["git", "config", "user.name", "T"], wt)
    sh(["git", "commit", "-q", "--allow-empty", "-m", "base"], wt)
    if remote:
        sh(["git", "remote", "add", "origin", remote], wt)
    return wt


def commit_as(wt, email, msg="c"):
    sh(["git", "commit", "-q", "--allow-empty", "-m", msg], wt, env={"GIT_AUTHOR_EMAIL": email, "GIT_AUTHOR_NAME": "X"})


ALIASES = {
    "profiles": {
        "alpha": {"git_emails": ["alpha@a.example", "global"], "ssh_aliases": ["github-alpha"],
                  "remote_prefixes": ["https://github.com/alpha/"], "status": "active"},
        "beta": {"git_emails": ["beta@b.example"], "ssh_aliases": ["github-beta"],
                 "remote_prefixes": ["https://github.com/beta/"], "status": "active"},
        "empty": {"git_emails": None, "ssh_aliases": None, "remote_prefixes": None, "status": "needs_owner"},
    },
    "unassigned_ssh_aliases": ["github-spare"],
}


def write_aliases(d):
    p = os.path.join(d, "aliases.json")
    json.dump(ALIASES, open(p, "w"))
    return p
