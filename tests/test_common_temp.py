import contextlib
import os
import shutil
import signal
import tempfile
import unittest
from unittest import mock

from conductor_orca import common, install


@contextlib.contextmanager
def no_block(seconds=5):
    """Fail instead of hanging: opening a FIFO for writing blocks forever unless the helper refuses it first."""
    def fire(signum, frame):
        raise AssertionError("blocked: the helper opened an existing entry instead of refusing it")
    old = signal.signal(signal.SIGALRM, fire)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def read(path):
    with open(path) as f:
        return f.read()


class TempHelperTest(unittest.TestCase):
    """Strength tests for the exclusive-temporary helpers themselves, not only for one caller. Every entry is a
    disposable synthetic fixture in a scratch directory; the 'victim' is a scratch file the test creates."""

    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.dir = os.path.join(self.d, "dest")
        os.makedirs(self.dir)
        self.victim = os.path.join(self.d, "victim.txt")
        with open(self.victim, "w") as f:
            f.write("outside data\n")
        os.chmod(self.victim, 0o600)

    def name(self, token):
        return os.path.join(self.dir, ".t-%s.tmp" % token)

    def tokens(self, *values):
        return mock.patch.object(common.secrets, "token_hex", side_effect=list(values))

    def assert_victim_untouched(self):
        self.assertEqual(read(self.victim), "outside data\n")
        self.assertEqual(os.stat(self.victim).st_mode & 0o777, 0o600)

    # ---- occupied name, then a free one: retry works and the occupied entry is left exactly as found
    def occupy(self, kind, path):
        if kind == "file":
            with open(path, "w") as f:
                f.write("planted regular file\n")
        elif kind == "link":
            os.symlink(self.victim, path)
        elif kind == "dangling":
            os.symlink(os.path.join(self.d, "never-created.txt"), path)
        elif kind == "hardlink":
            os.link(self.victim, path)
        elif kind == "fifo":
            os.mkfifo(path)
        elif kind == "dir":
            os.mkdir(path)

    def test_exclusive_temp_retries_past_every_kind_of_occupied_name(self):
        for kind in ("file", "link", "dangling", "hardlink", "fifo", "dir"):
            with self.subTest(kind=kind):
                sub = tempfile.mkdtemp(dir=self.d)
                taken, free = os.path.join(sub, ".t-aaaa.tmp"), os.path.join(sub, ".t-bbbb.tmp")
                self.occupy(kind, taken)
                before = os.lstat(taken)
                with no_block(), mock.patch.object(common.secrets, "token_hex", side_effect=["aaaa", "bbbb"]):
                    fd, path = common.exclusive_temp(sub, ".t-")
                try:
                    os.write(fd, b"new data")
                finally:
                    os.close(fd)
                self.assertEqual(path, free)
                self.assertEqual(read(free), "new data")
                after = os.lstat(taken)
                self.assertEqual((after.st_mode, after.st_ino, after.st_size), (before.st_mode, before.st_ino, before.st_size))
                self.assert_victim_untouched()
                self.assertEqual(sorted(os.listdir(sub)), [".t-aaaa.tmp", ".t-bbbb.tmp"])
                if kind == "dangling":
                    self.assertFalse(os.path.exists(os.path.join(self.d, "never-created.txt")))

    def test_exclusive_symlink_retries_past_an_occupied_name(self):
        taken = self.name("aaaa")
        with open(taken, "w") as f:
            f.write("planted\n")
        with self.tokens("aaaa", "bbbb"):
            path = common.exclusive_symlink(self.dir, ".t-", self.victim)
        self.assertEqual(path, self.name("bbbb"))
        self.assertEqual(os.readlink(path), self.victim)
        self.assertEqual(read(taken), "planted\n")

    # ---- a constant token must never overwrite or follow an existing entry
    def test_a_constant_token_never_overwrites_an_existing_entry(self):
        fd, first = common.exclusive_temp(self.dir, ".t-")
        os.write(fd, b"first")
        os.close(fd)
        with mock.patch.object(common.secrets, "token_hex", return_value=os.path.basename(first)[3:-4]) as token:
            with self.assertRaises(FileExistsError):
                common.exclusive_temp(self.dir, ".t-")
        self.assertEqual(token.call_count, 100)  # bounded retry, then a clear failure
        self.assertEqual(read(first), "first")
        self.assertEqual(os.listdir(self.dir), [os.path.basename(first)])

    def test_a_constant_token_never_replaces_or_follows_a_symlink(self):
        for kind in ("link", "dangling"):
            with self.subTest(kind=kind):
                sub = tempfile.mkdtemp(dir=self.d)
                self.occupy(kind, os.path.join(sub, ".t-cccc.tmp"))
                with no_block(), mock.patch.object(common.secrets, "token_hex", return_value="cccc"):
                    with self.assertRaises(FileExistsError):
                        common.exclusive_temp(sub, ".t-")
                    with self.assertRaises(FileExistsError):
                        common.exclusive_symlink(sub, ".t-", self.victim)
                self.assertTrue(os.path.islink(os.path.join(sub, ".t-cccc.tmp")))
                self.assert_victim_untouched()
                self.assertFalse(os.path.exists(os.path.join(self.d, "never-created.txt")))

    def test_the_real_token_gives_distinct_names_and_never_reuses_a_file(self):
        paths = []
        for i in range(25):
            fd, path = common.exclusive_temp(self.dir, ".t-")
            os.write(fd, str(i).encode())
            os.close(fd)
            paths.append(path)
        self.assertEqual(len(set(paths)), 25)
        self.assertEqual([read(p) for p in paths], [str(i) for i in range(25)])

    def test_a_temp_file_has_one_name_and_honours_the_umask(self):
        old = os.umask(0o077)
        try:
            fd, path = common.exclusive_temp(self.dir, ".t-", 0o666)
        finally:
            os.umask(old)
        try:
            info = os.fstat(fd)
        finally:
            os.close(fd)
        self.assertEqual(info.st_nlink, 1)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)  # the umask still applies to the creation mode

    # ---- install._materialize applies the mode to the open descriptor, never to a path
    def test_materialize_sets_the_mode_with_fchmod_on_the_descriptor_of_the_file_it_installs(self):
        target = os.path.join(self.d, "proj")
        os.makedirs(os.path.join(target, ".conductor-orca", "bin"))
        ent = {"path": ".conductor-orca/bin/pick", "kind": "file", "data": b"#!/bin/sh\n"}
        real, seen = os.fchmod, []

        def spy(fd, mode):
            seen.append((os.fstat(fd).st_ino, mode))
            return real(fd, mode)
        with mock.patch.object(install.os, "fchmod", spy), \
                mock.patch.object(install.os, "chmod", side_effect=AssertionError("path-based chmod")):
            install._materialize(target, ent)
        final = os.stat(os.path.join(target, ent["path"]))
        self.assertEqual(seen, [(final.st_ino, 0o755)])
        self.assertEqual(final.st_mode & 0o777, 0o755)


if __name__ == "__main__":
    unittest.main()
