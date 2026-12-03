"""Tests for tests/_winperm, runnable on any OS: the Windows branch of deny_read, with icacls
replaced by a recorder. (cap_tempfile_retries and its tests were removed in
KGD-rails-windows-hardening: product code bounds its own temp-name loop, see
tests/test_bounded_temp.py.)"""
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import _winperm  # noqa: E402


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


class RestoreEarly(unittest.TestCase):
    """deny_read returns a restore: calling it lifts the denial at once (a test that needs the
    path readable again before it ends, or before a tearDown that removes the tree); the cleanup
    then does nothing, so the ACE is never removed twice (a second icacls /remove:d would fail
    on a deleted path)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="winperm-")
        self.addCleanup(os.rmdir, self.dir)
        self.calls = []

    def test_windows_restore_runs_once(self):
        refuse = mock.Mock(side_effect=PermissionError(13, "Permission denied"))
        with mock.patch.object(_winperm, "WINDOWS", True), \
                mock.patch.object(_winperm, "_icacls", lambda *a: self.calls.append(a)), \
                mock.patch.object(os, "listdir", refuse):
            case = unittest.TestCase()
            restore = _winperm.deny_read(case, self.dir)
            restore()
            self.assertEqual(self.calls[-1], (self.dir, "/remove:d", _winperm.EVERYONE))
            case.doCleanups()
        self.assertEqual(len(self.calls), 2, self.calls)

    def test_posix_restore_runs_once(self):
        chmods = []
        refuse = mock.Mock(side_effect=PermissionError(13, "Permission denied"))
        with mock.patch.object(_winperm, "WINDOWS", False), \
                mock.patch.object(os, "chmod", lambda *a: chmods.append(a)), \
                mock.patch.object(os, "listdir", refuse):
            case = unittest.TestCase()
            restore = _winperm.deny_read(case, self.dir, posix_mode=0, posix_restore=0o755)
            restore()
            self.assertEqual(chmods, [(self.dir, 0), (self.dir, 0o755)])
            case.doCleanups()
        self.assertEqual(len(chmods), 2, chmods)

if __name__ == "__main__":
    unittest.main()
