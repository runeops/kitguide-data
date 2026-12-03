"""KGD-rails-windows-hardening item 1: the bounded temp-file helper, make_temp_file, in its three
self-contained copies (scripts/contract_digest.py, scripts/slice_guard.py and
waypoint/raid_readiness.py; the scripts stay single files, so each has its own copy, and the
copies are checked to be identical here).

Why it exists: on Windows, tempfile.mkstemp takes a PermissionError from os.open as a possible
name collision while os.path.isdir(dir) and os.access(dir, W_OK) are true, and os.access
ignores ACLs, so in a directory whose ACL denies creating files it tries tempfile.TMP_MAX
names (10000 or more; the windows-latest job was cancelled at its timeout inside that loop).
make_temp_file keeps mkstemp's contract ((fd, absolute path), a new file, mode 0600 on POSIX,
not inherited, prefix and suffix kept) and its retry rule, but tries at most
TEMP_NAME_ATTEMPTS names, then raises FileExistsError naming the directory. Simulated on any
OS here; the real Windows ACL case is RealUnwritableDirectory (deny_write: an icacls deny ACE
there, chmod r-x on POSIX)."""
import errno
import inspect
import os
import stat
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, HERE)

import contract_digest as cd  # noqa: E402
import slice_guard as sg  # noqa: E402
from waypoint import raid_readiness as rr  # noqa: E402
from _tempfail import FakeOs, refuse_creating  # noqa: E402
from _winperm import deny_write  # noqa: E402

COPIES = {"contract_digest": cd, "slice_guard": sg, "raid_readiness": rr}
ATTEMPTS = 16
IS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0


def denied(*_):
    return PermissionError(errno.EACCES, "Permission denied")


def taken(*_):
    return FileExistsError(errno.EEXIST, "File exists")


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="bounded-temp-")
        self.addCleanup(self.cleanup)

    def cleanup(self):
        for name in os.listdir(self.dir):
            os.remove(os.path.join(self.dir, name))
        os.rmdir(self.dir)

    def assertExhausted(self, exc, attempts):
        self.assertIsInstance(exc, FileExistsError)
        self.assertEqual(exc.errno, errno.EEXIST)
        self.assertEqual(exc.strerror, f"no usable temporary file name after {ATTEMPTS} attempts: "
                                       f"{self.dir} may not be writable")
        self.assertEqual(len(attempts), ATTEMPTS)
        self.assertEqual(len(set(attempts)), ATTEMPTS, "every attempt is a new random name")
        self.assertEqual(os.listdir(self.dir), [])


class Contract(Base):
    def test_attempt_bound_is_small_and_global_tempfile_untouched(self):
        for name, mod in COPIES.items():
            with self.subTest(copy=name):
                self.assertEqual(mod.TEMP_NAME_ATTEMPTS, ATTEMPTS)
                self.assertNotIn("tempfile.mkstemp(", inspect.getsource(mod), "no mkstemp call left in this module")
        self.assertGreaterEqual(tempfile.TMP_MAX, 10000, "product code never patches tempfile.TMP_MAX")

    def test_the_three_copies_are_identical(self):
        sources = {name: inspect.getsource(mod.make_temp_file) for name, mod in COPIES.items()}
        self.assertEqual(len(set(sources.values())), 1, sources)
        flags = {name: mod.TEMP_OPEN_FLAGS for name, mod in COPIES.items()}
        self.assertEqual(len(set(flags.values())), 1, flags)

    def test_same_contract_as_mkstemp(self):
        for name, mod in COPIES.items():
            with self.subTest(copy=name):
                fd, path = mod.make_temp_file(self.dir, prefix=".p.", suffix=".tmp")
                try:
                    self.assertTrue(os.path.isabs(path))
                    self.assertEqual(os.path.dirname(path), os.path.abspath(self.dir))
                    base = os.path.basename(path)
                    self.assertTrue(base.startswith(".p.") and base.endswith(".tmp") and len(base) > 7, base)
                    st = os.fstat(fd)
                    self.assertTrue(stat.S_ISREG(st.st_mode))
                    self.assertEqual(st.st_size, 0)
                    if os.name == "posix":
                        self.assertEqual(stat.S_IMODE(st.st_mode), 0o600)
                    self.assertFalse(os.get_inheritable(fd))
                    os.write(fd, b"a\nb")
                finally:
                    os.close(fd)
                with open(path, "rb") as fh:
                    self.assertEqual(fh.read(), b"a\nb")  # binary: no newline translation on Windows
                os.remove(path)

    def test_a_collision_takes_another_name(self):
        for name, mod in COPIES.items():
            with self.subTest(copy=name):
                real, calls = os.open, []

                def first_three_taken(path, flags, *a, **kw):
                    calls.append(path)
                    if len(calls) <= 3:
                        raise taken()
                    return real(path, flags, *a, **kw)
                with mock.patch.object(mod.os, "open", first_three_taken):
                    fd, path = mod.make_temp_file(self.dir)
                os.close(fd)
                self.assertEqual(len(calls), 4)
                self.assertEqual(len(set(calls)), 4)
                self.assertEqual(os.listdir(self.dir), [os.path.basename(path)])
                os.remove(path)


class Bounded(Base):
    def test_every_name_taken_stops_after_the_bound(self):
        for name, mod in COPIES.items():
            with self.subTest(copy=name):
                patcher, attempts = refuse_creating(mod, taken)
                with patcher, self.assertRaises(OSError) as cm:
                    mod.make_temp_file(self.dir, prefix=".x.")
                self.assertExhausted(cm.exception, attempts)

    def test_windows_acl_denied_directory_stops_after_the_bound(self):
        """The Windows branch: PermissionError while the directory exists and os.access says
        writable is retried like mkstemp, but only TEMP_NAME_ATTEMPTS times."""
        for name, mod in COPIES.items():
            with self.subTest(copy=name):
                fake = FakeOs("nt", denied)
                with mock.patch.object(mod, "os", fake), self.assertRaises(OSError) as cm:
                    mod.make_temp_file(self.dir, prefix=".x.")
                self.assertExhausted(cm.exception, fake.attempts)

    def test_permission_error_is_raised_at_once_elsewhere(self):
        """As mkstemp: POSIX never retries a PermissionError; Windows only while the
        directory exists and os.access says it is writable."""
        cases = {"posix": FakeOs("posix", denied),
                 "nt, os.access false": FakeOs("nt", denied, writable=False)}
        for name, mod in COPIES.items():
            for case, fake in cases.items():
                with self.subTest(copy=name, case=case):
                    fake.attempts.clear()
                    with mock.patch.object(mod, "os", fake), self.assertRaises(PermissionError):
                        mod.make_temp_file(self.dir)
                    self.assertEqual(len(fake.attempts), 1)
        missing = os.path.join(self.dir, "missing")
        for name, mod in COPIES.items():
            with self.subTest(copy=name, case="nt, no such directory"):
                fake = FakeOs("nt", denied)
                with mock.patch.object(mod, "os", fake), self.assertRaises(PermissionError):
                    mod.make_temp_file(missing)
                self.assertEqual(len(fake.attempts), 1)

    def test_other_errors_are_raised_at_once(self):
        for name, mod in COPIES.items():
            with self.subTest(copy=name):
                patcher, attempts = refuse_creating(mod, lambda: OSError(errno.EIO, "Input/output error"))
                with patcher, self.assertRaises(OSError) as cm:
                    mod.make_temp_file(self.dir)
                self.assertEqual(cm.exception.errno, errno.EIO)
                self.assertEqual(len(attempts), 1)


@unittest.skipIf(IS_ROOT, "root creates files in any directory")
class RealUnwritableDirectory(Base):
    """A real directory no file can be created in (POSIX: r-x; Windows: an icacls deny ACE, where
    os.access still says writable): an OSError after at most TEMP_NAME_ATTEMPTS names, never
    tempfile.TMP_MAX of them."""

    def test_bounded_in_a_real_unwritable_directory(self):
        deny_write(self, self.dir)
        for name, mod in COPIES.items():
            with self.subTest(copy=name):
                real, calls = os.open, []

                def counting(path, flags, *a, **kw):
                    calls.append(path)
                    return real(path, flags, *a, **kw)
                with mock.patch.object(mod.os, "open", counting), self.assertRaises(OSError) as cm:
                    mod.make_temp_file(self.dir)
                if os.name == "nt":
                    self.assertEqual(len(calls), ATTEMPTS)
                    self.assertIsInstance(cm.exception, FileExistsError)
                else:
                    self.assertEqual(len(calls), 1)
                    self.assertIsInstance(cm.exception, PermissionError)


if __name__ == "__main__":
    unittest.main()
