"""Tests for tests/_winperm.cap_tempfile_retries, runnable on any OS: the Windows branch of
tempfile's name loop is simulated with a stand-in for tempfile's os module (os.name "nt",
os.open refused with PermissionError, os.access true, as with a deny ACE)."""
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import _winperm  # noqa: E402


class DeniedNtOs:
    """tempfile's view of os in a Windows directory whose ACL denies creating files: every
    os.open is a PermissionError, while os.access(dir, W_OK) (which ignores ACLs) is true."""
    name = "nt"

    def __init__(self):
        self.opens = 0

    def __getattr__(self, attr):
        return getattr(os, attr)

    def open(self, *a, **kw):
        self.opens += 1
        raise PermissionError(13, "Permission denied")

    def access(self, *a, **kw):
        return True


class CapTempfileRetries(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="winperm-")
        self.addCleanup(os.rmdir, self.dir)
        self.real = tempfile.TMP_MAX

    def mkstemp_denied(self):
        """(opens tried, exception) of one mkstemp in the simulated denied directory."""
        fake = DeniedNtOs()
        with mock.patch.object(tempfile, "_os", fake):
            with self.assertRaises(OSError) as cm:
                tempfile.mkstemp(dir=self.dir, prefix=".probe.")
        return fake.opens, cm.exception

    def test_windows_caps_and_restores(self):
        with mock.patch.object(_winperm, "WINDOWS", True):
            with _winperm.cap_tempfile_retries():
                self.assertEqual(tempfile.TMP_MAX, _winperm.TEMPFILE_RETRIES)
            with _winperm.cap_tempfile_retries(3):
                self.assertEqual(tempfile.TMP_MAX, 3)
        self.assertEqual(tempfile.TMP_MAX, self.real)

    def test_elsewhere_changes_nothing(self):
        with mock.patch.object(_winperm, "WINDOWS", False):
            with _winperm.cap_tempfile_retries():
                self.assertEqual(tempfile.TMP_MAX, self.real)

    def test_uncapped_windows_loop_tries_tmp_max_names(self):
        """The cause: the loop only ends after TMP_MAX refused names."""
        with mock.patch.object(tempfile, "TMP_MAX", 50):  # the same loop, made small
            opens, exc = self.mkstemp_denied()
        self.assertEqual(opens, 50)
        self.assertIsInstance(exc, FileExistsError)

    def test_capped_windows_loop_raises_the_same_error_after_the_cap(self):
        with mock.patch.object(_winperm, "WINDOWS", True), _winperm.cap_tempfile_retries():
            opens, exc = self.mkstemp_denied()
        self.assertEqual(opens, _winperm.TEMPFILE_RETRIES)
        self.assertIsInstance(exc, FileExistsError)
        self.assertEqual(exc.strerror, "No usable temporary file name found")
        self.assertEqual(os.listdir(self.dir), [])
        self.assertEqual(tempfile.TMP_MAX, self.real)


class DenyReadRights(unittest.TestCase):
    """The Windows branch of deny_read, with icacls replaced by a recorder (runs on any OS).
    A file gets `RD` only, as a directory does: `R` is the generic read set, which includes
    READ_CONTROL, and with that denied `icacls /remove:d` cannot read the ACL to remove the
    ACE again (exit 5 on the windows-latest runner)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="winperm-")
        self.addCleanup(os.rmdir, self.dir)
        self.file = os.path.join(self.dir, "f.txt")
        with open(self.file, "wb") as fh:
            fh.write(b"x")
        self.addCleanup(os.remove, self.file)
        self.calls = []

    def deny_read(self, path):
        """deny_read's icacls calls (the deny, then the cleanup's removal). The precondition
        check is satisfied by a refused open/listdir, since the recorder denies nothing."""
        refuse = mock.Mock(side_effect=PermissionError(13, "Permission denied"))
        with mock.patch.object(_winperm, "WINDOWS", True), \
                mock.patch.object(_winperm, "_icacls", lambda *a: self.calls.append(a)), \
                mock.patch("builtins.open", refuse), mock.patch.object(os, "listdir", refuse):
            case = unittest.TestCase()
            _winperm.deny_read(case, path)
            case.doCleanups()
        return self.calls

    def test_file_denies_rd_only(self):
        calls = self.deny_read(self.file)
        self.assertEqual(calls, [(self.file, "/deny", f"{_winperm.EVERYONE}:(RD)"),
                                 (self.file, "/remove:d", _winperm.EVERYONE)])

    def test_directory_denies_rd_only(self):
        calls = self.deny_read(self.dir)
        self.assertEqual(calls, [(self.dir, "/deny", f"{_winperm.EVERYONE}:(RD)"),
                                 (self.dir, "/remove:d", _winperm.EVERYONE)])


if __name__ == "__main__":
    unittest.main()
