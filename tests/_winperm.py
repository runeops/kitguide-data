"""Test helpers (stdlib only): make a file or directory unreadable, or a directory
unwritable, on every OS, and check that the condition really exists.

POSIX: the same os.chmod the tests have always made, undone by a cleanup (callers keep
their skip for root, who reads and writes anything). Windows, where chmod only sets the
read-only flag and denies nothing: a deny ACE for Everyone (S-1-1-0) set with icacls,
removed by a cleanup. Cleanups run last-in first-out, so a cleanup added here runs
before the temp-tree removal the test registered in setUp.

Measured on the windows-latest runner (Python 3.12):
- `icacls DIR /deny *S-1-1-0:(RD)`: os.listdir raises PermissionError, and
  `icacls DIR /remove:d *S-1-1-0` removes the deny ACE again.
- `icacls DIR /deny *S-1-1-0:(WD,AD)`: no file can be created in DIR; removed the same way.
- `icacls FILE /deny *S-1-1-0:(R,RD)` made open() raise PermissionError, but its removal
  did NOT work: `icacls FILE /remove:d *S-1-1-0` exited 5 (access denied) at cleanup. R is
  the generic read set, which includes READ_CONTROL and SYNCHRONIZE (which of the two
  stops icacls is not measured). A file is therefore denied `RD` only (read data), like a
  directory; that deny and its removal on a file are not measured yet.
Every helper asserts its precondition, so a runner where the ACE does not take effect
fails the test loudly instead of passing without testing anything, and a removal that
fails is a CalledProcessError in the cleanup, never silent.

cap_tempfile_retries(): on Windows, tempfile.mkstemp (and NamedTemporaryFile, mkdtemp) takes
a PermissionError from os.open as a possible name collision while os.access(dir, W_OK) is
true, and os.access ignores ACLs: in a directory deny_write denied, it tries
tempfile.TMP_MAX names before FileExistsError (TMP_MAX is os.TMP_MAX, the C library's, where
defined, else 10000; the windows-latest job was cancelled at its 15-minute timeout inside
that loop). A test that makes the code under test create a temp file in a denied directory
runs that call inside cap_tempfile_retries(), so the same FileExistsError comes after a few
names."""
import contextlib
import os
import stat
import subprocess
import tempfile
from unittest import mock

WINDOWS = os.name == "nt"
EVERYONE = "*S-1-1-0"


def _icacls(path, *args):
    subprocess.run(["icacls", os.fspath(path), *args], check=True, capture_output=True)


def _deny(test, path, rights):
    _icacls(path, "/deny", f"{EVERYONE}:({rights})")
    test.addCleanup(_icacls, path, "/remove:d", EVERYONE)


def deny_read(test, path, posix_mode=0, posix_restore=stat.S_IRWXU):
    """This process can no longer read `path`: open a file, list a directory. POSIX:
    os.chmod(path, posix_mode), restored to posix_restore by a cleanup (posix_mode
    S_IXUSR keeps a directory searchable, as on Windows, where only listing is denied).
    Windows: deny Everyone RD (a file: read data; a directory: list), never the generic R
    (READ_CONTROL, SYNCHRONIZE): with R denied on a file, the cleanup's `icacls /remove:d`
    exited 5 on the runner."""
    is_dir = os.path.isdir(path)
    if WINDOWS:
        _deny(test, path, "RD")
    else:
        os.chmod(path, posix_mode)
        test.addCleanup(os.chmod, path, posix_restore)
    with test.assertRaises(PermissionError, msg=f"precondition: {path} is still readable"):
        if is_dir:
            os.listdir(path)
        else:
            open(path, "rb").close()


def deny_write(test, directory, posix_mode=stat.S_IRUSR | stat.S_IXUSR, posix_restore=stat.S_IRWXU):
    """No new file can be created in `directory` (it can still be listed and its files
    read). POSIX: os.chmod(directory, posix_mode) (r-x), restored by a cleanup. Windows:
    deny Everyone WD,AD (add file, add subdirectory) on the directory itself (not
    inherited by the files in it)."""
    if WINDOWS:
        _deny(test, directory, "WD,AD")
    else:
        os.chmod(directory, posix_mode)
        test.addCleanup(os.chmod, directory, posix_restore)
    probe = os.path.join(directory, ".deny-write-probe")
    try:
        open(probe, "xb").close()
    except PermissionError:
        return
    os.remove(probe)
    test.fail(f"precondition: a file could still be created in {directory}")


TEMPFILE_RETRIES = 8


def cap_tempfile_retries(limit=TEMPFILE_RETRIES):
    """Context manager: on Windows, tempfile.TMP_MAX is `limit` inside it (read by tempfile on
    every call, restored on exit); elsewhere it does nothing (POSIX raises the PermissionError
    at once). Only how many names are tried changes, not what is raised."""
    if WINDOWS:
        return mock.patch.object(tempfile, "TMP_MAX", limit)
    return contextlib.nullcontext()
