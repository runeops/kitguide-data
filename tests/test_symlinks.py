"""Tests for tests/_symlinks (D-010), runnable on any OS: with os.symlink refused as on an
unprivileged Windows account (WinError 1314), the probe says False and every guarded test or
subtest is reported skipped with the recorded reason, while the other subtests of a mixed loop
still run; with a working os.symlink nothing is skipped."""
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import _symlinks  # noqa: E402

REASON = "cannot create symlinks (unprivileged Windows account without Developer Mode; D-010)"


def privilege_not_held(*a, **kw):
    """What os.symlink raises on Windows without SeCreateSymbolicLinkPrivilege."""
    raise OSError(22, "A required privilege is not held by the client", None, 1314)


def works(*a, **kw):
    return None


def run_with(symlink, *cases):
    """(result, ran) of the given TestCase classes with os.symlink replaced and a fresh probe;
    the probe is fresh again afterwards, so the real answer is cached for the other tests."""
    ran = []
    for case in cases:
        case.ran = ran
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(c) for c in cases)
    result = unittest.TestResult()
    _symlinks.can_symlink.cache_clear()
    try:
        with mock.patch.object(os, "symlink", symlink):
            suite.run(result)
    finally:
        _symlinks.can_symlink.cache_clear()
    return result, ran


def make_cases():
    """Two TestCase classes, built here so the loader does not run them on their own: they need
    `ran`, which run_with sets."""

    class Decorated(unittest.TestCase):
        @_symlinks.needs_symlinks
        def test_needs_links(self):
            self.ran.append("method")

        def test_plain(self):
            self.ran.append("plain")

        def test_mixed_subtests(self):
            for kind in ("link", "directory", "other link", "file"):
                with self.subTest(kind=kind):
                    if "link" in kind:
                        _symlinks.require_symlinks(self)
                    self.ran.append(kind)

    @_symlinks.needs_symlinks
    class DecoratedClass(unittest.TestCase):
        def setUp(self):
            self.ran.append("setUp")

        def test_one(self):
            self.ran.append("class one")

        def test_two(self):
            self.ran.append("class two")

    return Decorated, DecoratedClass


class Probe(unittest.TestCase):
    def tearDown(self):
        _symlinks.can_symlink.cache_clear()

    def test_reason_is_the_recorded_one(self):
        self.assertEqual(_symlinks.SKIP_REASON, REASON)

    def test_probe_false_when_the_privilege_is_not_held(self):
        _symlinks.can_symlink.cache_clear()
        with mock.patch.object(os, "symlink", privilege_not_held):
            self.assertFalse(_symlinks.can_symlink())

    def test_probe_false_when_not_implemented_or_missing(self):
        for fake in (mock.Mock(side_effect=NotImplementedError("no symlinks")), None):
            with self.subTest(fake=fake):
                _symlinks.can_symlink.cache_clear()
                if fake is None:  # no os.symlink at all; the patch puts it back on exit
                    with mock.patch.object(os, "symlink"):
                        del os.symlink
                        self.assertFalse(_symlinks.can_symlink())
                else:
                    with mock.patch.object(os, "symlink", fake):
                        self.assertFalse(_symlinks.can_symlink())

    def test_probe_true_and_cached(self):
        _symlinks.can_symlink.cache_clear()
        calls = mock.Mock(side_effect=works)
        with mock.patch.object(os, "symlink", calls):
            self.assertTrue(_symlinks.can_symlink())
            self.assertTrue(_symlinks.can_symlink())
        self.assertEqual(calls.call_count, 1, "probed once, then cached")

    def test_probe_leaves_nothing_behind(self):
        import tempfile

        def probes():  # only the probe's own temp dirs: the temp dir may be shared (CI runners)
            return {n for n in os.listdir(tempfile.gettempdir()) if n.startswith("symlink-probe-")}
        before = probes()
        _symlinks.can_symlink.cache_clear()
        _symlinks.can_symlink()
        self.assertEqual(probes(), before)


class Skipping(unittest.TestCase):
    def test_refused_symlinks_skip_with_the_reason(self):
        result, ran = run_with(privilege_not_held, *make_cases())
        self.assertEqual((result.errors, result.failures), ([], []))
        self.assertEqual(sorted(ran), ["directory", "file", "plain"])
        skipped = sorted((test.id().split(".")[-1].split(" ")[0], reason) for test, reason in result.skipped)
        self.assertEqual(skipped, [("test_mixed_subtests", REASON), ("test_mixed_subtests", REASON),
                                   ("test_needs_links", REASON), ("test_one", REASON), ("test_two", REASON)])

    def test_working_symlinks_skip_nothing(self):
        result, ran = run_with(works, *make_cases())
        self.assertEqual((result.errors, result.failures, result.skipped), ([], [], []))
        self.assertEqual(sorted(ran), sorted(["method", "plain", "link", "directory", "other link", "file",
                                              "setUp", "class one", "setUp", "class two"]))
        self.assertEqual(result.testsRun, 5)


if __name__ == "__main__":
    unittest.main()
