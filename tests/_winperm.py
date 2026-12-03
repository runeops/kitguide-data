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

In a directory deny_write denied, tempfile.mkstemp on Windows tries tempfile.TMP_MAX names
(os.access ignores the ACE, so each PermissionError looks like a name collision; the
windows-latest job was once cancelled at its timeout inside that loop). The product code a
test runs there creates its temp files with a bounded make_temp_file instead (see
tests/test_bounded_temp.py); a test must not call tempfile.mkstemp in a denied directory
itself."""
import os
import stat
import subprocess

WINDOWS = os.name == "nt"
EVERYONE = "*S-1-1-0"


def _icacls(path, *args):
    subprocess.run(["icacls", os.fspath(path), *args], check=True, capture_output=True)


def _restore_once(test, func, *args):
    """Register func(*args) as a cleanup and return it as a restore the test may call
    earlier; whichever runs first does it, the other does nothing."""
    done = []

    def restore():
        if not done:
            done.append(True)
            func(*args)
    test.addCleanup(restore)
    return restore


def _deny(test, path, rights):
    _icacls(path, "/deny", f"{EVERYONE}:({rights})")
    return _restore_once(test, _icacls, path, "/remove:d", EVERYONE)


def deny_read(test, path, posix_mode=0, posix_restore=stat.S_IRWXU):
    """This process can no longer read `path`: open a file, list a directory. POSIX:
    os.chmod(path, posix_mode), restored to posix_restore by a cleanup (posix_mode
    S_IXUSR keeps a directory searchable, as on Windows, where only listing is denied).
    Windows: deny Everyone RD (a file: read data; a directory: list), never the generic R
    (READ_CONTROL, SYNCHRONIZE): with R denied on a file, the cleanup's `icacls /remove:d`
    exited 5 on the runner. Returns a restore the test may call to lift the denial before
    it ends (the cleanup then does nothing)."""
    is_dir = os.path.isdir(path)
    if WINDOWS:
        restore = _deny(test, path, "RD")
    else:
        os.chmod(path, posix_mode)
        restore = _restore_once(test, os.chmod, path, posix_restore)
    with test.assertRaises(PermissionError, msg=f"precondition: {path} is still readable"):
        if is_dir:
            os.listdir(path)
        else:
            open(path, "rb").close()
    return restore


def deny_write(test, directory, posix_mode=stat.S_IRUSR | stat.S_IXUSR, posix_restore=stat.S_IRWXU):
    """No new file can be created in `directory` (it can still be listed and its files
    read). POSIX: os.chmod(directory, posix_mode) (r-x), restored by a cleanup. Windows:
    deny Everyone WD,AD (add file, add subdirectory) on the directory itself (not
    inherited by the files in it). Returns a restore, as deny_read does."""
    if WINDOWS:
        restore = _deny(test, directory, "WD,AD")
    else:
        os.chmod(directory, posix_mode)
        restore = _restore_once(test, os.chmod, directory, posix_restore)
    probe = os.path.join(directory, ".deny-write-probe")
    try:
        open(probe, "xb").close()
    except PermissionError:
        return restore
    os.remove(probe)
    test.fail(f"precondition: a file could still be created in {directory}")
