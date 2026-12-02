import os
import tempfile
import unittest
import json

from conductor_orca import pack
from conductor_orca.pack import NanoBrain, PackError

PROFILE = {"company": "acme", "nano_brain_tags": ["company:acme"],
           "repos": [{"name": "web", "nano_brain_workspace": "web-ws"}, {"name": "ghost", "nano_brain_workspace": "ghost-ws"}]}


class FakeNB:
    def __init__(self, spaces, hits=None, down=False):
        self.spaces, self.hits, self.down, self.calls = spaces, hits or {}, down, []

    def workspaces(self):
        if self.down:
            raise PackError("nano-brain unreachable")
        return self.spaces

    def search(self, ws, term, tags=None, limit=6):
        self.calls.append(("search", ws, term, tuple(tags or [])))
        return self.hits.get(tags[0] if tags else None, [])

    def symbols(self, ws, name, limit=20):
        self.calls.append(("symbols", ws, name))
        return [{"name": "Foo", "kind": "function", "signature": "def Foo()", "source_path": "/r/web/src/foo.py?symbol=Foo"}]

    def impact(self, ws, node):
        self.calls.append(("impact", ws, node))
        return ["src/bar.py"]


def hit(i, text="x"):
    return {"id": str(i), "title": "t%d" % i, "snippet": text, "source_path": "doc://%d" % i}


def fake_jev(questions, state, profile, item, purpose):
    # first hit of each chunk is highly relevant, the rest irrelevant
    return {"answers": {k: {"type": "score", "score": 2.0 if k == "h0" else 0.0} for k in questions}}


def all_high(questions, state, profile, item, purpose):
    return {"answers": {k: {"type": "score", "score": 2.0} for k in questions}}


class PackTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.d, "profiles"))
        json.dump(PROFILE, open(os.path.join(self.d, "profiles", "acme.json"), "w"))
        self.task = os.path.join(self.d, "task.md")
        open(self.task, "w").write("# Add pagination to the orders table\n\nOrders table needs pagination controls.")
        self.ws = [{"name": "web-ws", "hash": "H1", "root_path": "/r/web", "doc_count": 5}]

    def build(self, nb, jev=fake_jev, **kw):
        kw.setdefault("files", ["src/foo.py"])
        kw.setdefault("max_bytes", 4096)
        return pack.build("acme", kw.pop("repo", "web"), self.task, nb=nb, jev_ask=jev, policy_dir=self.d, **kw)

    def test_registered_workspace_pack_has_sections_and_uses_workspace_name_not_path(self):
        nb = FakeNB(self.ws, {"company:acme": [hit(1, "decision text")], "session_context": [hit(2, "session text")]})
        out = self.build(nb, jev=all_high)
        self.assertIn("## Decisions and lessons", out)
        self.assertIn("## Similar past sessions", out)
        self.assertIn("registered", out)
        self.assertTrue(all(c[1] == "H1" for c in nb.calls))
        self.assertIn(("search", "H1", "orders", ("company:acme",)), nb.calls)  # keyword from task, company tag
        self.assertIn(("search", "H1", "orders", ("company:all",)), nb.calls)

    def test_keeps_best_and_drops_low_scores(self):
        nb = FakeNB(self.ws, {"session_context": [hit(i) for i in range(1, 5)]})
        out = self.build(nb)
        self.assertIn("rel 1.00", out)
        self.assertNotIn("rel 0.00", out)

    def test_max_bytes_is_hard_limit(self):
        big = "z" * 280
        nb = FakeNB(self.ws, {"company:acme": [hit(i, big) for i in range(8)], "session_context": [hit(20 + i, big) for i in range(8)]})
        for limit in (700, 1200, 4096):
            out = self.build(nb, jev=lambda q, *a: {"answers": {k: {"score": 2.0} for k in q}}, max_bytes=limit)
            self.assertLessEqual(len(out.encode()), limit, limit)

    def test_unregistered_workspace_is_reported_not_failed(self):
        out = self.build(FakeNB(self.ws), repo="ghost")
        self.assertIn("ghost-ws", out)
        self.assertIn("not registered or indexed", out)

    def test_parent_workspace_fallback(self):
        root = os.path.join(self.d, "parent")
        os.makedirs(os.path.join(root, "ghost"))
        nb = FakeNB([{"name": "Personal", "hash": "P", "root_path": root, "doc_count": 1}], {"session_context": [hit(1)]})
        out = self.build(nb, repo="ghost", files=[])
        self.assertIn("NOT registered under that name", out)
        self.assertIn("Similar past sessions", out)
        self.assertIn(("search", "P", "ghost", ("session_context",)), nb.calls)

    def test_nano_brain_down_is_reported(self):
        out = self.build(FakeNB([], down=True))
        self.assertIn("nano-brain is unavailable", out)

    def test_jev_failure_falls_back_to_unscored(self):
        def boom(*a):
            raise RuntimeError("TypeSafe 500")
        out = self.build(FakeNB(self.ws, {"session_context": [hit(1)]}), jev=boom)
        self.assertIn("Jev unavailable", out)
        self.assertIn("t1", out)

    def test_symbols_and_impact_for_files(self):
        out = self.build(FakeNB(self.ws), jev=all_high)
        self.assertIn("Symbols in scope", out)
        self.assertIn("Impact of files in scope", out)

    def test_scoring_is_chunked(self):
        calls = []

        def jev(q, *a):
            calls.append(len(q))
            return {"answers": {k: {"score": 2.0} for k in q}}
        nb = FakeNB(self.ws, {"session_context": [hit(i) for i in range(14)]})
        self.build(nb, jev=jev, files=[])
        self.assertTrue(all(n <= pack.SCORE_CHUNK for n in calls) and len(calls) >= 2, calls)

    def test_unknown_repo_or_profile_errors(self):
        with self.assertRaises(PackError):
            self.build(FakeNB(self.ws), repo="nope")
        with self.assertRaises(PackError):
            pack.build("nope", "web", self.task, [], 4096, nb=FakeNB(self.ws), jev_ask=fake_jev, policy_dir=self.d)

    def test_keywords(self):
        self.assertEqual(pack.keywords("pagination pagination orders table with the"), ["pagination", "orders", "table"])


if __name__ == "__main__":
    unittest.main()
