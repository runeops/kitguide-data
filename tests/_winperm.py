"""Test helpers (stdlib only): make a file or directory unreadable, or a directory
unwritable, on every OS, and check that the condition really exists.

POSIX: the same os.chmod the tests have always made, undone by a cleanup (callers keep
their skip for root, who reads and writes anything). Windows, where chmod only sets the
read-only flag and denies nothing: a deny ACE for Everyone (S-1-1-0) set with icacls,
removed by a cleanup. Cleanups run last-in first-out, so a cleanup added here runs
before the temp-tree removal the test registered in setUp.

Measured on the windows-latest runner (Python 3.12):
- `icacls FILE /deny *S-1-1-0:(R,RD)`: open() raises PermissionError.
- `icacls DIR /deny *S-1-1-0:(RD)`: os.listdir raises PermissionError.
- `icacls PATH /remove:d *S-1-1-0`: removes the deny ACE again.
Every helper asserts its precondition, so a runner where the ACE does not take effect
fails the test loudly instead of passing without testing anything."""
import os
import stat
import subprocess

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
    Windows: deny Everyone read (a file: R,RD; a directory: RD, list)."""
    is_dir = os.path.isdir(path)
    if WINDOWS:
        _deny(test, path, "RD" if is_dir else "R,RD")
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
